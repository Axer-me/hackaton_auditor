from __future__ import annotations

import csv
import os
import re
import tempfile
import time
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader

from app.auditor.images import OCRResult, OCR_PAGE_TIMEOUT, dhash, read_image_ocr
from app.auditor.textutil import cell_to_text, norm

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}

ROLE_LABELS = {
    "application": "Заявка",
    "calculation": "Калькуляция",
    "specification": "Постановка задач",
    "report": "Отчёт",
    "contract": "Договор",
    "addendum": "Дополнительное соглашение",
    "guidance": "Методические рекомендации",
    "act": "Акт",
    "invoice": "Счёт",
    "financial": "Финансовый отчёт",
    "expenses": "Расходы",
    "evidence": "Подтверждение",
    "unknown": "Документ",
}


@dataclass
class RawTable:
    sheet: str | None
    index: int
    header_row: int
    headers: list[str]
    rows: list[tuple[int, list[str]]]
    page: int | None = None
    raw_rows: list[list[str]] = field(default_factory=list)
    row_spans: list[tuple[int, int, int]] = field(default_factory=list)


@dataclass
class RawPage:
    number: int
    text: str
    method: str
    error: str | None = None


@dataclass
class RawDoc:
    path: Path
    name: str
    suffix: str
    paragraphs: list[str] = field(default_factory=list)
    tables: list[RawTable] = field(default_factory=list)
    role: str = "unknown"
    error: str | None = None
    image_hash: int | None = None
    pages: list[RawPage] = field(default_factory=list)
    paragraph_pages: list[int | None] = field(default_factory=list)
    image_count: int = 0

    @property
    def text(self) -> str:
        return "\n".join(self.paragraphs)


def parse_file(path: Path, *, deadline: float | None = None) -> RawDoc:
    doc = RawDoc(path=path, name=path.name, suffix=path.suffix.lower())
    try:
        if doc.suffix == ".docx":
            _parse_docx(doc)
        elif doc.suffix == ".xlsx":
            _parse_xlsx(doc)
        elif doc.suffix == ".pdf":
            _parse_pdf(doc, deadline=deadline)
        elif doc.suffix == ".csv":
            _parse_csv(doc)
        elif doc.suffix in {".txt", ".md"}:
            doc.paragraphs = _read_text(path).splitlines()
        elif doc.suffix in IMAGE_SUFFIXES:
            _parse_image(doc, deadline=deadline)
        else:
            doc.error = "Формат не поддерживается. Ожидаются docx, xlsx, pdf, csv, txt и изображения."
    except Exception as exc:  # noqa: BLE001 — один битый файл не должен останавливать комплект
        doc.error = f"Не удалось прочитать файл: {exc}"
    return doc


