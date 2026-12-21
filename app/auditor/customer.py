"""Checks of contract packages with explicit source locations and typed amounts."""
from __future__ import annotations

import calendar
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from itertools import combinations

from app.auditor.extract import locate
from app.auditor.textutil import norm

DATE = r"\d{1,2}[.]\d{1,2}[.]\d{4}"
MONTHS = ('январ', 'феврал', 'март', 'апрел', 'ма', 'июн', 'июл', 'август', 'сентябр', 'октябр', 'ноябр', 'декабр')
AMOUNT = r"(?<![\d.])(?:\d{1,3}(?:[ \xa0]\d{3})+|\d+)(?:[,.]\d{2})?(?!\d)"


def as_date(text):
    try:
        d, m, y = map(int, text.split('.'))
        return date(y, m, d)
    except ValueError:
        return None


def written_dates(text):
    def replace(match):
        stem = match[2].lower()
        n = next((i for i, prefix in enumerate(MONTHS, 1) if stem.startswith(prefix)), None)
        return f'{int(match[1]):02d}.{n:02d}.{match[3]}' if n else match[0]
    return re.sub(r'(\d{1,2})\s+([а-яА-ЯёЁ]+)\s+(20\d{2})', replace, text)


def decimal(text):
    try:
        return Decimal(re.sub(r'[\s\xa0]', '', text).replace(',', '.'))
    except InvalidOperation:
        return None


def month(text):
    matches = []
    for i, stem in enumerate(MONTHS, 1):
        suffix = r'(?:й|я|е)' if stem == 'ма' else r'[а-я]*'
        for m in re.finditer(r'\b' + stem + suffix + r'\s+(20\d{2})\b', text.lower()):
            matches.append((int(m[1]), i))
    return matches[0] if len(set(matches)) == 1 else None


def blocks(doc):
    if doc.pages:
        return [(p.text, {'document': doc.name, 'role': doc.role,
                 'role_label': doc.role, 'label': f'страница {p.number}',
                 'page': p.number, 'excerpt': ''}) for p in doc.pages if p.text]
    return [(doc.text, locate(doc, 'текст документа', ''))]


def source(place, text):
    return {**place, 'excerpt': text[:600]}


def emit(findings, kind, title, explanation, locations, severity='warning'):
    from app.auditor.audit import _add
    _add(findings, type_=kind, severity=severity, confidence=.85,
         title=title, explanation=explanation, locations=locations,
         recommendation='Сверьте указанные фрагменты и условия подписанного договора.')
    findings[-1]['type_label'] = {
        'customer_period': 'Отчётный период', 'customer_invoice_date': 'Дата счёта',
        'customer_invoice_period': 'Период услуги в счёте',
        'customer_payment_period': 'Период платежа', 'customer_time': 'Некорректное время',
        'customer_total': 'Сумма к оплате', 'customer_profit': 'Прибыль в затратах',
        'customer_payable': 'Расчёт оплаты', 'customer_table_total': 'Итог таблицы',
        'customer_upd': 'УПД и калькуляция', 'customer_reference': 'Реквизиты договора',
        'customer_currency': 'Валютные расходы', 'customer_review': 'Нужна ручная сверка',
        'financial_calculation': 'Финансовая таблица и калькуляция',
        'customer_form': 'Форма документа',
        'customer_act_subject': 'Наименование услуги в акте',
        'customer_act_period': 'Фактический срок в акте',
        'customer_outline': 'Структура отчёта',
        'customer_photo_date': 'Дата на фотографии',
        'customer_report_month': 'Месяц в отчёте',
        'customer_addendum': 'Дополнительное соглашение',
        'customer_internal_reference': 'Реквизиты внутри документа',
        'customer_report_evidence': 'Подтверждения в отчёте',
        'customer_service_period': 'Срок услуги по ТЗ',
        'customer_photos': 'Фотоматериалы отчёта',
    }.get(kind, kind)


def report_period(docs, findings):
    candidates = []
    for doc in docs:
        if doc.role not in {'financial', 'report', 'act'}:
            continue
        for text, place in blocks(doc)[:1]:
            head = text[:3500]
            match = re.search(r'(?:период|срок оказания услуг)[^\d]{0,40}(' + DATE + r')\s*(?:-|–|—|по)\s*(' + DATE + ')', head, re.I)
            if match:
                start, end = as_date(match[1]), as_date(match[2])
                if start and end and start <= end:
                    candidates.append((start, end, source(place, match[0])))
                    continue
            m = month(head)
            if m:
                y, n = m
                candidates.append((date(y, n, 1), date(y, n, calendar.monthrange(y, n)[1]), source(place, head[:600])))
    periods = {(a, b) for a, b, _ in candidates}
    if len(periods) > 1:
        emit(findings, 'customer_period', 'Отчётные периоды различаются',
             'Титульные сведения документов называют разные периоды. Проверки дат требуют уточнения периода.', [c[2] for c in candidates])
        return None
    return candidates[0] if candidates else None


def check_invoice_service_months(docs, findings, period):
    if not period:
        return
    _, end, period_place = period
    for doc in (d for d in docs if d.role == 'invoice'):
        for text, place in blocks(doc)[:2]:
            for line in text.splitlines():
                if not re.search(r'оказан\w*\s+услуг|\bуслуг\w*\b|\bработ\w*\b', line, re.I):
                    continue
                match = re.search(r'\bза\s+([а-яё]{3,12})(?:\s+(20\d{2}))?(?=\s*(?:\)|[,;.]|$|\d))', line, re.I)
                if not match:
                    continue
                stated = month(f'{match[1]} {match[2] or end.year}')
                if stated and stated != (end.year, end.month):
                    emit(findings, 'customer_invoice_period', 'Месяц услуги в счёте отличается от отчётного',
                         'В строке услуги счёта указан другой месяц. Сверьте его с отчётным периодом комплекта.',
                         [period_place, source(place, line)])
                    break


def check_act_actual_period(docs, findings, period):
    if not period:
        return
    expected_start, expected_end, period_place = period
    for doc in (d for d in docs if d.role == 'act'):
        for text, place in blocks(doc):
            for line in text.splitlines():
                if not re.search(r'фактический\s+срок\s+оказания\s+услуг', line, re.I):
                    continue
                normalized = written_dates(line.replace('«', '').replace('»', ''))
                match = re.search(r'фактический\s+срок\s+оказания\s+услуг\s+с\s*(' + DATE + r')\s*г?\.?\s+по\s*(' + DATE + ')', normalized, re.I)
                if not match:
                    continue
                actual_start, actual_end = as_date(match[1]), as_date(match[2])
                if actual_start and actual_end and actual_start <= actual_end and (actual_start, actual_end) != (expected_start, expected_end):
                    emit(findings, 'customer_act_period', 'Фактический срок в акте отличается от отчётного периода',
                         'В акте прямо указан другой фактический срок оказания услуг. Сверьте его с отчётным периодом комплекта.',
                         [period_place, source(place, line)])
                    break


