"""Собирает обезличенный демонстрационный комплект.

Структура документов повторяет открытые формы заявки и калькуляции
(см. README). Организации вымышлены. Числа и расхождения заданы так,
чтобы в комплекте были ошибки из условия хакатона:

- 12 часов при ставке 2 000 ₽ указаны как 30 000 ₽ вместо 24 000 ₽;
- 5 часов указаны как 15 000 ₽ вместо 10 000 ₽;
- верная сумма часов × ставки — 236 000 ₽, в калькуляции итог 240 000 ₽.
"""

from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt, RGBColor
from fpdf import FPDF
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from PIL import Image, ImageDraw, ImageEnhance, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "samples" / "demo"
EVIDENCE = OUT / "evidence"

CUSTOMER = "АО «Северная логистика»"
VENDOR = "ООО «Контур Аналитика»"
APP_NO = "З-2024-118"
APP_NO_WRONG = "З-2024-181"
CONTRACT = "Д-44/2024"
CONTRACT_WRONG = "Д-45/2024"

TASKS = [
    ("T-01", "Обследование процессов складского учёта", "Аналитика", "15.03.2024", 40, 80_000),
    ("T-02", "Проектирование интеграции с учётной системой", "Проектирование", "29.03.2024", 12, 24_000),
    ("T-03", "Разработка отчётных форм и реестра расхождений", "Разработка", "19.04.2024", 25, 50_000),
    ("T-04", "Нагрузочное тестирование обмена данными", "Тестирование", "26.04.2024", 5, 10_000),
    ("T-05", "Обучение ключевых пользователей", "Обучение", "30.04.2024", 16, 32_000),
    ("T-06", "Подготовка эксплуатационной документации", "Документация", "30.04.2024", 20, 40_000),
]


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    font = find_font()
    write_application()
    write_calculation()
    write_specification()
    write_report()
    write_expenses()
    write_receipts(font)
    write_images(font)
    print(f"Комплект записан в {OUT}")


