from pathlib import Path
from decimal import Decimal

from app.auditor.parse import RawDoc,RawPage,RawTable
from app.auditor.complex_tables import table_views,money_value
from app.auditor.finance import financial_rows,check_financial_documents,references


def finance(data, pages=(), error=None):
    grid=[['№','Услуга','','','Реквизиты первичных документов','Стоимость руб. с НДС','Стр. отчета'],
          ['','Наименование','Кол-во','Стоимость руб.','','',''],
          ['1','2','3','4','5','6','7'],*data]
    table=RawTable(None,1,1,grid[0],list(enumerate(grid[1:],2)),page=1,raw_rows=grid)
    return RawDoc(Path('financial.pdf'),'financial.pdf','.pdf',role='financial',tables=[table],
                  pages=[RawPage(1,'Финансовая таблица','text'),*[RawPage(i+2,text,'text') for i,text in enumerate(pages)]],error=error)


def run(doc):
    found=[]
    result=check_financial_documents(doc,found)
    return result,found


def test_header_levels_and_column_numbering():
    d=finance([['1','Подписка','1','250000','Счет-фактура № 7 от 30.11.2025','175000','2']])
    rows,views=financial_rows(d)
    assert len(rows)==1 and rows[0].actual==Decimal('175000')
    assert views[0].columns['estimate']==3
    assert rows[0].location['page']==1
    assert 'строка 4' in rows[0].location['label']


def test_multipage_vat_invoice_amount_is_gross_and_deduplicated():
    d=finance([['1','Подписка','1','250000','Счет-фактура № 7 от 30.11.2025, Акт № 8 от 30.11.2025','175000','2']],
              ['Счет-фактура № 7 от 30.11.2025',
               'Наименование товара\nВсего к оплате (9) 150 000,00 X 30 000,00 180 000,00',
               'Акт № 8 от 30.11.2025\nВсего к оплате: 180 000,00'])
    result,found=run(d)
    mismatches=[f for f in found if f['type']=='primary_amount']
    assert len(mismatches)==1
    assert '175000.00' in mismatches[0]['explanation'] and '180000.00' in mismatches[0]['explanation']
    assert {l['page'] for l in mismatches[0]['locations']}=={1,3,4}
    assert result['links'][0]['primary_pages']==[2,3,4]


def test_shared_certificate_compares_group_sum():
    ref='Бухгалтерская справка от 15.12.2025'
    d=finance([['1','Работа А','1','400','400','400','2'],['2','Работа Б','1','600',ref,'600','2']],
              ['Бухгалтерская справка\n15.12.2025\nИтого стоимость (с НДС) 1 000,00'])
    d.tables[0].raw_rows[3][4]=ref
    _,found=run(d)
    assert not any(f['type']=='primary_amount' for f in found)
    d.tables[0].raw_rows[4][5]='700'
    _,found=run(d)
    mismatch=next(f for f in found if f['type']=='primary_amount')
    assert '1100.00' in mismatch['explanation']


def test_reference_date_and_exact_number():
    d=finance([['1','Работа','1','100','Счет-фактура № 7 от 30.11.2025','100','2']],
              ['Счет-фактура № 70 от 30.11.2025\nВсего к оплате: 100,00'])
    _,found=run(d)
    assert any(f['type']=='primary_missing' for f in found)
    d.pages[1].text='Счет-фактура № 7 от 29.11.2025\nВсего к оплате: 100,00'
    _,found=run(d)
    assert any(f['type']=='primary_reference' for f in found)


def test_incomplete_scan_does_not_assert_missing():
    d=finance([['1','Работа','1','100','Счет-фактура № 7 от 30.11.2025','100','2']],
              ['Платежное поручение № 3 от 01.12.2025'],error='Страница не прочитана')
    _,found=run(d)
    assert not any(f['severity']=='critical' for f in found)
    assert any(f['type']=='primary_review' for f in found)


def test_merged_reference_cell_preserves_group_without_copying_amount():
    ref='Счет-фактура № 7 от 30.11.2025'
    d=finance([['1','Работа А','1','100',ref,'100','2'],['2','Работа Б','1','200','','200','']],
              [ref+'\nВсего к оплате: 300,00'])
    d.tables[0].row_spans=[(4,5,4),(4,5,6)]
    rows,_=financial_rows(d)
    assert rows[1].proof==ref and rows[1].actual==200
    _,found=run(d)
    assert not found


def test_financial_total_and_hyphen_decimal():
    d=finance([['1','Работа А','1','100','','100-00',''],['2','Работа Б','1','200','','200-00',''],['','Итого','','300','','400-00','']])
    _,found=run(d)
    assert any(f['type']=='finance_total' for f in found)
    assert money_value('123 546-00')==Decimal('123546.00')


def test_numbered_reference_list_and_wrapped_number():
    refs=references('Табель учета рабочего времени 000ЗК- 000003 от 31.03.2025. ПП № 47 от 20.03.25, 50 от 28.03.25')
    assert [(r.kind,r.number,r.date) for r in refs]==[
        ('timesheet','000ЗК-000003','2025-03-31'),('payment','47','2025-03-20'),('payment','50','2025-03-28')]


def test_actual_cost_is_after_proof_even_when_group_heading_spans_proof():
    from app.auditor.complex_tables import map_columns
    headers=['', 'Услуга Наименование','ед. измерения','кол-во','стоимость руб. с НДС',
             'Фактические затраты Реквизиты первичных документов','Стоимость руб. с НДС','Стр. отчета']
    cols=map_columns(headers)
    assert cols['proof']==5 and cols['estimate']==4 and cols['actual']==6