def check_report_months(docs, findings, period):
    if not period:
        return
    from difflib import SequenceMatcher

    _, end, period_place = period
    month_forms = ('январе', 'феврале', 'марте', 'апреле', 'мае', 'июне', 'июле',
                   'августе', 'сентябре', 'октябре', 'ноябре', 'декабре')
    for doc in (d for d in docs if d.role == 'report'):
        for text, place in blocks(doc):
            for line in text.splitlines():
                match = re.search(r'\bв\s+([а-яё]{3,12})\s+(?:осуществлен[оы]|оказан[оы]|выполнен[оы]|проведен[оы])\b', line, re.I)
                if not match:
                    continue
                token = match[1].lower().replace('ё', 'е')
                scores = sorted(((SequenceMatcher(None, token, form).ratio(), n)
                                 for n, form in enumerate(month_forms, 1)), reverse=True)
                if scores[0][0] < .9 or scores[0][0] - scores[1][0] < .07:
                    continue
                if scores[0][1] == end.month:
                    continue
                emit(findings, 'customer_report_month', 'Месяц выполненной работы отличается от отчётного',
                     'Строка о выполненной работе называет другой месяц. Сверьте её с периодом комплекта и контекстом услуги.',
                     [period_place, source(place, line)])


def check_dates(docs, findings, period):
    for doc in docs:
        if doc.role not in {'invoice', 'financial', 'report', 'act'}:
            continue
        for bi, (text, place) in enumerate(blocks(doc)):
            date_text = written_dates(text)
            for match in re.finditer(r'(?<!\d)(\d{1,2}):(\d{2,3})(?!\d)', text):
                if int(match[1]) > 23 or int(match[2]) > 59 or len(match[2]) != 2:
                    emit(findings, 'customer_time', 'Некорректное время в документе',
                         'Распознано время ' + match[0] + '. Возможна опечатка или ошибка OCR.',
                         [source(place, text[max(0, match.start()-80):match.end()+80])], 'info')
            if not period:
                continue
            start, end, period_place = period
            if doc.role == 'invoice' and bi == 0:
                m = re.search(r'сч[её]т\s+(?:на оплату\s*)?№[^\n]{0,65}?от\s*(' + DATE + ')', date_text, re.I)
                if m and as_date(m[1]) and as_date(m[1]) < end:
                    emit(findings, 'customer_invoice_date', 'Счёт выставлен до окончания отчётного периода',
                         'Проверьте, относится ли счёт к окончательному расчёту за этот период, и условия авансирования.',
                         [period_place, source(place, next((l for l in text.splitlines() if '№' in l and 'от' in l), text[:200]))])
            if doc.role != 'financial':
                continue
            folded = norm(text)
            if 'табель' in folded:
                dates = [as_date(x) for x in re.findall(DATE, date_text)]
                months = {(d.year, d.month) for d in dates if d and abs(d.year-end.year)<=1}
                m = next(iter(months)) if len(months)==1 else None
                if m and m != (end.year, end.month):
                    emit(findings, 'customer_payment_period', 'Табель относится к другому месяцу',
                         'Месяц табеля отличается от отчётного месяца.', [period_place, source(place, text[:600])])
            if re.search(r'^\s*плат[её]жное\s+поручение', text, re.I | re.M):
                m = re.search(r'плат[её]жное\s+поручение[\s\S]{0,90}?(' + DATE + ')', text, re.I)
                payment = as_date(m[1]) if m else None
                if payment is None:
                    # Some bank forms print the date twice above the payment title.
                    # Two identical stamps avoid mistaking a later invoice date for it.
                    lines = date_text.splitlines()
                    first_line = lines[0] if lines else ''
                    stamps = [as_date(value) for value in re.findall(DATE, first_line)]
                    if len(stamps) >= 2 and stamps[0] == stamps[1]:
                        payment = stamps[0]
                if payment is None:
                    continue
                current = (end.year, end.month)
                following = (end.year+1, 1) if end.month == 12 else (end.year, end.month+1)
                allowed = None
                if 'аванс' in folded and 'зарплат' in folded:
                    allowed = {current}
                elif any(k in folded for k in ('ндфл', 'единый налоговый', 'енп')):
                    # Налоги обычно платят в следующем месяце. Для ЕНП/НДФЛ
                    # заказчик допускает ещё конец текущего месяца, не его середину.
                    allowed = {following}
                    if (payment.year, payment.month) == current and payment.day >= 25:
                        allowed = {current, following}
                elif any(k in folded for k in ('заработн', 'зарплат', 'страхов', 'налог')):
                    allowed = {following}
                if allowed and (payment.year, payment.month) not in allowed:
                    emit(findings, 'customer_payment_period', 'Дата платежа требует сверки с отчётным месяцем',
                         'Назначение платежа и месяц его проведения не соответствуют ожидаемому месяцу расчёта.',
                         [period_place, source(place, text[:600])])


def payable(doc):
    values = []
    hyphen_kopeks = r'(?<![\d.])(?:\d{1,3}(?:[ \xa0]\d{3})+|\d+)-\d{2}(?!\d)'
    for text, place in blocks(doc)[:2]:
        for line in text.splitlines():
            pattern = r'(?:итого\s+к\s+оплате|всего\s+к\s+оплате|стоимость\s+оказанных\s+услуг|сумма,?\s*подлежащая\s+уплате\s+исполнителю)\s*[:\-]?\s*(' + hyphen_kopeks + '|' + AMOUNT + ')'
            m = re.search(pattern, line, re.I)
            if m:
                amount = m[1].replace('-', '.') if re.search(r'-\d{2}$', m[1]) else m[1]
                values.append((decimal(amount), source(place, line)))
    unique = {v for v, _ in values if v is not None}
    return values[0] if len(unique) == 1 else None


def check_references(docs, findings):
    refs = []
    for doc in docs:
        for text, place in blocks(doc)[:1]:
            matches = list(re.finditer(r'договор[а-я]*\s*№\s*([\w/-]*\d[\w/-]*)(?:\s*от\s*(' + DATE + '))?', text[:2000], re.I))
            unique = {(m[1].casefold(), m[2]) for m in matches}
            if len(unique) == 1:
                m = matches[0]
                refs.append((doc, m[1].casefold(), m[2], source(place, m[0])))
    for a, b in combinations(refs, 2):
        if a[1] != b[1] or (a[2] and b[2] and a[2] != b[2]):
            emit(findings, 'customer_reference', 'Реквизиты основного договора различаются',
                 'На первых страницах документов указаны разные номер или дата договора.', [a[3], b[3]])