def find_font() -> Path:
    candidates = [
        Path(r"C:\Windows\Fonts\arial.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
    ]
    for path in candidates:
        if path.exists():
            return path
    raise SystemExit("Для PDF и изображений нужен Arial или DejaVu Sans.")


def write_application() -> None:
    doc = Document()
    _style(doc)
    _title(doc, "Заявка на выполнение работ")
    _meta(
        doc,
        [
            f"Заявка № {APP_NO}",
            f"к договору № {CONTRACT} от 20.02.2024",
            f"Заказчик: {CUSTOMER}",
            f"Подрядчик: {VENDOR}",
            "Период выполнения: 01.03.2024 — 30.04.2024",
            "Ставка часа: 2 000 руб.",
            "Итоговая стоимость заявки: 236 000 руб.",
        ],
    )
    doc.add_paragraph(
        "Предмет заявки — обследование складского учёта, проектирование интеграции, "
        "разработка отчётных форм, тестирование обмена, обучение пользователей и подготовка документации."
    )
    _table(
        doc,
        ["Код", "Наименование работ", "Категория", "Срок выполнения", "Трудоёмкость, ч"],
        [
            [code, name, category, deadline, hours]
            for code, name, category, deadline, hours, _cost in TASKS
        ],
    )
    doc.add_paragraph("Заказчик и подрядчик согласовали состав работ и оценку трудоёмкости до начала работ.")
    doc.save(OUT / "01_zayavka.docx")


def write_specification() -> None:
    doc = Document()
    _style(doc)
    _title(doc, "Постановка задач")
    _meta(
        doc,
        [
            f"По заявке № {APP_NO}",
            f"К договору № {CONTRACT}",
            f"Заказчик: {CUSTOMER}",
            f"Подрядчик: {VENDOR}",
        ],
    )
    doc.add_paragraph(
        "Ниже зафиксированы работы, категории, сроки и ожидаемый результат по каждой задаче."
    )
    deadlines = {"T-03": "12.04.2024"}
    _table(
        doc,
        ["Код", "Наименование задачи", "Категория", "Срок выполнения", "Требование к результату"],
        [
            [
                code,
                name,
                category,
                deadlines.get(code, deadline),
                {
                    "T-01": "Описание фактических процессов склада и перечень разрывов учёта",
                    "T-02": "Схема интеграции и перечень передаваемых сущностей",
                    "T-03": "Отчётные формы и реестр расхождений в формате XLSX",
                    "T-04": "Протокол нагрузочного теста обмена",
                    "T-05": "Лист ознакомления и сценарий обучения",
                    "T-06": "Руководство пользователя и инструкция администратора",
                }[code],
            ]
            for code, name, category, deadline, _hours, _cost in TASKS
        ],
    )
    doc.add_paragraph("Общие требования к результату")
    for line in (
        "1. Матрица ролей пользователей с разграничением прав на просмотр и выгрузку.",
        "2. Реестр расхождений между складским и бухгалтерским учётом.",
        "3. Схема интеграции с учётной системой.",
        "4. Инструкция по работе с отчётными формами.",
        "5. Выгрузка XLSX должна содержать поля: код склада, номенклатура, остаток, расхождение.",
    ):
        doc.add_paragraph(line)
    doc.save(OUT / "03_postanovka.docx")


def write_report() -> None:
    doc = Document()
    _style(doc)
    _title(doc, "Содержательный отчёт подрядчика")
    _meta(
        doc,
        [
            VENDOR,
            f"Заявка № {APP_NO_WRONG}",
            f"Договор № {CONTRACT_WRONG}",
            "Период выполнения: 01.03.2024 — 15.05.2024",
            "Работы завершены: 15.05.2024",
            "Ставка часа: 2 000 руб.",
        ],
    )
    doc.add_paragraph("Сведения о выполненных работах")
    rows = [
        ["T-01", "Обследование процессов складского учёта", "Разработка", "15.03.2024", 36, "2 000", "72 000"],
        ["T-02", "Подключение склада к учётной системе заказчика", "Проектирование", "29.03.2024", 12, "2 000", "24 000"],
        ["T-03", "Разработка отчётных форм и реестра расхождений", "Разработка", "19.04.2024", 30, "2 000", "60 000"],
        ["T-04", "Нагрузочное тестирование обмена данными", "Тестирование", "26.04.2024", 5, "2 000", "10 000"],
        ["T-04", "Нагрузочное тестирование обмена данными", "Тестирование", "26.04.2024", 5, "2 000", "10 000"],
        ["T-06", "Подготовка эксплуатационной документации склада", "Документация", "30.04.2024", 20, "2 000", "40 000"],
        ["T-07", "Настройка резервного копирования базы склада", "Сопровождение", "15.05.2024", 8, "2 000", "16 000"],
        ["", "Итого", "", "", "", "", "232 000"],
    ]
    _table(
        doc,
        ["Код", "Наименование работ", "Категория", "Срок выполнения", "Трудоёмкость, ч", "Ставка, руб/ч", "Стоимость, руб"],
        rows,
    )
    doc.add_paragraph("Полученные результаты")
    for line in (
        "По результатам обследования описаны процессы приёмки, размещения и отгрузки.",
        "Сформирован реестр расхождений между складским и бухгалтерским учётом за март и апрель.",
        "Подготовлена схема интеграции с учётной системой: передаются документы поступления и списания.",
        "Подготовлена инструкция по работе с отчётными формами.",
        "Проведены нагрузочные испытания обмена, замечания по скорости устранены.",
        "Эксплуатационная документация передана заказчику.",
        "Дополнительно настроено резервное копирование базы склада.",
    ):
        doc.add_paragraph(line)
    doc.save(OUT / "04_otchet.docx")


def write_calculation() -> None:
    book = Workbook()
    sheet = book.active
    sheet.title = "Калькуляция"
    sheet["A1"] = "Калькуляция стоимости работ"
    sheet.merge_cells("A1:G1")
    sheet["A2"] = f"Заявка № {APP_NO}. Договор № {CONTRACT}. Заказчик: {CUSTOMER}. Подрядчик: {VENDOR}."
    sheet.merge_cells("A2:G2")
    sheet["A3"] = "Период выполнения: 01.03.2024 — 30.04.2024. Ставка часа: 2 000 руб."
    sheet.merge_cells("A3:G3")
    headers = [
        "Код",
        "Наименование работ",
        "Категория",
        "Срок выполнения",
        "Трудозатраты, чел.-ч",
        "Стоимость чел.-часа, руб.",
        "Стоимость, руб.",
    ]
    stated = {"T-02": 30_000, "T-04": 15_000}
    for column, header in enumerate(headers, start=1):
        sheet.cell(4, column, header)
    for index, (code, name, category, deadline, hours, cost) in enumerate(TASKS, start=5):
        values = [code, name, category, deadline, hours, 2000, stated.get(code, cost)]
        for column, value in enumerate(values, start=1):
            sheet.cell(index, column, value)
    sheet.cell(11, 2, "Итого")
    sheet.cell(11, 5, 118)
    sheet.cell(11, 7, 240_000)
    _paint_sheet(sheet, header_row=4, money_columns=(6, 7), hour_column=5)
    sheet.row_dimensions[1].height = 22

    approved = book.create_sheet("Возмещаемые")
    approved["A1"] = "Согласованные возмещаемые расходы"
    approved.merge_cells("A1:B1")
    approved["A2"] = "Статья"
    approved["B2"] = "Лимит, руб."
    for row, (name, limit) in enumerate(
        (
            ("Проезд в командировке", 15_000),
            ("Проживание в командировке", 15_000),
            ("Канцтовары и раздаточные материалы", 5_000),
        ),
        start=3,
    ):
        approved.cell(row, 1, name)
        approved.cell(row, 2, limit)
    _paint_sheet(approved, header_row=2, money_columns=(2,), widths={"A": 48, "B": 18})
    book.save(OUT / "02_kalkulyatsiya.xlsx")


def write_expenses() -> None:
    book = Workbook()
    sheet = book.active
    sheet.title = "Расходы"
    sheet["A1"] = f"Таблица расходов по заявке № {APP_NO}"
    sheet.merge_cells("A1:D1")
    sheet["A2"] = f"Подрядчик: {VENDOR}. Возмещаемые расходы сверх стоимости работ."
    sheet.merge_cells("A2:D2")
    headers = ["№", "Статья расхода", "Сумма, руб.", "Подтверждение"]
    for column, header in enumerate(headers, start=1):
        sheet.cell(3, column, header)
    rows = [
        (1, "Командировка в Казань, проезд", 8450, "receipt_train.pdf"),
        (2, "Командировка в Казань, гостиница", 12600, "receipt_hotel.pdf"),
        (3, "Лицензия на тестовый контур", 18000, None),
        (4, "Канцтовары для обучения", 2300, "receipt_shop.png"),
        (5, "Проезд на такси до площадки заказчика", 8450, "receipt_train.pdf"),
        (6, "Представительские расходы", 15000, "receipt_rep.pdf"),
    ]
    for offset, row in enumerate(rows):
        for column, value in enumerate(row, start=1):
            if value is not None:
                sheet.cell(4 + offset, column, value)
    _paint_sheet(sheet, header_row=3, money_columns=(3,), widths={"A": 8, "B": 52, "C": 16, "D": 24})
    book.save(OUT / "05_rashody.xlsx")


def write_receipts(font: Path) -> None:
    receipts = {
        "receipt_train.pdf": [
            "Квитанция электронного билета",
            "Перевозчик: Северная пассажирская компания",
            "Маршрут: Москва — Казань",
            "Дата поездки: 11.03.2024",
            f"Плательщик: {VENDOR}",
            "Итого к оплате: 8 450,00 руб.",
        ],
        "receipt_hotel.pdf": [
            "Счёт за проживание",
            "Гостиница «Волга», г. Казань",
            "Период проживания: 11.03.2024 — 14.03.2024",
            f"Гость: сотрудник {VENDOR}",
            "Итого к оплате: 12 600,00 руб.",
        ],
        "receipt_rep.pdf": [
            "Счёт",
            "Назначение: деловой ужин",
            "Дата: 12.03.2024",
            f"Плательщик: {VENDOR}",
            "Итого к оплате: 9 000,00 руб.",
        ],
    }
    for name, lines in receipts.items():
        pdf = FPDF()
        pdf.add_font("Body", "", str(font))
        pdf.set_auto_page_break(auto=True, margin=15)
        pdf.add_page()
        pdf.set_font("Body", size=16)
        pdf.multi_cell(0, 10, lines[0], new_x="LMARGIN", new_y="NEXT")
        pdf.ln(4)
        pdf.set_font("Body", size=12)
        for line in lines[1:]:
            pdf.multi_cell(0, 8, line, new_x="LMARGIN", new_y="NEXT")
        pdf.output(str(EVIDENCE / name))


def write_images(font: Path) -> None:
    image = Image.new("RGB", (680, 900), "#fffdf8")
    draw = ImageDraw.Draw(image)
    title_font = ImageFont.truetype(str(font), 36)
    text_font = ImageFont.truetype(str(font), 26)
    draw.rectangle((0, 0, 680, 110), fill=(28, 33, 28))
    draw.text((36, 34), "Кассовый чек", fill="#f4f0c8", font=title_font)
    lines = [
        "Магазин «Канцлайн»",
        "г. Москва, ул. Складская, 7",
        "Дата: 02.04.2024  13:40",
        "Бумага А4            1 200,00",
        "Папки-регистраторы    740,00",
        "Ручки                   360,00",
        "Итого: 2 300,00 руб.",
        f"Покупатель: {VENDOR}",
    ]
    y = 160
    for line in lines:
        draw.text((36, y), line, fill=(28, 33, 28), font=text_font)
        y += 52
    draw.ellipse((500, 680, 640, 820), outline=(159, 45, 45), width=4)
    draw.text((524, 730), "ОПЛ.", fill=(159, 45, 45), font=text_font)
    original = EVIDENCE / "receipt_shop.png"
    image.save(original)

    variant = image.crop((18, 12, 660, 860))
    variant = ImageEnhance.Color(variant).enhance(0.35)
    variant = ImageEnhance.Brightness(variant).enhance(1.06)
    warm = Image.new("RGB", variant.size, (255, 236, 210))
    variant = Image.blend(variant, warm, 0.16)
    variant = variant.resize((int(variant.width * 0.94), int(variant.height * 0.94)), Image.Resampling.LANCZOS)
    variant.save(EVIDENCE / "receipt_shop_recolor.png")


def _style(doc: Document) -> None:
    section = doc.sections[0]
    section.top_margin = Cm(1.8)
    section.bottom_margin = Cm(1.8)
    section.left_margin = Cm(1.8)
    section.right_margin = Cm(1.8)
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(11)
    normal.font.color.rgb = RGBColor(0x1C, 0x21, 0x1C)


def _title(doc: Document, text: str) -> None:
    paragraph = doc.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
    run = paragraph.add_run(text)
    run.bold = True
    run.font.size = Pt(18)
    run.font.color.rgb = RGBColor(0x1C, 0x21, 0x1C)


def _meta(doc: Document, lines: list[str]) -> None:
    for line in lines:
        paragraph = doc.add_paragraph()
        run = paragraph.add_run(line)
        run.font.size = Pt(11)


def _table(doc: Document, headers: list[str], rows: list[list]) -> None:
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = "Table Grid"
    for index, header in enumerate(headers):
        cell = table.rows[0].cells[index]
        cell.text = ""
        run = cell.paragraphs[0].add_run(str(header))
        run.bold = True
        run.font.size = Pt(9)
    for row in rows:
        cells = table.add_row().cells
        for index, value in enumerate(row):
            cells[index].text = "" if value is None else str(value)
            for paragraph in cells[index].paragraphs:
                for run in paragraph.runs:
                    run.font.size = Pt(9)
    doc.add_paragraph()


def _paint_sheet(sheet, header_row: int, money_columns: tuple[int, ...], hour_column: int | None = None, widths: dict[str, int] | None = None) -> None:
    header_fill = PatternFill("solid", fgColor="1C211C")
    header_font = Font(color="F7F4EE", bold=True, name="Calibri", size=11)
    title_font = Font(bold=True, name="Calibri", size=14, color="1C211C")
    thin = Border(
        left=Side(style="thin", color="E4DDD0"),
        right=Side(style="thin", color="E4DDD0"),
        top=Side(style="thin", color="E4DDD0"),
        bottom=Side(style="thin", color="E4DDD0"),
    )
    sheet["A1"].font = title_font
    for cell in sheet[header_row]:
        if cell.value:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(wrap_text=True, vertical="center")
    for row in sheet.iter_rows(min_row=header_row + 1):
        for cell in row:
            cell.font = Font(name="Calibri", size=11)
            cell.border = thin
            cell.alignment = Alignment(vertical="center")
    for column in money_columns:
        for cell in sheet.iter_cols(min_col=column, max_col=column, min_row=header_row + 1):
            for item in cell:
                if isinstance(item.value, (int, float)):
                    item.number_format = "#,##0"
    if hour_column:
        for cell in sheet.iter_cols(min_col=hour_column, max_col=hour_column, min_row=header_row + 1):
            for item in cell:
                if isinstance(item.value, (int, float)):
                    item.number_format = "0"
    default = {"A": 14, "B": 62, "C": 22, "D": 20, "E": 24, "F": 28, "G": 20}
    if widths:
        default.update(widths)
    for letter, width in default.items():
        if letter in get_column_letter(sheet.max_column) or ord(letter) - 64 <= sheet.max_column:
            sheet.column_dimensions[letter].width = width
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 1
    sheet.sheet_properties.pageSetUpPr.fitToPage = True


if __name__ == "__main__":
    main()
