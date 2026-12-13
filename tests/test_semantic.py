import json
from pathlib import Path

from docx import Document
from fpdf import FPDF
from openpyxl import Workbook

from app.auditor.audit import build_report
from app.auditor.extract import extract_facts
from app.auditor.gray_zone import GrayZone, accept_verdict
from app.auditor.parse import classify, parse_file
from app.auditor.pipeline import run_audit
from app.auditor.semantic import SEM_HIGH, SEM_LOW, SemanticIndex, choose_thresholds, resolve_pair
from app.auditor.textutil import similarity

ROOT = Path(__file__).resolve().parents[1]
PAIRS = json.loads((ROOT / "tests" / "semantic_pairs.json").read_text(encoding="utf-8"))


def test_threshold_keeps_overlap_in_the_gray_band():
    low, high = choose_thresholds([(90, "same"), (88, "same"), (40, "different"), (50, "different")])
    assert 88 > low and 90 > low
    assert 40 < high and 50 < high
    overlap_low, overlap_high = choose_thresholds([(70, "same"), (92, "same"), (60, "different"), (80, "different")])
    assert 70 > overlap_low
    assert 80 < overlap_high
    assert 92 >= overlap_high


def test_without_embeddings_words_still_decide():
    assert resolve_pair(80, None, lexical_high=74, lexical_low=55) == "match"
    assert resolve_pair(40, None, lexical_high=74, lexical_low=55) == "nomatch"


def test_short_or_missing_quote_is_rejected():
    left = "Сотрудникам назначены разные права смотреть данные и сохранять файлы выгрузки."
    right = "Матрица ролей описывает, кто может смотреть данные и сохранять файлы."
    assert accept_verdict({"same": True, "quote_left": "права", "quote_right": right}, left, right) is None
    assert accept_verdict({"same": True, "quote_left": "этого нет в тексте фрагмента вообще", "quote_right": right[:40]}, left, right) is None
    verdict = accept_verdict(
        {
            "same": False,
            "quote_left": "разные права смотреть данные и сохранять файлы",
            "quote_right": "кто может смотреть данные и сохранять файлы",
        },
        left,
        right,
    )
    assert verdict is not None
    assert verdict.same is False


def test_thirteenth_gray_pair_stays_a_note():
    calls = {"n": 0}

    def judge(left, right):
        calls["n"] += 1
        return {
            "same": True,
            "quote_left": left[:40],
            "quote_right": right[:40],
        }

    gray = GrayZone(judge=judge, limit=12)
    left = "Сотрудникам назначены разные права смотреть данные и сохранять файлы выгрузки."
    right = "Матрица ролей описывает, кто может смотреть данные и сохранять файлы."
    accepted = 0
    for index in range(13):
        verdict = gray.ask(f"{left} вариант {index}", f"{right} вариант {index}")
        if verdict is not None:
            accepted += 1
    assert calls["n"] == 12
    assert accepted == 12
    assert gray.seen == 13
    assert gray.label == "модель посмотрела 12 из 13"


def test_amount_without_code_or_hours_is_not_a_task(tmp_path: Path):
    path = tmp_path / "zametki.docx"
    document = Document()
    document.add_paragraph("Заметки к наряду")
    document.add_paragraph("1. Оплата этапа составляет 50 000 руб.")
    document.add_paragraph("2. T-11 Обследование склада — 10 ч")
    document.add_paragraph("3. Сопровождение площадки — 8 ч")
    document.save(path)
    facts = _facts(path)
    names = [item.name for item in facts.items]
    assert not any("Оплата" in name or "50 000" in name for name in names)
    assert any(item.norm_id == "T-11" for item in facts.items)
    assert any(item.hours == 8 for item in facts.items)