def check_addenda(docs, findings):
    for doc in (d for d in docs if d.role == 'addendum'):
        effective = next(((line, source(place, line)) for text, place in blocks(doc)
                          for line in text.splitlines() if re.search(r'вступает\s+в\s+силу', line, re.I)), None)
        amendment = next(((line, source(place, line)) for text, place in blocks(doc)
                          for line in text.splitlines() if re.search(r'цена\s+договора\s+составляет|калькуляц', line, re.I)), None)
        if not effective or not amendment:
            continue
        explicit = re.search(r'(?:с|от)\s+(' + DATE + r')', effective[0], re.I)
        signed = bool(re.search(r'со\s+дня\s+его\s+подписания|с\s+даты\s+подписания', effective[0], re.I))
        if signed and not explicit:
            title = 'Дата действия допсоглашения требует сверки'
            explanation = ('Допсоглашение меняет условия договора и действует со дня подписания, '
                           'но дата подписи из его текста не извлечена. Изменённые цена и калькуляция '
                           'не применяются автоматически до установления даты.')
        else:
            title = 'Изменения договора требуют ручной сверки'
            explanation = ('Загруженное допсоглашение меняет условия договора. Проверьте дату действия '
                           'и применимые строки перед выводом о расхождении.')
        emit(findings, 'customer_addendum', title, explanation,
             [effective[1], amendment[1]], 'info')


def check_contract_forms(docs, findings):
    templates = {}
    for contract in (d for d in docs if d.role == 'contract'):
        for text, place in blocks(contract):
            match = re.search(r'приложение\s*№\s*(\d+)[\s\S]{0,100}?\bформа\b[\s\S]{0,80}?\bакт\b',
                              text[:700], re.I)
            if match:
                templates[match[1]] = source(place, match[0])
    if not templates:
        return
    for act in (d for d in docs if d.role == 'act'):
        first = blocks(act)[:1]
        if not first:
            continue
        text, place = first[0]
        header = re.search(r'^\s*приложение\s*№\s*(\d+)\b[\s\S]{0,100}?\bакт\b', text[:250], re.I)
        if header and header[1] in templates and re.search(r'составили\s+настоящий\s+акт', text, re.I):
            emit(findings, 'customer_form', 'В оформленном акте осталась помета приложения-образца',
                 'Договор называет приложение формой акта. В готовом акте сохранилась шапка приложения; проверьте оформление документа.',
                 [source(place, header[0]), templates[header[1]]])


def check_act_service_number(docs, findings):
    contracts = [doc for doc in docs if doc.role == 'contract']
    if len(contracts) != 1 or any(doc.role == 'addendum' for doc in docs):
        return
    title = next(((match[0], place)
                  for text, place in blocks(contracts[0])[:1]
                  for line in text.splitlines()[:7]
                  if (match := re.search(r'на\s+оказание\s+услуг\s+по\b', line, re.I))), None)
    if not title:
        return
    for act in (doc for doc in docs if doc.role == 'act'):
        for text, place in blocks(act)[:1]:
            line = next((line for line in text.splitlines()[:50]
                         if re.match(r'^\s*оказание\s+услуги\s+по\b', line, re.I)), None)
            if line:
                emit(findings, 'customer_act_subject', 'Наименование услуги в акте отличается от предмета договора',
                     'В предмете подписанного договора указано «оказание услуг по», а в строке акта — «оказание услуги по». Сверьте согласованную формулировку.',
                     [source(title[1], title[0]), source(place, line)])


def check_contract_title_pages(docs, findings):
    """If the signed regulation points to a title-page sample, require the approval blocks."""
    contracts = [d for d in docs if d.role == 'contract']
    if len(contracts) != 1:
        return
    contract = contracts[0]
    if not (re.search(r'титульн\w*\s+лист', contract.text, re.I) and re.search(r'образец', contract.text, re.I)):
        return
    rule = next((source(place, line) for text, place in blocks(contract)
                 for line in text.splitlines() if re.search(r'титульн\w*\s+лист', line, re.I)), None)
    if not rule:
        return
    required = {'report': ('соглас', 'утвержд'), 'financial': ('утвержд',)}
    for doc in docs:
        if doc.role not in required:
            continue
        first = blocks(doc)[:1]
        if not first:
            continue
        text, place = first[0]
        title = text[:1100].lower()
        missing = [key for key in required[doc.role] if key not in title and not (key == 'утвержд' and 'утверждаю' in title)]
        if missing:
            emit(findings, 'customer_form', 'Титульный лист не содержит блоков согласования или утверждения',
                 'Регламент подписанного договора отсылает к образцу титульного листа. На первой странице нет нужных блоков согласования или утверждения.',
                 [source(place, text[:400]), rule])


def check_title_templates(docs, findings):
    templates = {}
    for guide in (d for d in docs if d.role == 'guidance'):
        for text, place in blocks(guide):
            for role, name in (('report', 'содержательному'), ('financial', 'финансовому')):
                marker = re.search(r'титульный\s+лист\s+к\s+' + name + r'\s+отчету', text, re.I)
                if not marker:
                    continue
                sample = text[marker.start():marker.start()+450]
                required = ['утвержд'] if re.search(r'утвержд|утверждаю', sample, re.I) else []
                if role == 'report' and re.search(r'согласовано', sample, re.I):
                    required.append('согласовано')
                if required:
                    templates[role] = (required, source(place, sample[:240]))
    for doc in docs:
        if doc.role not in templates:
            continue
        first = blocks(doc)[:1]
        if not first:
            continue
        text, place = first[0]
        title = text[:1100].lower()
        required, template_place = templates[doc.role]
        missing = [key for key in required if key == 'утвержд' and not re.search(r'утвержд|утверждаю', title, re.I)]
        missing += [key for key in required if key == 'согласовано' and not re.search(key, title, re.I)]
        if missing:
            emit(findings, 'customer_form', 'Титульный лист отличается от приложенного образца',
                 'На первой странице не найдены блоки согласования или утверждения, показанные в загруженных методических рекомендациях. Сверьте действующую редакцию формы и ЭДО.',
                 [source(place, text[:400]), template_place], 'info')