def classify(doc: RawDoc) -> str:
    if doc.error and not doc.paragraphs and not doc.tables:
        return "unknown"
    scores = {role: 0 for role in ROLE_LABELS if role != "unknown"}
    filename_hit = False
    fname = norm(doc.name)
    lower_name = doc.name.lower()
    if 'методические рекомендации' in lower_name or 'metodicheskie_rekomendacii' in lower_name:
        return 'guidance'
    if any(key in fname or key in lower_name for key in ('дополнительное соглашение', 'доп соглашение', 'dopolnitelnoe_soglashenie')):
        return 'addendum'
    if norm(doc.text[:500]).startswith('дополнительное соглашение'):
        return 'addendum'
    rules = (
        ("application", ("zayav", "заявк")),
        ("calculation", ("kalkul", "калькул", "смет")),
        ("specification", ("postanov", "постанов", "тз")),
        ("report", ("otchet", "otchyot", "отчет")),
        ("contract", ("dogovor", "договор")),
        ("act", ("akt",)),
        ("invoice", ("upd", "упд")),
        ("expenses", ("rashod", "expense", "расход")),
        ("evidence", ("receipt", "чек", "квитан")),
    )
    for role, keys in rules:
        if any(key in fname or key in lower_name for key in keys):
            scores[role] += 5
            filename_hit = True
    if doc.suffix in IMAGE_SUFFIXES:
        scores["evidence"] += 6
    if "финансов" in fname and "отчет" in fname:
        scores["financial"] += 8
    if "содержательн" in fname and "отчет" in fname:
        scores["report"] += 8
    if "договор" in fname and "отчет" not in fname:
        scores["contract"] += 8
    if fname.startswith("акт") or "акт сдачи" in fname or "акт прием" in fname:
        scores["act"] += 8
    if "счет на оплату" in fname or "счет фактура" in fname or "счет-фактура" in fname or fname.startswith("упд"):
        scores["invoice"] += 8
    head = norm("\n".join(doc.paragraphs[:40]))
    text_rules = (
        ("application", ("заявка на выполнение", "заявка на оказание")),
        ("calculation", ("калькуляц", "расчет стоимости", "стоимость чел")),
        ("specification", ("постановка задач", "техническое задание", "требования к результату")),
        ("report", ("содержательный отчет", "отчет подряд", "сведения о выполненных")),
        ("financial", ("финансовый отчет",)),
        ("contract", ("договор возмездного", "предмет договора")),
        ("act", ("акт сдачи", "акт приемки", "сдачи приемки")),
        ("invoice", ("счет на оплату", "счет фактура", "универсальный передаточный")),
        ("expenses", ("статья расхода", "таблица расходов", "возмещаем")),
        ("evidence", ("кассовый чек", "квитанц", "итого к оплате", "счет за проживание")),
    )
    for role, keys in text_rules:
        for key in keys:
            if key in head:
                scores[role] += 3
    for table in doc.tables:
        kind = table_kind(table.headers)
        weight = 5 if not filename_hit else 2
        if kind == "works":
            scores["calculation"] += weight
        elif kind == "expenses":
            scores["expenses"] += weight + 1
        elif kind == "approved_expenses":
            scores["calculation"] += 1
    best_role = max(scores, key=scores.get)
    if scores[best_role] == 0:
        return "unknown"
    return best_role


def table_kind(headers: list[str]) -> str:
    blob = norm(" ".join(headers))
    if not blob:
        return "unknown"
    if "подтвержд" in blob or ("статья" in blob and "сумма" in blob):
        return "expenses"
    if "лимит" in blob and "статья" in blob:
        return "approved_expenses"
    tokens = set(blob.split())
    labor = any(token in blob for token in ("трудо", "ставк", "чел час", "чел ч")) or bool(
        tokens & {"час", "часов", "ч"}
    )
    has_code = bool(tokens & {"код", "шифр", "id"})
    named = any(token in blob for token in ("наименован", "услуг", "работ", "задач"))
    if named and (labor or has_code):
        return "works"
    return "unknown"


def map_header(header: str) -> str | None:
    text = norm(header)
    if not text or text in {"n", "no", "п п"}:
        return "row_no"
    if text in {"№"}:
        return "row_no"
    if any(key in text for key in ("подтвержд", "файл подтверж")):
        return "proof"
    if "лимит" in text:
        return "limit"
    if any(
        key in text
        for key in ("ставк", "тариф", "стоимость часа", "стоимость чел", "руб/ч", "руб ч")
    ):
        return "rate"
    if any(key in text for key in ("трудоемк", "трудозатрат", "человеко", "количество час", "кол во час")):
        return "hours"
    if text in {"часы", "час", "часов", "ч"} or text.startswith("час "):
        return "hours"
    if any(key in text for key in ("категор", "вид работ", "направлен")):
        return "category"
    if any(key in text for key in ("наименован", "название", "статья", "содержание работ", "описание работ")):
        return "name"
    if text in {"код", "id", "шифр"} or any(
        key in text for key in ("идентификатор", "код задач", "код работ", "номер задач")
    ):
        return "item_id"
    if any(key in text for key in ("срок", "дата оконч", "окончан")):
        return "deadline"
    if "начал" in text:
        return "start"
    if any(key in text for key in ("результат", "требован")):
        return "result"
    if any(key in text for key in ("стоимост", "сумма", "цена")):
        return "cost"
    return None