def test_pdf_table_matches_xlsx_rows(tmp_path: Path):
    headers = ["Код", "Наименование работ", "Трудоёмкость, ч", "Ставка, руб/ч", "Стоимость, руб"]
    row = ["T-08", "Обследование процессов склада", "10", "2000", "20000"]
    workbook_path = tmp_path / "works.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.append(["Калькуляция стоимости работ"])
    sheet.append(headers)
    sheet.append(row)
    book.save(workbook_path)

    pdf_path = tmp_path / "works.pdf"
    regular = Path(r"C:\Windows\Fonts\arial.ttf")
    bold = Path(r"C:\Windows\Fonts\arialbd.ttf")
    pdf = FPDF()
    pdf.add_font("Body", "", str(regular))
    pdf.add_font("Body", "B", str(bold))
    pdf.set_font("Body", size=10)
    pdf.add_page()
    with pdf.table(col_widths=(20, 70, 30, 30, 30)) as table:
        header = table.row()
        for cell in headers:
            header.cell(cell)
        body = table.row()
        for cell in row:
            body.cell(cell)
    pdf.output(str(pdf_path))

    excel_items = _facts(workbook_path).items
    pdf_items = _facts(pdf_path).items
    assert [(item.norm_id, item.hours, item.cost) for item in pdf_items] == [
        (item.norm_id, item.hours, item.cost) for item in excel_items
    ]
    assert pdf_items[0].norm_id == "T-08"


def test_same_code_name_gap_survives_close_meaning(tmp_path: Path):
    path = tmp_path / "para.docx"
    document = Document()
    document.add_paragraph("Содержательный отчёт подрядчика")
    document.add_paragraph("Заявка № З-1")
    table_headers = ["Код", "Наименование работ", "Категория", "Трудоёмкость, ч"]
    document.add_paragraph("Сведения о выполненных работах")
    # Two documents are easier as two docx files.
    document.save(path)
    source = tmp_path / "zayavka.docx"
    source_doc = Document()
    source_doc.add_paragraph("Заявка на выполнение работ")
    source_doc.add_paragraph("Заявка № З-1")
    _add_table(source_doc, table_headers, [["T-02", "Проектирование интеграции с учётной системой", "Проектирование", "12"]])
    source_doc.save(source)
    report = tmp_path / "otchet.docx"
    report_doc = Document()
    report_doc.add_paragraph("Содержательный отчёт подрядчика")
    report_doc.add_paragraph("Заявка № З-1")
    _add_table(report_doc, table_headers, [["T-02", "Подключение склада к учётной системе заказчика", "Проектирование", "12"]])
    report_doc.save(report)
    result = run_audit([source, report], semantic=SemanticIndex(), gray=GrayZone(judge=None))
    assert any(item["type"] == "name_mismatch" and item["item_id"] == "T-02" for item in result["findings"])


def test_heldout_pairs_do_not_move_the_threshold():
    index = SemanticIndex()
    if not index.load():
        return
    calibration, heldout = _split_scored(index)
    low, high = choose_thresholds(calibration)
    assert SEM_LOW == low
    assert SEM_HIGH == high
    for score, label in heldout:
        if label == "same":
            assert score > low
        else:
            assert score < high


def test_uncoded_paraphrase_links_when_embeddings_exist():
    index = SemanticIndex()
    if not index.load():
        return
    lexical = similarity(PAIRS["same"][2][0], PAIRS["same"][2][1])
    meaning = index.score(PAIRS["same"][2][0], PAIRS["same"][2][1])
    assert lexical < 74
    assert resolve_pair(lexical, meaning, lexical_high=74, lexical_low=55) == "match"


def _split_scored(index: SemanticIndex):
    scored = []
    for label, pairs in (("same", PAIRS["same"]), ("different", PAIRS["different"])):
        for left, right in pairs:
            scored.append((index.score(left, right), label))
    half = len(PAIRS["same"]) // 2
    calibration = scored[:half] + scored[len(PAIRS["same"]): len(PAIRS["same"]) + half]
    heldout = scored[half:len(PAIRS["same"])] + scored[len(PAIRS["same"]) + half:]
    return calibration, heldout


def _facts(path: Path):
    document = parse_file(path)
    document.role = classify(document)
    return extract_facts(document)


def _add_table(document, headers, rows):
    table = document.add_table(rows=1, cols=len(headers))
    for index, header in enumerate(headers):
        table.rows[0].cells[index].text = header
    for row in rows:
        cells = table.add_row().cells
        for index, value in enumerate(row):
            cells[index].text = value