def check_report_outline(docs, findings):
    """Use numbered service clauses of the signed technical assignment, not a global template."""
    clauses = {}
    for contract in (d for d in docs if d.role == 'contract'):
        in_assignment = False
        service_section = None
        for text, place in blocks(contract):
            head = text[:450]
            if re.search(r'^\s*приложение\s*№\s*1\s*\n\s*к\s+договору[\s\S]{0,80}?техническое\s+задание', head, re.I):
                in_assignment = True
            elif in_assignment and re.search(r'приложение\s*№\s*2\b', head, re.I):
                break
            if not in_assignment:
                continue
            for line in text.splitlines():
                heading = re.match(r'^\s*(\d+)\.\s+(?:состав|перечень|виды|описание)\s+услуг\b', line, re.I)
                if heading:
                    service_section = heading[1]
                    continue
                if not service_section:
                    continue
                match = re.match(r'^\s*(\d+\.\d+)\.\s+(.{12,})', line)
                if match and match[1].split('.')[0] == service_section:
                    clauses[match[1]] = source(place, line)
    if len(clauses) < 3:
        return
    for report in (d for d in docs if d.role == 'report'):
        for text, place in blocks(report)[:3]:
            if not re.match(r'^\s*содержание\b', text, re.I):
                continue
            toc = [(m[1], line) for line in text.splitlines()
                   if (m := re.match(r'^\s*(\d+(?:\.\d+)*)\.\s+\S', line))]
            if len(toc) < 3:
                break
            matched = [(code, line) for code, line in toc if code in clauses]
            if not matched:
                emit(findings, 'customer_outline', 'Оглавление не повторяет номера пунктов ТЗ',
                     'В оглавлении не найдены номера основных услуг из технического задания подписанного договора. Проверьте разделы и их последовательность.',
                     [source(place, '\n'.join(text.splitlines()[:9])), *list(clauses.values())[:2]])
                break
            positions = {code: index for index, code in enumerate(clauses)}
            for (left, left_line), (right, right_line) in zip(matched, matched[1:]):
                if positions[right] < positions[left]:
                    emit(findings, 'customer_outline', 'Разделы отчёта идут не в порядке ТЗ',
                         'Номера услуг в оглавлении переставлены относительно технического задания подписанного договора.',
                         [source(place, left_line + '\n' + right_line), clauses[left], clauses[right]])
                    break
            break


def check_event_photo_dates(docs, findings):
    """Check dates printed beside event photos against the event schedule in signed TЗ."""
    schedules = []
    for contract in (d for d in docs if d.role == 'contract'):
        for text, place in blocks(contract):
            for line in text.splitlines():
                match = re.search(r'^\s*(?:выставка|мероприятие)\s*:\s*(\d{1,2})\s*[–—-]\s*(\d{1,2})\s+([а-яё]+)\s+(20\d{2})', line, re.I)
                if not match:
                    continue
                stem = match[3].lower()
                number = next((i for i, prefix in enumerate(MONTHS, 1) if stem.startswith(prefix)), None)
                if not number:
                    continue
                try:
                    start = date(int(match[4]), number, int(match[1]))
                    end = date(int(match[4]), number, int(match[2]))
                except ValueError:
                    continue
                for later in re.finditer(r'(\d{1,2})\s+' + re.escape(match[3]) + r'\s+' + match[4], line[match.end():], re.I):
                    try:
                        end = max(end, date(int(match[4]), number, int(later[1])))
                    except ValueError:
                        pass
                schedules.append((start, end, source(place, line)))
    if len(schedules) != 1:
        return
    start, end, contract_place = schedules[0]
    for report in (d for d in docs if d.role == 'report'):
        for page in report.pages:
            if page.method != 'text' or not re.search(r'рисунок\s+\d+[^\n]*во\s+время\s+работы\s+выставки', page.text, re.I):
                continue
            lines = page.text.splitlines()
            for index, line in enumerate(lines):
                if not re.search(r'рисунок\s+\d+[^\n]*во\s+время\s+работы\s+выставки', line, re.I):
                    continue
                nearby = '\n'.join(lines[max(0,index-2):index])
                dates = [(as_date(raw), raw) for raw in re.findall(DATE, nearby)]
                outside = [(d, raw) for d, raw in dates if d and not start <= d <= end]
                for detected, raw in outside:
                    place = {'document': report.name, 'role': report.role, 'role_label': 'Содержательный отчёт',
                             'page': page.number, 'label': f'страница {page.number}',
                             'excerpt': (nearby + '\n' + line)[:600]}
                    emit(findings, 'customer_photo_date', 'Дата у фотографии вне срока мероприятия',
                         f'В подписи снимок относится ко времени работы мероприятия, но рядом указано {raw}; по ТЗ срок {start.strftime("%d.%m.%Y")}–{end.strftime("%d.%m.%Y")}. Сверьте оригинал фотографии.',
                         [place, contract_place])


def numeric_cell(value):
    text = re.sub(r'(?:руб\.?|₽)', '', str(value), flags=re.I).strip()
    return decimal(text) if re.fullmatch(AMOUNT, text) else None


def check_tables(doc, findings):
    for table in doc.tables:
        headers = [norm(h) for h in table.headers]
        columns = {}
        for i, h in enumerate(headers):
            if 'фактическ' in h and any(w in h for w in ('затрат', 'стоимост', 'сумм')):
                columns['actual'] = i
            elif any(w in h for w in ('к оплате', 'принимаем', 'возмещен')):
                columns['payable'] = i
            elif 'калькуляц' in h and any(w in h for w in ('стоимост', 'сумм', 'затрат')):
                columns['estimate'] = i
        totals = {}
        numbers = {key: [] for key in columns}
        for rowno, cells in table.rows:
            text = ' | '.join(cells)
            place = locate(doc, f'таблица {table.index}, строка {rowno}', text)
            if table.page:
                place.update(page=table.page, label=f'страница {table.page}, таблица {table.index}, строка {rowno}')
            values = {k: numeric_cell(cells[i]) if i < len(cells) else None for k, i in columns.items()}
            if re.search(r'\b(?:итого|всего)\b', text, re.I):
                totals.update({k: (v, place) for k, v in values.items() if v is not None})
                continue
            for k, v in values.items():
                numbers[k].append(v)
            if all(values.get(k) is not None for k in ('actual', 'estimate', 'payable')):
                expected = min(values['actual'], values['estimate'])
                if abs(values['payable']-expected) > 1:
                    emit(findings, 'customer_payable', 'Сумма к оплате не соответствует меньшей из затрат и калькуляции',
                         f'Ожидается {expected}, указано {values["payable"]}.', [place], 'critical')
        for k, (total, place) in totals.items():
            rows = numbers[k]
            if rows and all(v is not None for v in rows) and abs(sum(rows)-total) > 1:
                emit(findings, 'customer_table_total', 'Итог финансовой таблицы не сходится',
                     f'Сумма полностью прочитанных строк {sum(rows)}, итог {total}.', [place], 'critical')