def header_score(cells: list[str]) -> int:
    return sum(1 for cell in cells if map_header(cell) not in (None, "row_no"))


def _split_header(rows: list[list[str]]) -> tuple[int, list[str], list[tuple[int, list[str]]]]:
    best_index = 0
    best_score = -1
    scan = min(len(rows), 8)
    for index in range(scan):
        score = header_score(rows[index])
        if score > best_score:
            best_score = score
            best_index = index
    if best_score < 2:
        best_index = 0
    headers = rows[best_index]
    data = [(best_index + offset + 2, row) for offset, row in enumerate(rows[best_index + 1 :])]
    return best_index + 1, headers, data


def _parse_docx(doc: RawDoc) -> None:
    import docx

    document = docx.Document(doc.path)
    doc.paragraphs = [paragraph.text.strip() for paragraph in document.paragraphs if paragraph.text.strip()]
    for index, table in enumerate(document.tables, start=1):
        rows = []
        for row in table.rows:
            cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
            if any(cells):
                rows.append(cells)
        if not rows:
            continue
        header_row, headers, data = _split_header(rows)
        doc.tables.append(
            RawTable(sheet=None, index=index, header_row=header_row, headers=headers, rows=data, raw_rows=rows)
        )


def _parse_xlsx(doc: RawDoc) -> None:
    import openpyxl

    workbook = openpyxl.load_workbook(doc.path, data_only=True)
    for sheet_index, sheet in enumerate(workbook.worksheets, start=1):
        rows: list[list[str]] = []
        for row in sheet.iter_rows(values_only=True):
            values = [cell_to_text(cell) for cell in row]
            if any(values):
                rows.append(values)
                doc.paragraphs.append(" | ".join(value for value in values if value))
        if not rows:
            continue
        header_row, headers, data = _split_header(rows)
        doc.tables.append(
            RawTable(
                sheet=sheet.title,
                index=sheet_index,
                header_row=header_row,
                headers=headers,
                rows=data,
                raw_rows=rows,
            )
        )


# OCR budget per document, leaving headroom within a 30 minute package check.
OCR_DOCUMENT_TIMEOUT = 300.0


def _dark_overlay(page) -> bool:
    """Conservative: any dark filled rectangle disables underlying text access."""
    for rect in page.rects:
        if not rect.get("fill"):
            continue
        color = rect.get("non_stroking_color")
        if color is None:
            return True
        values = (color,) if isinstance(color, (float, int)) else color
        if len(values) == 4:  # CMYK
            if values[3] >= .7:
                return True
        elif values and max(values) <= .3:
            return True
    return False


def _visible_page(page):
    """Remove characters intersecting filled dark overlays before text/table extraction."""
    masks = []
    for rect in page.rects:
        if not rect.get("fill"):
            continue
        color = rect.get("non_stroking_color")
        values = (color,) if isinstance(color, (float, int)) else color
        if values is None or (len(values) == 4 and values[3] >= .7) or (len(values) != 4 and values and max(values) <= .3):
            masks.append(rect)
    def visible(obj):
        if obj.get("object_type") != "char":
            return True
        return not any(obj["x0"] < r["x1"] and obj["x1"] > r["x0"] and obj["top"] < r["bottom"] and obj["bottom"] > r["top"] for r in masks)
    return page.filter(visible) if masks else page


def _append_page(doc: RawDoc, page: RawPage) -> None:
    doc.pages.append(page)
    lines = [line.strip() for line in page.text.splitlines() if line.strip()]
    doc.paragraphs.extend(lines)
    doc.paragraph_pages.extend([page.number] * len(lines))