def test_only_heading_defines_primary_identity():
    d=finance([['1','Работа','1','100','Счет-фактура № 7 от 30.11.2025','100','2']],
              ['Платежное поручение № 1 от 01.12.2025\nОплата по счет-фактура № 7 от 30.11.2025'])
    result,found=run(d)
    assert result['primary_documents']==1
    assert any(f['type']=='primary_missing' for f in found)


def test_headerless_continuation_inherits_columns_only_when_adjacent():
    d=finance([['1','Работа А','1','100','','100','']])
    grid=[['2','Работа Б','1','200','','200','']]
    d.tables.append(RawTable(None,2,1,grid[0],[],page=2,raw_rows=grid))
    rows,_=financial_rows(d)
    assert len(rows)==2
    assert rows[1].location['page']==2
    d.tables[1].page=5
    assert len(financial_rows(d)[0])==1


def test_payment_invoice_reference_does_not_confuse_bank_account():
    refs=references('Сч.№40702810123456789012\nОплата по сч.№9999 от 31 октября 2025 г.')
    assert [(r.kind,r.number,r.date) for r in refs]==[('invoice','9999','2025-10-31')]
    d=finance([['1','Работа','1','100','ПП № 1 от 01.12.2025','100','2']],
              ['Платежное поручение № 1 от 01.12.2025\nОплата по сч.№9999 от 31 октября 2025 г.'])
    _,found=run(d)
    assert any('Платёж ссылается' in f['title'] for f in found)


def test_linked_payment_purpose_must_include_current_service_month():
    from datetime import date

    proof='Счет №11095 от 30.11.2025, ПП №2309 от 21.11.2025'
    row=['1','Ежемесячная оплата сервиса','1','180000',proof,'180000','2']
    invoice='Счет на оплату №11095 от 30.11.2025'
    old_payment=('Платежное поручение №2309 от 21.11.2025\n'
                 'Оплата по сч.№9999 от 31 октября 2025 г. за оказание услуг подписки на сервис за октябрь')
    d=finance([row],[invoice,old_payment])
    period=(date(2025,11,1),date(2025,11,30),{'document':'financial.pdf','label':'период','excerpt':'ноябрь 2025'})
    found=[]
    check_financial_documents(d,found,period)
    assert any(f['type']=='customer_payment_period' for f in found)
    d.tables[0].raw_rows[3][4]+=', ПП №2550 от 16.12.2025'
    d.pages.append(RawPage(4,'Платежное поручение №2550 от 16.12.2025\n'
                          'Оплата по сч.№11095 от 30 ноября 2025 г. за оказание услуг подписки на сервис за ноябрь','text'))
    found=[]
    check_financial_documents(d,found,period)
    assert not any(f['type']=='customer_payment_period' for f in found)


def test_certificate_application_number_is_consistent_inside_document():
    d=finance([],['Бухгалтерская справка\nпо Заявке №4 к договору\n'
                  'К зачёту по Заявке №5 принята сумма 100,00'])
    _,found=run(d)
    warning=next(f for f in found if f['type']=='customer_internal_reference')
    assert {loc['page'] for loc in warning['locations']}=={2}
    d.pages[1].text=d.pages[1].text.replace('Заявке №5','Заявке №4')
    _,found=run(d)
    assert not any(f['type']=='customer_internal_reference' for f in found)


def test_note_amount_requires_unique_service_link():
    d=finance([['1','Подписка CloudMail','1','200','Счет-фактура № 7 от 30.11.2025','200','2']],
              ['Счет-фактура № 7 от 30.11.2025\nCloudMail\nВсего к оплате: 200,00',
               'Пояснительное письмо\nCloudMail\nФактически затрачено на площадке 170,00'])
    _,found=run(d)
    assert any(f['type']=='primary_note_amount' and f['severity']=='warning' for f in found)
    d.pages.append(RawPage(4,'Счет-фактура № 8 от 30.11.2025\nCloudMail\nВсего к оплате: 210,00','text'))
    _,found=run(d)
    assert not any(f['type']=='primary_note_amount' for f in found)


def test_different_currencies_are_not_compared_as_rubles():
    d=finance([['1','Работа','1','200','Акт № 7 от 30.11.2025','200','2']],
              ['Акт № 7 от 30.11.2025\nВалюта CNY\nВсего к оплате: 100,00'])
    _,found=run(d)
    assert not any(f['type']=='primary_amount' for f in found)


def test_act_header_uses_date_from_ocr_title_line():
    d=finance([['1','Выставка','1','100','Акт выполненных работ от 20.05.2026','100','2']],
              ['5. AKT выполненных работ от 20.05.2026 к договору\nАКТ ВЫПОЛНЕННЫХ РАБОТ\nк договору от 14.04.2026'])
    _,found=run(d)
    assert not any(f['type'] in {'primary_missing','primary_review'} for f in found)


def test_page_reference_should_not_start_on_financial_table():
    d=finance([['1','Выставка','1','100','Акт № 7 от 14.04.2026','100','1-3']],
              ['Акт № 7 от 14.04.2026\nВсего к оплате: 100,00','Продолжение акта'])
    _,found=run(d)
    assert any(f['type']=='primary_pages' and 'таблиц' in f['title'] for f in found)
    d.tables[0].raw_rows[3][6]='2-3'
    d.tables[0].rows[0][1][6]='2-3'
    _,found=run(d)
    assert not any(f['type']=='primary_pages' for f in found)