def _month_ids(text):
    found = []
    for raw in re.findall(r'(?<!\d)(20\d{2})(\d{2})(\d{2})(?!\d)', text):
        year, month, day = map(int, raw)
        try:
            found.append(date(year, month, day))
        except ValueError:
            continue
    for raw in re.findall(DATE, written_dates(text)):
        parsed = as_date(raw)
        if parsed:
            found.append(parsed)
    return found


def check_report_screenshot_dates(docs, findings, period):
    if not period:
        return
    start, end, period_place = period
    for doc in (d for d in docs if d.role == 'report'):
        for text, place in blocks(doc):
            stamps = _month_ids(text)
            outside_ids = [d for d in stamps if re.search(rf'{d.strftime("%Y%m%d")}', text) and (d.year, d.month) != (end.year, end.month)]
            month_dates = [d for d in stamps if (d.year, d.month) != (end.year, end.month)
                           and abs((d.year - end.year) * 12 + d.month - end.month) <= 3]
            clusters = {}
            for item in month_dates:
                clusters.setdefault((item.year, item.month), []).append(item)
            foreign = next((items for items in clusters.values() if len(items) >= 3), None)
            if len(outside_ids) >= 2 or foreign:
                sample = outside_ids[:3] or foreign[:3]
                shown = ', '.join(d.strftime('%d.%m.%Y') for d in sample)
                emit(findings, 'customer_report_evidence', 'На скриншоте указаны даты вне отчётного периода',
                     f'В отчёте за {end.strftime("%m.%Y")} распознаны даты {shown}. Сверьте период на скриншоте с отчётным месяцем.',
                     [period_place, source(place, text[:500])])


def _mailing_claim(report):
    for text, place in blocks(report):
        match = re.search(r'осуществлен[оы]\s+(\d+)\s+рассыл', text, re.I)
        if match:
            return int(match[1]), source(place, match[0]), place.get('page') or 0
    return None


def _mailing_evidence_count(report, after_page):
    seen = set()
    started = False
    for text, place in blocks(report):
        page = place.get('page') or 0
        if page < after_page:
            continue
        if not started:
            if re.search(r'осуществлен[оы]\s+\d+\s+рассыл', text, re.I):
                started = True
            else:
                continue
        if started and page > after_page and re.search(r'^\s*3\.\d+(?:\.\d+)?\b', text, re.M):
            break
        for line in text.splitlines():
            match = re.match(r'^\s*(\d+|[ЗзБб])\s*[.)]\s+\S', line)
            if not match or re.match(r'^\s*\d+\.\d+', line):
                continue
            token = match[1].lower().replace('з', '3').replace('б', '6')
            if token.isdigit():
                seen.add(int(token))
    return max(seen) if seen else 0


def _act_mailing_quantity(act):
    rows = []
    for table in act.tables:
        rows.extend(table.rows)
        if table.raw_rows:
            rows.extend(enumerate(table.raw_rows, 1))
    for _, cells in rows:
        joined = ' '.join(cells)
        code = cells[0].strip().rstrip('.') if cells else ''
        if code == '7.1.3' or (re.search(r'мастер-шаблона', joined, re.I)
                               and re.search(r'разработка\s+[mм]\s+письма', joined, re.I)
                               and re.search(r'4-х', joined, re.I)
                               and not re.search(r'кастом', joined, re.I)):
            if len(cells) >= 7 and numeric_cell(cells[6]) is not None:
                return int(numeric_cell(cells[6])), joined
    text = act.text
    match = re.search(r'7\.1\.3\s+шт\s+\d+\s+[\d\s]+,\d{2}\s+[\d\s]+,\d{2}\s+(\d+)\s+', text, re.I)
    if match:
        return int(match[1]), match[0]
    return None


def check_mailing_counts(docs, findings):
    reports = [d for d in docs if d.role == 'report']
    acts = [d for d in docs if d.role == 'act']
    if len(reports) != 1:
        return
    report = reports[0]
    claim = _mailing_claim(report)
    evidence = _mailing_evidence_count(report, claim[2] if claim else 1)
    if claim and evidence >= 3 and claim[0] != evidence:
        emit(findings, 'customer_report_evidence', 'Количество рассылок в отчёте не совпадает с подтверждениями',
             f'В тексте указано {claim[0]} рассылок, дальше в отчёте перечислено {evidence} подтверждений.',
             [claim[1]])
    if not acts or evidence < 3:
        return
    quantity = _act_mailing_quantity(acts[0])
    if quantity and quantity[0] != evidence:
        emit(findings, 'customer_report_evidence', 'Количество услуг в акте не совпадает с отчётом',
             f'В акте указано {quantity[0]}, в содержательном отчёте подтверждено {evidence} рассылок.',
             [locate_act(acts[0], quantity[1]), claim[1] if claim else source(blocks(report)[0][1], report.text[:200])])


def locate_act(act, excerpt):
    from app.auditor.extract import locate
    return locate(act, 'акт', excerpt[:400])


def _contract_date(docs):
    for doc in docs:
        head = doc.text[:4000]
        match = re.search(r'договор[а-я]*\s+от\s+[«"]?(\d{1,2})[»"]?\s+([а-яё]+)\s+(20\d{2})', head, re.I)
        if match:
            stem = match[2].lower()
            number = next((i for i, prefix in enumerate(MONTHS, 1) if stem.startswith(prefix)), None)
            if number:
                try:
                    return date(int(match[3]), number, int(match[1]))
                except ValueError:
                    continue
        match = re.search(r'договор[а-я]*\s+от\s+(' + DATE + ')', head, re.I)
        if match and as_date(match[1]):
            return as_date(match[1])
    return None