def _parse_pdf(doc: RawDoc, *, deadline: float | None = None) -> None:
    deadline = min(deadline if deadline is not None else float("inf"), time.monotonic() + OCR_DOCUMENT_TIMEOUT)
    unsafe_pages = set()
    with ExitStack() as stack:
        stream = stack.enter_context(doc.path.open("rb"))
        reader = PdfReader(stream)
        try:
            import pdfplumber
            inspection = stack.enter_context(pdfplumber.open(doc.path))
        except Exception:
            inspection = None
        for number, page in enumerate(reader.pages, 1):
            if time.monotonic() >= deadline:
                unsafe_pages.add(number)
                _append_page(doc, RawPage(number, "", "none", "Исчерпан общий лимит времени обработки"))
                continue
            text = ""
            extraction_error = None
            try:
                # If inspection fails, fail closed: rasterize, never expose hidden text.
                raster_only = inspection is None
                # Unapplied redaction annotations may still show the original pixels.
                if any(a.get_object().get("/Subtype") == "/Redact" for a in page.get("/Annots", [])):
                    unsafe_pages.add(number)
                    _append_page(doc, RawPage(number, "", "none", "Неприменённая PDF-редакция: страница пропущена"))
                    continue
            except Exception:
                raster_only = True
            if raster_only:
                unsafe_pages.add(number)
            else:
                try:
                    text = _visible_page(inspection.pages[number - 1]).extract_text() or ""
                except Exception:
                    extraction_error = "Ошибка текстового слоя"
            image_scan = False
            if inspection is not None:
                inspected = inspection.pages[number - 1]
                area = inspected.width * inspected.height
                image_scan = len(text.strip()) < 1500 and any(
                    max(0, im.get("x1", 0)-im.get("x0", 0)) * max(0, im.get("bottom", 0)-im.get("top", 0)) > area * .4
                    for im in inspected.images
                )
                doc.image_count += sum(
                    1 for im in inspected.images
                    if max(0, im.get("x1", 0)-im.get("x0", 0)) * max(0, im.get("bottom", 0)-im.get("top", 0)) < area * .85
                )
            if raster_only or image_scan or len(text.strip()) < 40:
                result = _ocr_pdf_page(doc.path, number, deadline)
                if result.text:
                    _append_page(doc, RawPage(number, result.text, result.method, result.error))
                elif text.strip():
                    _append_page(doc, RawPage(number, text, "text", result.error))
                else:
                    _append_page(doc, RawPage(number, "", result.method, result.error or extraction_error or "OCR: текст не обнаружен"))
            else:
                _append_page(doc, RawPage(number, text, "text"))
    failed = [page.number for page in doc.pages if page.error]
    if failed:
        doc.error = "Не удалось полностью прочитать страницы: " + ", ".join(map(str, failed)) + ". Текстовый слой или OCR недоступен/неполон."
    _parse_pdf_tables(doc, unsafe_pages, deadline=deadline)


