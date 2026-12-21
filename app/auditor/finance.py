"""Link financial table rows to primary documents by type, number and date."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

from app.auditor.complex_tables import compact, money_value, row_location, table_views
from app.auditor.customer import blocks, emit, month, source, written_dates

DATE = r'\d{1,2}\.\d{1,2}\.\d{2,4}'
KINDS = {
    'vat_invoice': r'сч[её]т(?:а|у|ом|е)?\s*[-–]?\s*фактур[аыеу]|с\s*[/\\]\s*ф',
    'offer': r'сч[её]т(?:а|у|ом|е)?\s*[-–]\s*оферт[аыеу]|с\s*[-–]\s*о\b',
    'payment': r'плат[её]жное\s+поручение|п\s*[/\\]\s*п|\bпп\b',
    'certificate': r'бухгалтерская\s+справка|бух\.?\s*справка',
    'timesheet': r'табель(?:\s+(?:учета|рабочего)\s+(?:рабочего\s+)?времени)?',
    'act': r'\b(?:акт|a[kк]t)(?:\s+(?:сдачи[ -]приемки|выполненных\s+работ|оказанных\s+услуг))?\b',
    'invoice': r'сч[её]т(?:а|у|ом|е)?(?:\s+на\s+оплату)?(?!\s*[-–]\s*(?:оферт|фактур))|сч\.(?=\s*№?\s*[\w/-]+\s*от)',
}
REF_PATTERN = re.compile('|'.join(f'(?P<{k}>{v})' for k,v in KINDS.items()), re.I)
LABELS = {'vat_invoice':'Счёт-фактура','offer':'Счёт-оферта','payment':'Платёжное поручение',
          'certificate':'Бухгалтерская справка','timesheet':'Табель','act':'Акт','invoice':'Счёт'}


def date_key(text):
    if not text:
        return None
    from datetime import date
    try:
        d,m,y=map(int,text.split('.'))
        if y<100:y+=2000
        return date(y,m,d).isoformat()
    except ValueError:
        return None


def number_key(text):
    return re.sub(r'[^\w/-]', '', text or '').upper().replace('Ё','Е')


def timesheet_key(text):
    # Visually identical OCR glyphs are normalized only within a time-sheet ID.
    return number_key(text).translate(str.maketrans({'З':'3','K':'К','O':'0','О':'0'}))


@dataclass(frozen=True)
class Reference:
    kind: str
    number: str | None
    date: str | None
    excerpt: str


def references(text):
    text = written_dates(text)
    text = re.sub(r'([\w])-\s+(?=[\w])', r'\1-', text)
    matches=list(REF_PATTERN.finditer(text))
    found=[]
    for i, match in enumerate(matches):
        tail=text[match.end():matches[i+1].start() if i+1<len(matches) else len(text)]
        tail=tail[:180]
        dates=list(re.finditer(DATE,tail))
        stamp=date_key(dates[0][0]) if dates else None
        prefix=tail[:dates[0].start()] if dates else tail
        # A reference number ends before «от», even when the PDF omits the space.
        prefix=re.split(r'от\s*$',prefix,flags=re.I)[0]
        nm=re.match(r'[\s,]*(?:№\s*)?([\w/-]*\d[\w/-]*)',prefix)
        number=number_key(nm[1]) if nm else None
        if match.lastgroup in {'certificate','timesheet'} and not re.search('№',prefix) and not nm:
            number=None
        excerpt=text[match.start():match.end()+min(len(tail),dates[0].end() if dates else 100)]
        found.append(Reference(match.lastgroup,number,stamp,excerpt.strip(' ,;')))
        # A list such as «п/п 349 от ..., 336 от ..., 2577 от ...» keeps its type.
        if match.lastgroup=='payment' and dates:
            remainder=tail[dates[0].end():]
            for extra in re.finditer(r'[,;]\s*(?:№\s*)?(\d+)\s*от\s*('+DATE+')',remainder,re.I):
                found.append(Reference('payment',number_key(extra[1]),date_key(extra[2]),extra[0].strip(' ,;')))
    return found


@dataclass
class FinancialRow:
    name: str
    code: str
    actual: Decimal | None
    currency: str
    proof: str
    pages: str
    location: dict
    references: list[Reference] = field(default_factory=list)


def financial_rows(doc):
    rows=[]
    views=[]
    for view in table_views(doc):
        cols=view.columns
        if not {'proof','name','actual'} <= cols.keys():
            continue
        views.append(view)
        previous=None
        for n,cells in view.rows:
            def get(k):
                col=cols.get(k)
                value=cells[col] if col is not None and col<len(cells) else ''
                if not value and k in {'proof','pages'} and col is not None:
                    for start,end,span_col in getattr(view.table,'row_spans',[]):
                        if span_col==col and start<n<=end:
                            value=view.table.raw_rows[start-1][col]
                            break
                return value
            name=get('name')
            if re.search(r'итого|всего',name+' '+get('proof'),re.I):
                previous=None
                continue
            if len(re.findall(r'[а-яa-z]',name,re.I))<3:
                continue
            amount=get('actual')
            # A section caption has no price/quantity and is not an expense.
            if not any(get(k) for k in ('actual','estimate','quantity')):
                continue
            code=next((c for c in cells[:cols['name']] if c.strip()),'')
            proof=get('proof')
            if not code and not amount and previous and not get('quantity'):
                previous.name+=' '+name
                previous.proof+=' '+proof
                previous.references=references(previous.proof)
                continue
            currency=next((c for c in ('CNY','RMB','USD','EUR') if c in amount.upper()),'RUB')
            row=FinancialRow(name,code,money_value(amount),currency,proof,get('pages'),row_location(doc,view,n,cells),references(proof))
            row.location['excerpt']=' | '.join(v for v in (name,get('estimate'),amount,proof,get('pages')) if v)[:1200]
            rows.append(row);previous=row
    return rows, views


@dataclass
class Primary:
    ref: Reference
    pages: list[int]
    text: str
    location: dict
    amount: Decimal | None = None
    amount_location: dict | None = None
    currency: str = 'RUB'


def _own_header(text):
    if len(re.findall(r'(?im)^\d+\.\s*(?:Договор|Приложение|Счет|Поручение|Акт)',text))>=3:
        return None
    for line in text.splitlines()[:24]:
        stripped=re.sub(r'^\s*(?:\d+|[Зз])[.]\s*','',line.strip())
        hit=REF_PATTERN.match(stripped)
        if not hit:
            continue
        # References in narrative sentences and contents are not document headers.
        if hit.lastgroup=='timesheet' and not re.match(r'^ТАБЕЛЬ\b',stripped,re.I) and 'учета' not in stripped.lower():
            continue
        if hit.lastgroup in {'certificate','timesheet'} and re.search(r'прилагается|представлен|прилагаем',stripped,re.I):
            continue
        ref=references(stripped)[0]
        if ref.kind=='act' and not ref.date:
            # OCR часто рвёт заголовок акта: дата стоит на соседней строке, а не в самой шапке.
            nearby=re.search(r'(?:выполненных\s+работ|оказанных\s+услуг|сдачи[ -]?приемки).{0,40}?от\s*('+DATE+')',
                             text[:500], re.I)
            if not nearby:
                nearby=re.search(r'\bот\s*('+DATE+')', text[:350], re.I)
            if nearby:
                ref=Reference(ref.kind, ref.number, date_key(nearby[1]), stripped)
        if ref.kind not in {'certificate','timesheet'} and not ref.number and not (ref.kind=='act' and ref.date):
            continue
        return ref, stripped
    return None


def _amount(primary, page_text, place):
    currencies=set(re.findall(r'\b(?:CNY|RMB|USD|EUR)\b',page_text,re.I))
    if currencies:
        primary.currency=next(iter(currencies)).upper() if len(currencies)==1 else 'UNKNOWN'
    candidates=[]
    for line in page_text.splitlines():
        normalized=compact(line)
        if 'всегокоплате' in normalized or 'итогокоплате' in normalized:
            rank=3
        elif 'итогостоимостьсндс' in normalized:
            rank=4
        elif re.match(r'^\s*итого\s*:',line,re.I):
            rank=1
        else:
            continue
        # Only monetary decimals, never invoice numbers, years or VAT percentages.
        values=re.findall(r'(?<!\d)\d[\d \xa0]*[,.]\d{2}(?!\d)',line)
        if values:
            amount=money_value(values[-1])
            if amount is not None:
                candidates.append((rank,amount,source(place,line)))
    if candidates:
        rank,amount,loc=max(candidates,key=lambda x:x[0])
        old=getattr(primary,'_amount_rank',0)
        if rank>=old:
            primary.amount,primary.amount_location=amount,loc
            primary._amount_rank=rank


def primary_documents(doc, views):
    table_pages={v.table.page for v in views}
    result=[]
    current=None
    for text,place in blocks(doc):
        page=place.get('page')
        if page in table_pages:
            current=None
            continue
        header=_own_header(text)
        if header:
            ref,heading=header
            # A contents entry has no own number or date and cannot start a primary document.
            if not ref.number and not ref.date and re.search(r'содержание|оглавление',text,re.I):
                current=None
                continue
            if ref.kind in {'certificate','timesheet'}:
                dates=re.findall(DATE,written_dates(text[:1100]))
                # Date immediately before the certificate title is often its issue date.
                if ref.kind=='certificate' and not ref.date and dates:
                    ref=Reference(ref.kind,ref.number,date_key(dates[0]),heading)
                if ref.kind=='timesheet':
                    for table in doc.tables:
                        if table.page!=page:continue
                        if any('номердокумента' in compact(h) for h in table.headers) and table.rows:
                            cells=table.rows[0][1]
                            if cells:
                                num=number_key(cells[0]) or None
                                date_=next((date_key(d) for c in cells[1:] for d in re.findall(DATE,c)),None)
                                ref=Reference(ref.kind,num,date_,heading)
                    if not ref.date:
                        # The issue date follows the document-number field in the time-sheet form.
                        section=re.search(r'номер\s+документа[\s\S]{0,180}',text,re.I)
                        if section:
                            ds=re.findall(DATE,section[0])
                            identifier=re.search(r'\b[0ОO]{2,}[З3][КK][\s-]*[0ОOЗз\d]{3,}',stripped+' '+section[0],re.I)
                            ref=Reference(ref.kind,number_key(identifier[0]) if identifier else ref.number,date_key(ds[0]) if ds else None,heading)
            if ref.kind=='payment' and not ref.date:
                stamps=re.findall(DATE,written_dates(text[:900]))
                if stamps:
                    ref=Reference(ref.kind,ref.number,date_key(stamps[0]),heading)
            evidence=[heading]
            if ref.date:
                for line in text[:1100].splitlines():
                    if any(date_key(d)==ref.date for d in re.findall(DATE,written_dates(line))):
                        if line not in evidence:evidence.append(line)
                        break
            current=Primary(ref,[page] if page else [],text,source(place,'\n'.join(evidence)))
            result.append(current)
        elif current and page and current.pages and page==current.pages[-1]+1:
            # Only known multi-page forms can extend into the next page.
            continuation=(current.ref.kind=='vat_invoice' and re.search(r'всего к оплате|код вида|наименование товара',text,re.I)) or (current.ref.kind=='certificate' and re.search(r'итого стоимость|расчет стоимости',text,re.I)) or (current.ref.kind=='timesheet' and re.search(r'табельный|дни.?\s*\(часы\)',text,re.I)) or (current.ref.kind=='invoice' and re.search(r'^\s*(?:СЧЕТ|INVOICE)\s*$',text,re.M))
            if continuation:
                current.pages.append(page);current.text+='\n'+text
            else:
                current=None
        if current:
            _amount(current,text,place)
    return result


def _match(ref, primaries):
    same=[p for p in primaries if p.ref.kind==ref.kind]
    if ref.number:
        same=[p for p in same if p.ref.number==ref.number or (ref.kind=='timesheet' and p.ref.number and timesheet_key(p.ref.number)==timesheet_key(ref.number))]
    exact=[p for p in same if not ref.date or p.ref.date==ref.date]
    if len(exact)==1:
        return exact[0],None
    if len(exact)>1:
        return None,'ambiguous'
    if len(same)==1:
        if ref.date and same[0].ref.date:
            return same[0],'date'
        return None,'incomplete'
    if ref.kind in {'timesheet','certificate'}:
        typed=[p for p in primaries if p.ref.kind==ref.kind]
        if len(typed)==1 and typed[0].ref.number and ref.number and typed[0].ref.number!=ref.number:
            return typed[0],'number'
        if len(typed)==1 and not typed[0].ref.number and ref.number:
            return None,'incomplete'
    return None,'missing'


def _add(findings,kind,title,explanation,locations,severity='warning'):
    emit(findings,kind,title,explanation,locations,severity)
    findings[-1]['type_label']={
        'primary_missing':'Подтверждающий документ', 'primary_reference':'Реквизиты подтверждения',
        'primary_amount':'Сумма по первичному документу', 'primary_pages':'Страницы подтверждений',
        'primary_review':'Связь с подтверждением', 'finance_total':'Итог финансовой таблицы',
    }.get(kind,kind)


def _payment_service_month(text, year):
    """Return the service month stated in an explicit payment purpose, if unique."""
    for line in text.splitlines():
        if not re.search(r'оплата\s+по\s+сч.*за\s+оказание\s+услуг', line, re.I):
            continue
        values = {month(f'{match[1]} {year}') for match in re.finditer(r'\bза\s+([а-яё]{3,12})\b', line, re.I)}
        values.discard(None)
        if len(values) == 1:
            return values.pop(), line
    return None


def check_financial_documents(doc,findings,period=None):
    rows,views=financial_rows(doc)
    primaries=primary_documents(doc,views)
    for primary in primaries:
        if primary.ref.kind!='certificate':
            continue
        title=re.search(r'\bпо\s+заявк[аеийу]\s*№\s*([\w/-]*\d[\w/-]*)',primary.text[:350],re.I)
        if not title:
            continue
        refs=list(re.finditer(r'\bзаявк[аеийу]\s*№\s*([\w/-]*\d[\w/-]*)',primary.text[:1500],re.I))
        conflicting=next((ref for ref in refs if number_key(ref[1])!=number_key(title[1])),None)
        if conflicting:
            lines=primary.text.splitlines()
            detail=next((line for line in lines if conflicting[0] in line),conflicting[0])
            emit(findings,'customer_internal_reference','Номера заявок внутри справки различаются',
                 f'В заголовке бухгалтерской справки указана заявка №{title[1]}, в тексте — №{conflicting[1]}. Сверьте, к какой заявке относится расчёт.',
                 [primary.location,source(primary.location,detail)],'warning')
    seen=set()
    links=[]
    by_primary={}
    for row in rows:
        matched=[]
        for ref in row.references:
            if not (ref.number or ref.date):
                continue
            primary,status=_match(ref,primaries)
            signature=(ref.kind,ref.number,ref.date,status)
            if primary:
                matched.append(primary)
                bucket=by_primary.setdefault(id(primary),(primary,[]))[1]
                if row not in bucket:bucket.append(row)
            if signature in seen:
                continue
            seen.add(signature)
            label=LABELS[ref.kind]+(' № '+ref.number if ref.number else '')
            if status in {'date','number'}:
                _add(findings,'primary_reference',label+' — реквизиты различаются',
                     f'В финансовой строке дата {ref.date or "не указана"}, номер {ref.number or "не указан"}. В приложении дата {primary.ref.date or "не прочитана"}, номер {primary.ref.number or "не прочитан"}.',
                     [row.location,primary.location])
            elif status in {'ambiguous','incomplete','missing'}:
                incomplete=bool(doc.error) or any(p.error for p in doc.pages)
                severity='critical' if status=='missing' and not incomplete and ref.number and primaries else 'info'
                _add(findings,'primary_missing' if severity=='critical' else 'primary_review',label+' не сопоставлен с приложением',
                     'Реквизиты из финансовой строки не нашли однозначного соответствия среди заголовков первичных документов. Проверьте наличие документа и качество распознавания.',
                     [row.location],severity)
        links.append({'row':row.code,'name':row.name,'location':row.location,
                      'references':len(row.references),'matched':len(matched),
                      'primary_pages':sorted({n for p in matched for n in p.pages})})
        if period and (period[0].year,period[0].month)==(period[1].year,period[1].month):
            expected=(period[1].year,period[1].month)
            current_invoice=any(p.ref.kind in {'invoice','vat_invoice'} and p.ref.date
                                and tuple(map(int,p.ref.date.split('-')[:2]))==expected for p in matched)
            payments=[p for p in matched if p.ref.kind=='payment']
            purposes=[(p,_payment_service_month(p.text,expected[0])) for p in payments]
            if current_invoice and purposes and all(purpose is not None for _,purpose in purposes):
                if all(purpose[0]!=expected for _,purpose in purposes):
                    months=', '.join(sorted({f'{purpose[0][1]:02d}.{purpose[0][0]}' for _,purpose in purposes}))
                    emit(findings,'customer_payment_period','Назначение платежа относится к другому периоду',
                         f'В строке есть счёт за отчётный месяц, но связанные платежи называют период услуги {months}. Проверьте, есть ли платёж за текущий период.',
                         [period[2],row.location,*[source(p.location,purpose[1]) for p,purpose in purposes]],'warning')
        invoices=[p for p in matched if p.ref.kind in {'invoice','vat_invoice'} and p.ref.number]
        payments=[p for p in matched if p.ref.kind=='payment']
        if invoices and payments:
            invoice_numbers={p.ref.number for p in invoices}
            linked=any(ref.kind in {'invoice','vat_invoice'} and ref.number in invoice_numbers
                       for payment in payments for ref in references(payment.text))
            if not linked:
                _add(findings,'primary_missing','Нет платёжного поручения по указанному счёту',
                     'В строке есть счёт и платёж, но ни одно связанное поручение не ссылается на этот счёт.',
                     [row.location, invoices[0].location, payments[0].location],'warning')
        indicated=re.fullmatch(r'\s*(\d+)\s*(?:[-–]\s*(\d+))?\s*',row.pages)
        if indicated and matched:
            lo=int(indicated[1]);hi=int(indicated[2] or indicated[1])
            known={n for p in matched for n in p.pages}
            if not any(lo<=n<=hi for n in known):
                _add(findings,'primary_pages','Ссылка на страницу не ведёт к сопоставленным подтверждениям',
                     f'В строке указаны страницы {row.pages}, подтверждения найдены на страницах {", ".join(map(str,sorted(known)))}.',
                     [row.location,*[p.location for p in matched[:2]]])
            else:
                table_pages={view.table.page for view in views if view.table.page}
                if lo in table_pages and known and min(known)>lo:
                    _add(findings,'primary_pages','Ссылка на страницы включает саму финансовую таблицу',
                         f'В строке указаны страницы {row.pages}, а подтверждающие документы начинаются со страницы {min(known)}.',
                         [row.location,*[p.location for p in matched[:2]]])
    # A shared certificate supports the sum of all linked rows, not each row individually.
    amount_findings={}
    for primary,related in by_primary.values():
        if primary.ref.kind not in {'vat_invoice','certificate','act'} or primary.amount is None or primary.currency!='RUB':
            continue
        if any(r.actual is None or r.currency!='RUB' for r in related):
            continue
        total=sum(r.actual for r in related)
        if abs(total-primary.amount)>1:
            key=(tuple((r.location.get('page'),r.location['label']) for r in related),total,primary.amount)
            if key in amount_findings:
                amount_findings[key]['locations'].append(primary.amount_location or primary.location)
                continue
            _add(findings,'primary_amount','Финансовые строки расходятся с первичным документом',
                 f'Сумма связанных строк {total:.2f} руб., в документе {primary.amount:.2f} руб. Разница {abs(total-primary.amount):.2f} руб.',
                 [*[r.location for r in related],primary.amount_location or primary.location],'critical')
            amount_findings[key]=findings[-1]
            findings[-1]['amount_gap']=float(abs(total-primary.amount))
    # References inside a payment are supporting links, never its own identity.
    for payment in primaries:
        if payment.ref.kind!='payment':continue
        for ref in references(payment.text):
            if ref.kind not in {'invoice','offer','vat_invoice'} or not ref.number:continue
            primary,status=_match(ref,primaries)
            key=(ref.kind,ref.number,ref.date,status)
            if key in seen or primary or status!='missing':continue
            seen.add(key)
            _add(findings,'primary_missing','Платёж ссылается на отсутствующее подтверждение',
                 f'{LABELS[ref.kind]} № {ref.number} не найден среди распознанных заголовков приложений.',
                 [source(payment.location,ref.excerpt)],'info' if doc.error else 'critical')
    check_financial_totals(doc,views,findings)
    check_explanatory_amounts(doc,primaries,findings)
    return {'document':doc.name,'rows':len(rows),'primary_documents':len(primaries),'links':links}


def check_explanatory_amounts(doc,primaries,findings):
    """A service name supports a review suggestion, not an asserted accounting identity."""
    for text,place in blocks(doc):
        if not re.search(r'пояснительн\w*\s+(?:письмо|записка)',text,re.I):continue
        tokens={t.lower() for t in re.findall(r'\b[A-Za-z][A-Za-z0-9]{3,}\b',text)}-{'http','https','www','invoice','total'}
        if not tokens:continue
        candidates=[p for p in primaries if p.ref.kind=='vat_invoice' and p.amount is not None and p.currency=='RUB' and tokens & {t.lower() for t in re.findall(r'\b[A-Za-z][A-Za-z0-9]{3,}\b',p.text)}]
        if len(candidates)!=1:continue
        primary=candidates[0]
        for line in text.splitlines():
            match=re.search(r'фактически\s+(?:затрачено|оплачено)[^\d]{0,80}(\d[\d \xa0]*[,.]\d{2})',line,re.I)
            if not match:continue
            amount=money_value(match[1])
            if amount is not None and abs(amount-primary.amount)>1:
                _add(findings,'primary_note_amount','Сумма в пояснении требует сверки с подтверждением',
                     f'По общему названию сервиса найден счёт-фактура на {primary.amount:.2f} руб. В пояснении указано {amount:.2f} руб. Проверьте, относятся ли суммы к одному периоду и объёму услуг.',
                     [source(place,line),primary.amount_location or primary.location])
                findings[-1]['type_label']='Пояснение к расходам'


def check_financial_totals(doc,views,findings):
    running={}
    for view in views:
        if not view.continuation:running={}
        cols=view.columns
        for n,cells in view.rows:
            get=lambda k:cells[cols[k]] if k in cols and cols[k]<len(cells) else ''
            name=get('name')
            total=bool(re.search(r'итого|всего',name+' '+get('proof'),re.I))
            # Some financial forms leave the total label blank.
            total=total or (not name.strip() and not get('proof').strip() and all(money_value(get(k)) is not None for k in ('estimate','actual')))
            place=row_location(doc,view,n,cells)
            for key in ('estimate','actual'):
                if key not in cols:continue
                value=money_value(get(key))
                if total:
                    entries=running.get(key,[])
                    if entries and value is not None and all(v is not None for v,_ in entries):
                        expected=sum(v for v,_ in entries)
                        if abs(expected-value)>1:
                            _add(findings,'finance_total','Итог финансовой таблицы отличается от суммы строк',
                                 f'По прочитанным строкам {expected:.2f} руб., в итоговой строке {value:.2f} руб.',
                                 [*[p for _,p in entries],place],'critical')
                            findings[-1]['amount_gap']=float(abs(expected-value))
                    running[key]=[]
                elif name.strip() and any(get(k) for k in ('estimate','actual','quantity')):
                    running.setdefault(key,[]).append((value,place))