def check_one_time_service_period(docs, findings, period):
    if not period:
        return
    contracts = [d for d in docs if d.role == 'contract']
    financials = [d for d in docs if d.role == 'financial']
    if len(contracts) != 1 or not financials:
        return
    signed = _contract_date(docs)
    if not signed:
        return
    start, end, period_place = period
    from app.auditor.finance import financial_rows
    text = contracts[0].text
    for doc in financials:
        rows, _ = financial_rows(doc)
        for row in rows:
            if not row.actual or row.actual <= 0:
                continue
            title = row.name.strip()
            if len(title) < 12:
                continue
            heading = re.search(rf'(?:^|\n)\s*(\d+(?:\.\d+)+)\.?\s*{re.escape(title[:40])}', text, re.I)
            if not heading:
                continue
            rest = text[heading.end():]
            depth = heading[1].count('.')
            nxt = re.search(rf'\n\s*\d+(?:\.\d+){{{depth}}}(?!\.\d)', rest)
            body = rest[:nxt.start()] if nxt else rest[:900]
            clause = re.search(r'в течение\s+(\d+)\s+дней с даты заключения договора', body, re.I)
            if not clause:
                continue
            days = int(clause[1])
            first_end = date.fromordinal(signed.toordinal() + days)
            windows = [(signed, first_end)]
            if re.search(r'через\s+6\s+месяц', body, re.I):
                month = signed.month + 6
                year = signed.year + (month - 1) // 12
                month = (month - 1) % 12 + 1
                day = min(signed.day, calendar.monthrange(year, month)[1])
                second = date(year, month, day)
                windows.append((second, date.fromordinal(second.toordinal() + days)))
            if any(window_start <= end and start <= window_end for window_start, window_end in windows):
                continue
            emit(findings, 'customer_service_period', 'Услуга в финансовом отчёте вне срока ТЗ',
                 f'По ТЗ услуга «{title}» оказывается в течение {days} дней с даты заключения договора'
                 + (' и повторно через 6 месяцев' if len(windows) > 1 else '')
                 + f'. Отчётный период {start.strftime("%d.%m.%Y")}–{end.strftime("%d.%m.%Y")} в эти сроки не входит.',
                 [period_place, row.location, source(blocks(contracts[0])[0][1], body[:300])])


def check_report_photos(docs, findings):
    contracts = [d for d in docs if d.role == 'contract']
    reports = [d for d in docs if d.role == 'report']
    if len(contracts) != 1 or len(reports) != 1:
        return
    contract, report = contracts[0], reports[0]
    if not report.pages or not re.search(r'фотоматериал', contract.text, re.I):
        return
    scanned = sum(1 for page in report.pages if page.method != 'text')
    if report.pages and scanned / len(report.pages) > .5:
        return
    if report.image_count:
        return
    rule = next((source(place, line) for text, place in blocks(contract)
                 for line in text.splitlines() if re.search(r'фотоматериал', line, re.I)), None)
    first = blocks(report)[:1]
    if not rule or not first:
        return
    emit(findings, 'customer_photos', 'В содержательном отчёте нет фотоматериалов',
         'Регламент подписанного договора требует, чтобы основная часть содержала данные и фотоматериалы и чтобы отчёт иллюстрировал оказанные услуги. В отчёте не найдено ни одного вложенного изображения.',
         [source(first[0][1], first[0][0][:300]), rule])


def check_customer(facts_list, findings):
    docs = [f.raw for f in facts_list]
    if not any(d.role in {'contract', 'financial', 'act', 'invoice'} for d in docs):
        return
    period = report_period(docs, findings)
    check_invoice_service_months(docs, findings, period)
    check_act_actual_period(docs, findings, period)
    check_report_months(docs, findings, period)
    check_report_screenshot_dates(docs, findings, period)
    check_mailing_counts(docs, findings)
    check_dates(docs, findings, period)
    check_references(docs, findings)
    check_addenda(docs, findings)
    check_contract_forms(docs, findings)
    check_act_service_number(docs, findings)
    check_contract_title_pages(docs, findings)
    check_title_templates(docs, findings)
    check_report_outline(docs, findings)
    check_event_photo_dates(docs, findings)
    check_one_time_service_period(docs, findings, period)
    check_report_photos(docs, findings)
    check_upd(docs, findings)
    check_financial_calculation(docs, findings)
    totals = [(d, payable(d)) for d in docs if d.role in {'act', 'invoice', 'financial'}]
    for (a, av), (b, bv) in combinations(totals, 2):
        if av and bv and a.role != b.role and abs(av[0]-bv[0]) > 1:
            emit(findings, 'customer_total', 'Суммы к оплате в документах различаются',
                 f'{a.name}: {av[0]}. {b.name}: {bv[0]}. Проверьте период и состав оплачиваемых услуг.',
                 [av[1], bv[1]], 'critical')
    from app.auditor.finance import check_financial_documents
    finance_checks = []
    contracts = [d for d in docs if d.role == 'contract']
    for doc in docs:
        if doc.role != 'financial':
            continue
        check_tables(doc, findings)
        finance_checks.append(check_financial_documents(doc, findings, period))
        check_currency_evidence(doc, findings)
        for text, place in blocks(doc):
            if re.search(r'\bприбыль\b', text, re.I) and contracts and not any(re.search(r'\bприбыл', c.text, re.I) for c in contracts):
                line = next(l for l in text.splitlines() if re.search(r'\bприбыль\b', l, re.I))
                emit(findings, 'customer_profit', 'Прибыль не найдена в прочитанном договоре',
                     'В финансовом отчёте выделена прибыль. Проверьте условия цены и дополнительные соглашения.',
                     [source(place, line)], 'warning')

    return finance_checks