def _ocr_pdf_page(path: Path, number: int, deadline: float) -> OCRResult:
    if time.monotonic() >= deadline:
        return OCRResult(error="OCR: исчерпан лимит времени документа")
    try:
        import pypdfium2 as pdfium
        with ExitStack() as stack:
            pdf = pdfium.PdfDocument(str(path))
            stack.callback(pdf.close)
            page = pdf[number - 1]
            stack.callback(page.close)
            width, height = page.get_size()
            # Bound raster memory and stay below Windows OCR's image size limit.
            scale = min(3.0, 3000 / max(width, height))
            bitmap = page.render(scale=scale)
            stack.callback(bitmap.close)
            image = bitmap.to_pil()
            stack.callback(image.close)
            with tempfile.TemporaryDirectory(prefix="auditor-ocr-") as temp_dir:
                image_path = Path(temp_dir) / "page.png"
                image.save(image_path)
                timeout = min(OCR_PAGE_TIMEOUT, max(0, deadline - time.monotonic()))
                result = read_image_ocr(image_path, timeout=timeout)
                # Нижняя половина скана часто содержит скриншот, который общий OCR страницы пропускает.
                if result.text and image.height > 800 and time.monotonic() < deadline:
                    band = image.crop((0, image.height // 2, image.width, image.height))
                    band_path = Path(temp_dir) / "band.png"
                    band.save(band_path)
                    extra = read_image_ocr(band_path, timeout=min(OCR_PAGE_TIMEOUT, max(0, deadline - time.monotonic())))
                    if extra.text:
                        known = set(result.text.splitlines())
                        added = [line for line in extra.text.splitlines() if line.strip() and line not in known]
                        if added:
                            result = OCRResult(result.text + "\n" + "\n".join(added), result.method, result.error)
                return result
    except Exception:
        return OCRResult(error="OCR: не удалось отрисовать страницу (нужен pypdfium2)")


def _ocr_pdf(path: Path) -> str:
    """Compatibility wrapper; preserves page order and all safety checks."""
    doc = RawDoc(path, path.name, ".pdf")
    _parse_pdf(doc)
    return doc.text


def _parse_pdf_tables(doc: RawDoc, unsafe_pages: set[int] | None = None, *, deadline: float | None = None) -> None:
    try:
        import pdfplumber
    except ImportError:
        return
    try:
        pdf = pdfplumber.open(doc.path)
    except Exception:
        return
    with pdf:
        index = len(doc.tables)
        for number, page in enumerate(pdf.pages, 1):
            if deadline is not None and time.monotonic() >= deadline:
                break
            if number in (unsafe_pages or set()):
                continue
            try:
                extracted = _visible_page(page).find_tables() or []
            except Exception:
                continue
            for table_object in extracted:
                rows = []
                spans = []
                physical_rows = table_object.rows
                for start, physical in enumerate(physical_rows):
                    for col, box in enumerate(physical.cells):
                        if box is None:
                            continue
                        end = start
                        for later in range(start + 1, len(physical_rows)):
                            if physical_rows[later].bbox[1] < box[3] - .5:
                                end = later
                            else:
                                break
                        if end > start:
                            spans.append((start + 1, end + 1, col))
                for row in table_object.extract():
                    if not row:
                        continue
                    values = [re.sub(r"\s+", " ", (cell or "")).strip() for cell in row]
                    rows.append(values)
                if len(rows) < 2:
                    continue
                index += 1
                header_row, headers, data = _split_header(rows)
                doc.tables.append(
                    RawTable(sheet=None, index=index, header_row=header_row, headers=headers, rows=data, page=number, raw_rows=rows, row_spans=spans)
                )


def _parse_csv(doc: RawDoc) -> None:
    raw = _read_text(doc.path)
    sample = raw[:2000]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,\t")
    except csv.Error:
        dialect = csv.excel
    rows = []
    for record in csv.reader(raw.splitlines(), dialect):
        values = [cell.strip() for cell in record]
        if any(values):
            rows.append(values)
            doc.paragraphs.append(" | ".join(values))
    if not rows:
        return
    header_row, headers, data = _split_header(rows)
    doc.tables.append(RawTable(sheet=None, index=1, header_row=header_row, headers=headers, rows=data, raw_rows=rows))


def _parse_image(doc: RawDoc, *, deadline: float | None = None) -> None:
    doc.image_hash = dhash(doc.path)
    result = read_image_ocr(doc.path, timeout=OCR_PAGE_TIMEOUT if deadline is None else min(OCR_PAGE_TIMEOUT, max(0, deadline - time.monotonic())))
    _append_page(doc, RawPage(1, result.text, result.method, result.error))


def _read_text(path: Path) -> str:
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "cp1251"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def guess_role_from_tables(doc: RawDoc) -> str | None:
    for table in doc.tables:
        kind = table_kind(table.headers)
        if kind == "works":
            return "calculation"
        if kind == "expenses":
            return "expenses"
    return None


_ITEM_ID_IN_TEXT = re.compile(r"\b[A-Za-zА-Яа-яЁё]-\d{2,4}\b")


def item_id_from_text(value: str) -> str | None:
    match = _ITEM_ID_IN_TEXT.search(value or "")
    return match.group(0) if match else None
