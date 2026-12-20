"""Reconstruct table headers while retaining physical row and page locations."""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


def compact(value):
    return re.sub(r'[^а-яa-z0-9]', '', str(value).lower().replace('ё', 'е'))


def money_value(value):
    text = re.sub(r'\s+', '', str(value)).replace('\xa0', '')
    text = re.sub(r'(?:руб\.?|₽)$', '', text, flags=re.I)
    if re.fullmatch(r'\d+-\d{2}', text):
        text = text.replace('-', '.')
    if not re.fullmatch(r'-?\d+(?:[,.]\d{1,2})?', text):
        return None
    try:
        return Decimal(text.replace(',', '.'))
    except InvalidOperation:
        return None


def column_numbers(cells):
    nonempty = [str(c).strip() for c in cells if str(c).strip()]
    return len(nonempty) >= 3 and all(re.fullmatch(r'\d{1,2}[а-яa-z]?', c, re.I) for c in nonempty)


@dataclass
class TableView:
    table: object
    headers: list[str]
    rows: list[tuple[int, list[str]]]
    columns: dict[str, int]
    continuation: bool = False


def map_columns(headers):
    h = [compact(v) for v in headers]
    result = {}
    for i, value in enumerate(h):
        if 'наименован' in value or 'наимено' in value or 'названиеуслуг' in value:
            result.setdefault('name', i)
        if 'реквизит' in value and ('документ' in value or 'первичн' in value):
            result['proof'] = i
        if 'стротчет' in value or 'страниц' in value:
            result['pages'] = i
        if 'колво' in value or 'количес' in value:
            result.setdefault('quantity', i)
        if 'едизмер' in value or 'единицаизмер' in value or 'едизме' in value or 'едизм' in value:
            result.setdefault('unit', i)
        if 'условноеобознач' in value:
            result['unit'] = i
        if any(w in value for w in ('стоимост', 'стоимос', 'сумма', 'фактическиезатрат')) and not any(w in value for w in ('акциз', 'налогапредъяв', 'единицу', 'единицы')):
            if 'фактическ' in value:
                result['actual'] = i
            if 'калькуляц' in value:
                result['estimate'] = i
            if 'коплате' in value or 'принимаем' in value:
                result['payable'] = i
    if 'proof' in result:
        costs = [i for i, v in enumerate(h) if any(w in v for w in ('стоимост', 'сумма')) and 'единиц' not in v]
        before = [i for i in costs if i < result['proof']]
        after = [i for i in costs if i > result['proof']]
        if before:
            result.setdefault('estimate', before[-1])
        if after:
            if result.get('actual') is None or result['actual'] <= result['proof']:
                result['actual'] = after[0]
    else:
        costs = [i for i,v in enumerate(h) if ('стоимос' in v or v in {'сумма','суммаруб'}) and not any(w in v for w in ('акциз','налогапредъяв','единиц'))]
        if costs:
            result['amount'] = costs[-1]
    return result


def _data_row(cells, name_col):
    if name_col >= len(cells) or len(re.findall(r'[а-яa-z]', cells[name_col], re.I)) < 3:
        return False
    if re.search(r'итого|всего', cells[name_col], re.I):
        return False
    if any(w in compact(cells[name_col]) for w in ('наименован', 'наимено', 'единицаизмер')):
        return False
    numeric = [money_value(c) for i, c in enumerate(cells) if i != name_col]
    return any(v is not None for v in numeric) and not column_numbers(cells)


def table_views(doc):
    """Use all header levels, skip column numbering, inherit only adjacent compatible grids."""
    previous = None
    for table in doc.tables:
        grid = getattr(table, 'raw_rows', [])
        if grid:
            numbered = list(enumerate(grid, 1))
        else:
            numbered = [(table.header_row, table.headers), *table.rows]
        width = max((len(c) for _, c in numbered), default=0)
        if not width:
            continue
        header_rows = []
        first = None
        columns = {}
        headers = []
        for i, (_, cells) in enumerate(numbered[:12]):
            if columns.get('name') is not None and _data_row(cells, columns['name']):
                first = i
                break
            if not column_numbers(cells):
                header_rows.append(cells)
            headers = [' '.join(dict.fromkeys(r[col].strip() for r in header_rows if col < len(r) and r[col].strip())) for col in range(width)]
            columns = map_columns(headers)
        continuation = False
        if first is None:
            # A headerless continuation needs both adjacency and the same column geometry.
            if previous and table.page and previous.table.page and table.page == previous.table.page + 1 and len(previous.headers) == width:
                name_col = previous.columns.get('name')
                if name_col is not None and _data_row(numbered[0][1], name_col):
                    first, headers, columns, continuation = 0, previous.headers, previous.columns, True
            if first is None:
                continue
        rows = [(n, list(c) + [''] * (width-len(c))) for n, c in numbered[first:] if not column_numbers(c)]
        view = TableView(table, headers, rows, columns, continuation)
        previous = view
        yield view


def row_location(doc, view, rowno, cells):
    from app.auditor.extract import locate
    label = f'таблица {view.table.index}, строка {rowno}'
    place = locate(doc, label, ' | '.join(cells))
    if view.table.page:
        place.update(page=view.table.page, label=f'страница {view.table.page}, {label}')
    return place