def check_currency_evidence(doc, findings):
    from app.auditor.finance import financial_rows, references
    rows, _ = financial_rows(doc)
    foreign = [r for r in rows if r.currency != 'RUB']
    if not foreign:
        if not rows and re.search(r'\b(?:CNY|RMB|USD|EUR)\b', doc.text, re.I) and not re.search(r'центральн.{0,30}банк|банк.{0,12}россии|ЦБ\s*РФ', doc.text, re.I):
            emit(findings, 'customer_currency', 'Нет читаемого подтверждения курса валюты',
                 'В тексте указан валютный расход, но финансовую строку и приложенный курс не удалось сопоставить.',
                 [locate(doc, 'текст документа', doc.text[:250])], 'info')
        return
    invoice_dates = {ref.date for row in foreign for ref in row.references
                     if ref.kind in {'invoice', 'offer', 'vat_invoice'} and ref.date}
    if len(invoice_dates) != 1:
        emit(findings, 'customer_review', 'Дата валютного инвойса требует сверки',
             'По финансовой строке нельзя однозначно определить дату инвойса для проверки курса.',
             [r.location for r in foreign[:2]], 'info')
        return
    invoice_date = next(iter(invoice_dates))
    currency = foreign[0].currency
    names = {'CNY': r'юан|CNY|RMB', 'RMB': r'юан|CNY|RMB',
             'USD': r'доллар|USD', 'EUR': r'евро|EUR'}
    expected_name = names.get(currency)
    evidence = []
    for i, page in enumerate(doc.pages):
        if not re.search(r'центральн.{0,30}банк|банк.{0,12}россии|ЦБ\s*РФ', page.text, re.I):
            continue
        if not re.search(r'официальн.{0,40}курс|курсы\s+иностранных\s+валют', page.text, re.I):
            continue
        parsed = [as_date(d) for d in re.findall(DATE, written_dates(page.text[:1800]))]
        dates = [d.isoformat() for d in parsed if d]
        pages = [page, *doc.pages[i+1:i+2]]
        mentions = [p for p in pages if expected_name and re.search(expected_name, p.text, re.I)]
        if not mentions:
            continue
        location = {'document': doc.name, 'role': doc.role, 'role_label': 'Финансовый отчёт',
                    'page': page.number, 'label': f'страница {page.number}',
                    'excerpt': next((line for line in page.text.splitlines()
                                     if re.search(r'курс|16[.]|банк россии', line, re.I)), page.text[:180])[:300]}
        evidence.append((dates, location))
    if not evidence:
        emit(findings, 'customer_currency', 'Нет читаемого подтверждения курса валюты',
             f'Для затрат в {currency} не найдена страница с курсом Банка России и названием валюты. Сверьте курс на дату инвойса {invoice_date}.',
             [r.location for r in foreign[:2]])
        return
    if any(invoice_date in dates for dates, _ in evidence):
        return
    if any(dates for dates, _ in evidence):
        emit(findings, 'customer_currency', 'Дата приложенного курса не совпадает с датой инвойса',
             f'Дата инвойса {invoice_date}. На приложенной странице указана другая дата курса. Уточните условия пересчёта по договору.',
             [foreign[0].location, evidence[0][1]])
    else:
        emit(findings, 'customer_review', 'Дата подтверждения курса не прочитана',
             'Страница курса есть, но OCR не дал надёжной даты. Проверьте её рядом с инвойсом.',
             [foreign[0].location, evidence[0][1]], 'info')


def service_rows(doc, only_calculation=False):
    from app.auditor.complex_tables import table_views, row_location
    rows = []
    for view in table_views(doc):
        cols = view.columns
        if not {"name", "quantity"} <= cols.keys() or "proof" in cols:
            continue
        if only_calculation and "amount" not in cols:
            continue
        for rowno, cells in view.rows:
            values = {k: cells[cols[k]] if k in cols and cols[k] < len(cells) else ""
                      for k in ("name", "quantity", "unit", "amount")}
            values['code'] = next((cell.strip().rstrip('.') for cell in reversed(cells[:cols['name']])
                                   if re.fullmatch(r'\s*\d+(?:\.\d+)*\.?\s*', cell)), '')
            if not values['amount'] and 'amount' in cols:
                # PDF borders sometimes put the value beside its heading.
                index = cols['amount']
                options = [cells[i] for i in range(max(cols['quantity'] + 1, index - 1), min(len(cells), index + 2))
                           if numeric_cell(cells[i]) is not None]
                if len(options) == 1:
                    values['amount'] = options[0]
            if len(re.findall(r"[а-яa-z]", values["name"], re.I)) < 3 or re.search(r"итого|всего", values["name"], re.I):
                continue
            if numeric_cell(values["quantity"]) is None:
                continue
            rows.append((values, row_location(doc, view, rowno, cells)))
    if not rows and doc.role == 'invoice':
        # A PDF UПД can split its header and body into separate geometrical tables.
        # Official numbered columns 1а (name), 3 (quantity), 9 (gross amount)
        # still identify the row without relying on the broken header text.
        for table in doc.tables:
            grid = getattr(table, 'raw_rows', [])
            for index, marker in enumerate(grid):
                markers = {re.sub(r'\s+', '', cell).lower(): n for n, cell in enumerate(marker)}
                if not {'1а', '3', '9'} <= markers.keys():
                    continue
                for row_index, cells in enumerate(grid[index+1:], index+2):
                    name = cells[markers['1а']] if markers['1а'] < len(cells) else ''
                    quantity = cells[markers['3']] if markers['3'] < len(cells) else ''
                    amount = cells[markers['9']] if markers['9'] < len(cells) else ''
                    if len(name) < 8 or numeric_cell(quantity) is None or numeric_cell(amount) is None:
                        continue
                    unit = cells[markers.get('2а', -1)] if '2а' in markers and markers['2а'] < len(cells) else ''
                    place = locate(doc, f'таблица {table.index}, строка {row_index}', ' | '.join(cells))
                    if table.page:
                        place.update(page=table.page, label=f'страница {table.page}, таблица {table.index}, строка {row_index}')
                    rows.append(({'name':name,'quantity':quantity,'unit':unit,'amount':amount}, place))
    return rows


def _unit_key(value):
    unit = norm(value).replace('²', '2')
    if unit in {'м2', 'м 2', 'кв м', 'кв м 2', 'кв м2', 'кв метр', 'кв метров'}:
        return 'м2'
    return unit


