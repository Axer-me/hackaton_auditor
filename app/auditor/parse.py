from __future__ import annotations

import csv
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader

from app.auditor.images import dhash, read_image_text
from app.auditor.textutil import cell_to_text, norm

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}

ROLE_LABELS = {
    "application": "Заявка",
    "calculation": "Калькуляция",
    "specification": "Постановка задач",
    "report": "Отчёт",
    "contract": "Договор",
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

    @property
    def text(self) -> str:
        return "\n".join(self.paragraphs)


def parse_file(path: Path) -> RawDoc:
    doc = RawDoc(path=path, name=path.name, suffix=path.suffix.lower())
    try:
        if doc.suffix == ".docx":
            _parse_docx(doc)
        elif doc.suffix == ".xlsx":
            _parse_xlsx(doc)
        elif doc.suffix == ".pdf":
            _parse_pdf(doc)
        elif doc.suffix == ".csv":
            _parse_csv(doc)
        elif doc.suffix in {".txt", ".md"}:
            doc.paragraphs = _read_text(path).splitlines()
        elif doc.suffix in IMAGE_SUFFIXES:
            _parse_image(doc)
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
            RawTable(sheet=None, index=index, header_row=header_row, headers=headers, rows=data)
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
            )
        )


def _parse_pdf(doc: RawDoc) -> None:
    reader = PdfReader(str(doc.path))
    chunks = []
    for page in reader.pages:
        chunks.append(page.extract_text() or "")
    text = "\n".join(chunks)
    doc.paragraphs = [line.strip() for line in text.splitlines() if line.strip()]
    if sum(len(line) for line in doc.paragraphs) < 40:
        recognized = _ocr_pdf(doc.path)
        if recognized.strip():
            doc.paragraphs = [line.strip() for line in recognized.splitlines() if line.strip()]
        else:
            doc.error = (
                "В файле нет текстового слоя, страницы выглядят как скан. "
                "Чтобы прочитать их, нужен Tesseract с языком rus."
            )
    _parse_pdf_tables(doc)


def _ocr_pdf(path: Path) -> str:
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return ""
    try:
        pdf = pdfium.PdfDocument(str(path))
    except Exception:
        return ""
    from app.auditor.images import read_image_text

    chunks = []
    for index in range(len(pdf)):
        image = pdf[index].render(scale=2).to_pil()
        handle, temp_name = tempfile.mkstemp(suffix=".png")
        os.close(handle)
        temp_path = Path(temp_name)
        try:
            image.save(temp_path)
            chunks.append(read_image_text(temp_path))
        finally:
            temp_path.unlink(missing_ok=True)
    return "\n".join(chunk for chunk in chunks if chunk)


def _parse_pdf_tables(doc: RawDoc) -> None:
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
        for page in pdf.pages:
            for table in page.extract_tables() or []:
                rows = []
                for row in table:
                    if not row:
                        continue
                    values = [re.sub(r"\s+", " ", (cell or "")).strip() for cell in row]
                    if any(values):
                        rows.append(values)
                if len(rows) < 2:
                    continue
                index += 1
                header_row, headers, data = _split_header(rows)
                doc.tables.append(
                    RawTable(sheet=None, index=index, header_row=header_row, headers=headers, rows=data)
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
    doc.tables.append(RawTable(sheet=None, index=1, header_row=header_row, headers=headers, rows=data))


def _parse_image(doc: RawDoc) -> None:
    doc.image_hash = dhash(doc.path)
    text = read_image_text(doc.path)
    doc.paragraphs = [line.strip() for line in text.splitlines() if line.strip()]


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