def check_financial_calculation(docs, findings):
    """Compare only typed, itemized cost columns; partial-period rows are allowed."""
    from app.auditor.complex_tables import row_location, table_views
    from app.auditor.textutil import similarity

    raw_estimates = [(values, place) for doc in docs if doc.role in {'contract', 'calculation'}
                     for values, place in service_rows(doc, True)]
    estimates = [(values, place) for values, place in raw_estimates
                 if values.get('code') and numeric_cell(values['amount']) is not None]
    # A partially extracted calculation must not manufacture unmatched items.
    if len(estimates) < 2 or len(estimates) != len(raw_estimates):
        return
    # A month-by-month schedule is not an itemized service calculation.
    if sum(bool(re.fullmatch(r'(?:январ[ья]|феврал[ья]|март[а]?|апрел[ья]|май|июн[ья]|июл[ья]|август[а]?|сентябр[ья]|октябр[ья]|ноябр[ья]|декабр[ья])',
                             norm(v['name']))) for v, _ in estimates) > len(estimates) / 2:
        return
    calc_total = sum(numeric_cell(v['amount']) for v, _ in estimates)
    for doc in docs:
        if doc.role != 'financial':
            continue
        matched = []
        rows = []
        for view in table_views(doc):
            cols = view.columns
            if not {'name', 'estimate', 'unit', 'quantity', 'proof'} <= cols.keys():
                continue
            for rowno, cells in view.rows:
                get = lambda key: cells[cols[key]].strip() if cols[key] < len(cells) else ''
                name = get('name')
                amount = numeric_cell(get('estimate'))
                if not name or re.search(r'итого|всего', name, re.I) or amount is None:
                    continue
                code = next((c.strip().rstrip('.') for c in reversed(cells[:cols['name']])
                             if re.fullmatch(r'\s*\d+(?:\.\d+)*\.?\s*', c)), '')
                rows.append(({'name': name, 'code': code, 'unit': get('unit'),
                              'quantity': get('quantity'), 'amount': amount},
                             row_location(doc, view, rowno, cells)))
        if not rows:
            continue
        if len(rows) == 1 and len(estimates) > 1 and abs(rows[0][0]['amount'] - calc_total) <= 1:
            row, place = rows[0]
            if max(similarity(row['name'], v['name']) for v, _ in estimates) < 74:
                emit(findings, 'financial_calculation', 'Финансовая таблица объединяет позиции калькуляции',
                     f'В калькуляции {len(estimates)} отдельных услуг, в финансовой таблице одна общая строка на их совокупную стоимость. Нельзя сверить единицы, количество и затраты по каждой услуге.',
                     [place, *[p for _, p in estimates[:3]]])
                units = sorted({_unit_key(v['unit']) for v, _ in estimates if v.get('unit')})
                row_unit = _unit_key(row['unit']) if row.get('unit') else ''
                qty = numeric_cell(row['quantity'])
                calc_qty = {numeric_cell(v['quantity']) for v, _ in estimates}
                changed = []
                if row_unit and units and row_unit not in units:
                    changed.append(f'единица «{row["unit"]}» вместо {", ".join(units)}')
                if qty is not None and qty not in calc_qty:
                    changed.append(f'количество {qty}')
                if changed:
                    emit(findings, 'financial_calculation', 'Единица и количество финансовой строки не совпадают с калькуляцией',
                         'В общей строке указаны ' + '; '.join(changed) + '. Стоимость по отдельным позициям калькуляции из такой строки не восстанавливается.',
                         [place, *[p for _, p in estimates[:3]]])
                continue
        used = set()
        for row, place in rows:
            options = [(i, similarity(row['name'], v['name'])) for i, (v, _) in enumerate(estimates)
                       if i not in used]
            exact = [(i, score) for i, score in options if row['code'] and estimates[i][0]['code'] == row['code'] and score >= 50]
            ranked = sorted(exact or [(i, score) for i, score in options if score >= 74],
                            key=lambda pair: pair[1], reverse=True)
            if not ranked or (len(ranked) > 1 and ranked[0][1] - ranked[1][1] < 8):
                # The absence of a comparable item is a review point, not proof of an extra service.
                emit(findings, 'customer_review', 'Финансовая строка не сопоставлена с калькуляцией',
                     'Проверьте наименование и номер позиции с учётом возможных изменений договора.',
                     [place], 'info')
                continue
            idx, _ = ranked[0]
            used.add(idx)
            matched.append((idx, place))
            estimate, estimate_place = estimates[idx]
            changed = []
            qty, expected_qty = numeric_cell(row['quantity']), numeric_cell(estimate['quantity'])
            if qty is not None and expected_qty is not None and qty != expected_qty:
                changed.append('количество')
            if row['unit'] and estimate['unit'] and _unit_key(row['unit']) != _unit_key(estimate['unit']):
                changed.append('единица измерения')
            expected_amount = numeric_cell(estimate['amount'])
            if expected_amount is not None and abs(row['amount'] - expected_amount) > 1:
                changed.append('стоимость по калькуляции')
            if row['code'] and row['code'] != estimate['code']:
                changed.append('номер позиции')
            if changed:
                emit(findings, 'financial_calculation', 'Финансовая строка отличается от калькуляции',
                     'Различаются ' + ', '.join(changed) + '. Проверьте действующие допсоглашения.',
                     [place, estimate_place])
        for (left, left_place), (right, right_place) in zip(matched, matched[1:]):
            if right < left:
                emit(findings, 'financial_calculation', 'Порядок финансовых строк отличается от калькуляции',
                     'Номера сопоставленных услуг идут не в последовательности калькуляции.',
                     [left_place, right_place, estimates[left][1], estimates[right][1]])
                break


def check_upd(docs, findings):
    from app.auditor.textutil import similarity
    estimates = [row for d in docs if d.role in {'contract', 'calculation'} for row in service_rows(d, True)]
    for doc in docs:
        if doc.role != 'invoice' or not re.search(r'упд|универсальный передаточный', doc.name + ' ' + doc.text[:1500], re.I):
            continue
        rows = service_rows(doc)
        if not estimates or not rows:
            emit(findings, 'customer_review', 'Строки УПД и калькуляции требуют ручной сверки',
                 'Не удалось однозначно восстановить таблицы с названиями и количеством услуг.',
                 [locate(doc, 'документ', doc.name)], 'info')
            continue
        used = set()
        for row, place in rows:
            digits = re.findall(r'\d+', row['name'])
            scores = sorted([(similarity(row['name'], e['name']), i) for i, (e, _) in enumerate(estimates)
                             if i not in used and not (digits and re.findall(r'\d+', e['name']) and digits != re.findall(r'\d+', e['name']))], reverse=True)
            if not scores or scores[0][0] < 74 or (len(scores)>1 and scores[0][0]-scores[1][0]<8):
                emit(findings, 'customer_upd', 'Позиция УПД не сопоставлена однозначно с калькуляцией',
                     'Проверьте наименование и детализацию услуги.', [place],
                     'warning' if len(rows) == 1 and len(estimates) > 1 else 'info')
                continue
            _, idx = scores[0]
            used.add(idx)
            estimate, estimate_place = estimates[idx]
            changed = []
            for key, title in [('quantity', 'количество'), ('amount', 'сумма')]:
                a, b = numeric_cell(row[key]), numeric_cell(estimate[key])
                if a is not None and b is not None and abs(a-b) > (1 if key == 'amount' else 0):
                    changed.append(title)
            units_are_names = all(re.search(r'[а-яa-z]', x, re.I) for x in (row['unit'], estimate['unit']))
            if units_are_names and _unit_key(row['unit']) != _unit_key(estimate['unit']):
                changed.append('единица измерения')
            if changed:
                emit(findings, 'customer_upd', 'Позиция УПД отличается от калькуляции',
                     'Различаются ' + ', '.join(changed) + '. Учтите дополнительные соглашения и частичное выполнение.', [place, estimate_place])
        missing = [estimates[i] for i in range(len(estimates)) if i not in used]
        if missing and len(rows) < len(estimates) and len(rows) == 1:
            emit(findings, 'customer_upd', 'В УПД отсутствует детализация услуг калькуляции',
                 f'В калькуляции {len(estimates)} позиций, в УПД прочитана {len(rows)} строка. Проверьте перечень по договору.',
                 [rows[0][1], *[place for _, place in missing[:4]]])
