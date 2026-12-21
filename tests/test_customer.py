from pathlib import Path
from app.auditor.parse import RawDoc, RawTable
from app.auditor.extract import DocFacts
from app.auditor.customer import check_customer


def doc(role, *lines, tables=None):
    return DocFacts(RawDoc(Path(role+'.txt'), role+'.txt', '.txt', paragraphs=list(lines), role=role, tables=tables or []))


def findings(*docs):
    output=[]
    check_customer(docs, output)
    return {f['type'] for f in output}


def test_early_and_late_invoice():
    report=doc('financial','Период 01.11.2025 - 30.11.2025')
    assert 'customer_invoice_date' in findings(report, doc('invoice','Счет на оплату № 5 от 10.11.2025'))
    assert 'customer_invoice_date' not in findings(report, doc('invoice','Счет на оплату № 5 от 10.05.2026','Услуги за ноябрь 2025'))


def test_invoice_service_month_matches_report_not_invoice_or_contract_date():
    report=doc('financial','Период 01.11.2025 - 30.11.2025')
    wrong=doc('invoice','Счет на оплату № 5 от 10.11.2025\n'
                        'Оказание услуг по Договору от 11.07.2025 на 1 - 612 816,94\n'
                        'оказание услуг по CRM – маркетингу (за октябрь)')
    correct=doc('invoice','Счет на оплату № 6 от 29.05.2026\n'
                          'Оказание услуг по Договору от 11.07.2025\n'
                          'оказание услуг по CRM – маркетингу (за ноябрь)')
    unlabeled=doc('invoice','Счет на оплату № 7 от 29.05.2026\n'
                            'Услуги по Договору от 11.07.2025; согласование в октябре')
    row=doc('invoice','Сервисные услуги за октябрь 2025 1 шт 100 000,00')
    assert 'customer_invoice_period' in findings(report,wrong)
    assert 'customer_invoice_period' in findings(report,row)
    assert 'customer_invoice_period' not in findings(report,correct)
    assert 'customer_invoice_period' not in findings(report,unlabeled)


def test_act_actual_period_compares_with_package_period():
    from app.auditor.parse import RawPage
    report=doc('financial','Период 01.11.2025 - 30.11.2025')
    wrong=doc('act')
    wrong.raw.pages=[RawPage(2,'Фактический срок оказания услуг с «01» декабря 2025г. по «31» декабря 2025г.','text')]
    correct=doc('act')
    correct.raw.pages=[RawPage(2,'Фактический срок оказания услуг с «01» ноября 2025г. по «30» ноября 2025г.','text')]
    assert 'customer_act_period' in findings(report,wrong)
    assert 'customer_act_period' not in findings(report,correct)
    assert 'customer_act_period' not in findings(wrong)


def test_completed_work_month_differs_from_report_period():
    period=doc('financial','Период 01.11.2025 - 30.11.2025')
    assert 'customer_report_month' in findings(period,doc('report','В окябре осуществлено 11 рассылок'))
    assert 'customer_report_month' not in findings(period,doc('report','В ноябре осуществлено 6 рассылок'))
    assert 'customer_report_month' not in findings(period,doc('report','В октябре был согласован план работ'))


def test_typed_totals_ignore_costs_and_tax():
    act=doc('act','Стоимость оказанных услуг: 100 000,00')
    assert 'customer_total' in findings(act,doc('invoice','Итого к оплате: 90 000,00'))
    assert 'customer_total' not in findings(act,doc('financial','Фактические затраты 120 000,00','НДС 20 000,00'))


def test_act_payable_is_not_contract_price_or_confirmed_expenses():
    act=doc('act','Договором предусмотрена оплата 8 076 500,00. Подтверждены расходы 600 000,00.\n'
                  'Сумма, подлежащая уплате Исполнителю: 567 000 рублей 00 копеек.')
    assert 'customer_total' not in findings(act,doc('invoice','Всего к оплате: 567 000,00'))
    assert 'customer_total' in findings(act,doc('invoice','Всего к оплате: 612 816,94'))


def test_act_kopeks_with_hyphen_match_invoice_decimal():
    act=doc('act','Сумма, подлежащая уплате Исполнителю: 123 428-57 рублей 57 копеек')
    assert 'customer_total' not in findings(act,doc('invoice','Всего к оплате: 123 428,57'))
    assert 'customer_total' in findings(act,doc('invoice','Всего к оплате: 123 000,00'))


def test_minimum_payment_and_table_sum():
    t=RawTable(None,1,1,['Наименование','Фактические затраты','Стоимость по калькуляции','К оплате'],[(2,['Услуга','120000','100000','100000'])])
    assert 'customer_payable' not in findings(doc('financial',tables=[t]))
    t.rows[0][1][3]='120000'
    assert 'customer_payable' in findings(doc('financial',tables=[t]))


def test_invalid_time_and_reference_mismatch():
    assert 'customer_time' in findings(doc('report','Время 12:200'),doc('contract','Договор № 11 от 18.03.2026'))
    assert 'customer_reference' in findings(doc('contract','Договор № 11 от 18.03.2026'),doc('act','Договор № 11 от 24.03.2026'))


def test_executed_act_does_not_keep_contract_template_header():
    contract=doc('contract','Приложение № 4\nк Договору\nФорма\nАКТ сдачи-приемки оказанных услуг')
    bad=doc('act','Приложение № 4\nк Договору\nАКТ сдачи-приемки оказанных услуг\n'
                  'Стороны составили настоящий Акт о нижеследующем')
    good=doc('act','АКТ сдачи-приемки оказанных услуг\nСтороны составили настоящий Акт')
    assert 'customer_form' in findings(contract,bad)
    assert 'customer_form' not in findings(contract,good)


def test_undated_addendum_is_review_not_contract_violation():
    from app.auditor.parse import classify
    raw=RawDoc(Path('Dopolnitelnoe_soglashenie__1.pdf'),
               'Dopolnitelnoe_soglashenie__1.pdf','.pdf',
               paragraphs=['Дополнительное соглашение № 1',
                           'Цена Договора составляет 8 076 500 рублей',
                           'Настоящее Соглашение вступает в силу со дня его подписания'])
    raw.role=classify(raw)
    assert raw.role=='addendum'
    output=[]
    check_customer([doc('contract','Договор № 5'),DocFacts(raw)],output)
    review=[f for f in output if f['type']=='customer_addendum']
    assert len(review)==1 and review[0]['severity']=='info'
    assert 'не применяются автоматически' in review[0]['explanation']


def test_contract_regulation_title_blocks_without_separate_guidance():
    from app.auditor.parse import RawPage
    contract=doc('contract','4.2. Образец титульного листа Содержательного отчета\n'
                            '5.2. Образец титульного листа Финансового отчета')
    bad=doc('report')
    bad.raw.pages=[RawPage(1,'СОДЕРЖАТЕЛЬНЫЙ ОТЧЕТ\nПериод март 2025','text')]
    good=doc('report')
    good.raw.pages=[RawPage(1,'СОГЛАСОВАНО УТВЕРЖДАЮ\nСОДЕРЖАТЕЛЬНЫЙ ОТЧЕТ','text')]
    fin_bad=doc('financial')
    fin_bad.raw.pages=[RawPage(1,'ФИНАНСОВЫЙ ОТЧЕТ\nПериод март 2025','text')]
    fin_good=doc('financial')
    fin_good.raw.pages=[RawPage(1,'УТВЕРЖДАЮ\nФИНАНСОВЫЙ ОТЧЕТ','text')]
    assert 'customer_form' in findings(contract, bad)
    assert 'customer_form' not in findings(contract, good)
    assert 'customer_form' in findings(contract, fin_bad)
    assert 'customer_form' not in findings(contract, fin_good)


def test_title_template_check_requires_uploaded_guidance():
    from app.auditor.parse import classify
    guidance=doc('guidance','Титульный лист к Содержательному отчету\nСОГЛАСОВАНО УТВЕРЖДЕНО\n'
                            'Титульный лист к Финансовому отчету\nУТВЕРЖДЕНО')
    bad_report=doc('report','СОДЕРЖАТЕЛЬНЫЙ ОТЧЕТ\nПериод март 2025')
    good_report=doc('report','СОГЛАСОВАНО УТВЕРЖДАЮ\nСОДЕРЖАТЕЛЬНЫЙ ОТЧЕТ')
    assert 'customer_form' not in findings(doc('contract','Договор'),bad_report)
    assert 'customer_form' in findings(doc('contract','Договор'),guidance,bad_report)
    assert 'customer_form' not in findings(doc('contract','Договор'),guidance,good_report)
    raw=RawDoc(Path('Методические рекомендации.pdf'),'Методические рекомендации.pdf','.pdf')
    assert classify(raw)=='guidance'


def test_act_service_singular_differs_from_signed_plural_subject():
    from app.auditor.parse import RawPage
    contract=doc('contract')
    contract.raw.pages=[RawPage(1,'Договор\nна оказание услуг по сервисному обслуживанию\n'
                                    'Личного кабинета и мобильного приложения','text')]
    wrong=doc('act')
    wrong.raw.pages=[RawPage(1,'Акт\nНаименование услуги\n'
                                  'Оказание услуги по сервисному обслуживанию\n'
                                  'Личного кабинета и мобильного приложения','text')]
    correct=doc('act')
    correct.raw.pages=[RawPage(1,'Акт\nНаименование услуги\n'
                                      'Оказание услуг по сервисному обслуживанию','text')]
    assert 'customer_act_subject' in findings(contract,wrong)
    assert 'customer_act_subject' not in findings(contract,correct)
    assert 'customer_act_subject' not in findings(wrong)


def test_report_outline_uses_technical_assignment_numbers():
    from app.auditor.parse import RawPage
    contract=doc('contract')
    contract.raw.pages=[RawPage(10,'Приложение № 1\nк Договору\nТЕХНИЧЕСКОЕ ЗАДАНИЕ\n'
                                    '4. Состав услуг\n'
                                    '4.1. Подготовка к обслуживанию\n4.2. Установка обновлений\n'
                                    '4.3. Обеспечение работоспособности\n4.4. Проверка производительности','text')]
    bad=doc('report')
    bad.raw.pages=[RawPage(2,'Содержание\n1. Аудит контура 3\n2. Аудит базы 4\n3. Проверка сервера 5','text')]
    good=doc('report')
    good.raw.pages=[RawPage(2,'Содержание\n4.1. Подготовка 3\n4.2. Установка 4\n4.3. Работа 5','text')]
    assert 'customer_outline' in findings(contract,bad)
    assert 'customer_outline' not in findings(contract,good)


def test_report_outline_flags_reversed_service_sections():
    from app.auditor.parse import RawPage
    contract=doc('contract')
    contract.raw.pages=[RawPage(10,'Приложение № 1\nк Договору\nТЕХНИЧЕСКОЕ ЗАДАНИЕ\n'
                                    '4. Состав услуг\n4.1. Подготовка к обслуживанию\n'
                                    '4.2. Установка обновлений\n4.3. Проверка работоспособности','text')]
    report=doc('report')
    report.raw.pages=[RawPage(2,'Содержание\n4.2. Установка 3\n4.1. Подготовка 4\n4.3. Проверка 5','text')]
    output=[]
    check_customer([contract,report],output)
    assert any(f['title']=='Разделы отчёта идут не в порядке ТЗ' for f in output)


def test_event_photo_date_uses_signed_schedule_and_skips_screenshots():
    from app.auditor.parse import RawPage
    contract=doc('contract')
    contract.raw.pages=[RawPage(17,'Выставка: 18 – 19 мая 2026 г., 20 мая 2026 г.','text')]
    bad=doc('report')
    bad.raw.pages=[RawPage(16,'19.05.2026 09.05.2026 18.05.2026\n09.14 09.15 10.38\n'
                                   'Рисунок 29. Стенд во время работы Выставки.','text')]
    good=doc('report')
    good.raw.pages=[RawPage(16,'19.05.2026 19.05.2026 18.05.2026\n09.14 09.15 10.38\n'
                                    'Рисунок 29. Стенд во время работы Выставки.','text')]
    screenshot=doc('report')
    screenshot.raw.pages=[RawPage(16,'09.05.2026\nСкриншот личного кабинета','text')]
    assert 'customer_photo_date' in findings(contract,bad)
    assert 'customer_photo_date' not in findings(contract,good)
    assert 'customer_photo_date' not in findings(contract,screenshot)


def test_profit_and_currency_require_sources():
    assert 'customer_profit' in findings(doc('contract','Цена услуг'),doc('financial','Прибыль 5000'))
    assert 'customer_profit' not in findings(doc('contract','Цена включает прибыль'),doc('financial','Прибыль 5000'))
    assert 'customer_currency' in findings(doc('financial','Оплачено 100 CNY'))


def test_upd_quantity_difference():
    headers=['Наименование услуги','Количество','Единица измерения','Стоимость услуг']
    t=RawTable(None,1,1,headers,[(2,['Монтаж оборудования','2','шт','100000'])])
    u=RawTable(None,1,1,headers,[(2,['Монтаж оборудования','3','шт','100000'])])
    assert 'customer_upd' in findings(doc('contract',tables=[t]),doc('invoice','Универсальный передаточный документ',tables=[u]))


def test_form_approval_date_does_not_change_timesheet_period():
    report=doc('financial','Период 01.11.2025 - 30.11.2025\nТабель\nУтвержден 5 января 2004\n01.11.2025 30.11.2025')
    assert 'customer_payment_period' not in findings(report)
    assert 'customer_invoice_date' in findings(report,doc('invoice','Счет на оплату № 5 от 10 ноября 2025 г.'))


def test_salary_payment_date_above_title_is_checked_but_advance_is_allowed():
    from app.auditor.parse import RawPage

    report=doc('financial')
    period=RawPage(1,'Период 01.11.2025 - 30.11.2025','text')
    payment='10.11.2025 10.11.2025 0401060\nПоступ. в банк плат.\nПЛАТЕЖНОЕ ПОРУЧЕНИЕ №314\nЗаработная плата согласно реестру'
    report.raw.pages=[period,RawPage(7,payment,'text')]
    assert 'customer_payment_period' in findings(report)
    report.raw.pages[1].text=payment.replace('Заработная плата','Аванс')
    assert 'customer_payment_period' not in findings(report)
    report.raw.pages[1].text=payment.replace('10.11.2025 10.11.2025','10.11.2025 11.11.2025')
    assert 'customer_payment_period' not in findings(report)


def test_upd_column_numbers_and_unit_codes_are_not_name_conflicts():
    headers=['Наименование услуги','Количество','Единица измерения','Стоимость услуг']
    t=RawTable(None,1,1,headers,[(2,['Аренда помещения','126','кв.м.','100000'])])
    u=RawTable(None,1,1,headers,[(2,['1а','3','2','6']),(3,['Аренда помещения','126','055','100000'])])
    assert 'customer_upd' not in findings(doc('contract',tables=[t]),doc('invoice','Универсальный передаточный документ',tables=[u]))


def test_split_upd_grid_reveals_undetailed_service():
    headers=['№','Наименование','Кол-во','Стоимость']
    calc=RawTable(None,1,1,headers,[],raw_rows=[headers,['1','Аренда площадки','2','100'],['2','Монтаж стенда','1','200']])
    numbered=['','1','1а','1б','2','2а','3','4','5','6','7','8','9']
    row=['','1','Комплекс услуг по организации участия','','','усл. ед','1','','','','','','300']
    upd=RawTable(None,2,1,numbered,[],raw_rows=[numbered,row])
    fs=doc('financial','Период 01.11.2025 - 30.11.2025')
    actual=findings(doc('contract',tables=[calc]),doc('invoice','УПД',tables=[upd]),fs)
    assert 'customer_upd' in actual


def test_course_evidence_requires_invoice_date_and_currency():
    from app.auditor.parse import RawPage
    from app.auditor.customer import check_currency_evidence
    from app.auditor.parse import RawDoc
    from pathlib import Path
    headers=['Наименование услуги','Кол-во','Стоимость','Реквизиты первичных документов','Фактические затраты']
    line=['Участие в выставке','1','10000','Счет № 123 от 16.04.2026','500 CNY']
    table=RawTable(None,1,1,headers,[(2,line)],page=1,raw_rows=[headers,line])
    pages=[RawPage(1,'Финансовая таблица','text'),
           RawPage(2,'Официальные курсы валют. Банк России 16.04.2026','ocr'),
           RawPage(3,'Китайский юань','ocr')]
    raw=RawDoc(Path('financial.pdf'),'financial.pdf','.pdf',tables=[table],pages=pages,role='financial')
    found=[];check_currency_evidence(raw,found)
    assert not found
    raw.pages=raw.pages[:1]
    check_currency_evidence(raw,found)
    assert found[0]['type']=='customer_currency'


def test_financial_items_follow_calculation_without_requiring_all_items():
    from app.auditor.customer import check_financial_calculation

    ch=['№','Наименование услуги','Ед. изм.','Кол-во','Стоимость услуг']
    calc_rows=[['1','Аренда площадки','кв.м.','126','7895664'],
               ['2','Монтаж стенда','услуга','1','393330']]
    calc=RawTable(None,1,1,ch,[],raw_rows=[ch,*calc_rows],page=2)
    fh=['№','Номер пункта','Услуга Наименование','Ед. измерения','Кол-во',
        'Калькуляция стоимость','Реквизиты первичных документов','Фактические затраты']
    good=['1','1','Аренда выставочной площадки','кв.м.','126','7895664','Счет № 3','9000000']
    fin=RawTable(None,1,1,fh,[],raw_rows=[fh,good],page=3)
    found=[]
    check_financial_calculation([doc('contract',tables=[calc]).raw,doc('financial',tables=[fin]).raw],found)
    assert not found

    fin.raw_rows=[fh,['1','1-2','Организация выставки','мероприятие','1','8288994','Счет № 3','9000000']]
    found=[]
    check_financial_calculation([doc('contract',tables=[calc]).raw,doc('financial',tables=[fin]).raw],found)
    assert any(f['type']=='financial_calculation' and 'объединяет' in f['title'] for f in found)
    assert any(f['type']=='financial_calculation' and 'Единица и количество' in f['title'] for f in found)


def test_financial_item_fields_and_order_against_calculation():
    from app.auditor.customer import check_financial_calculation

    ch=['№','Наименование услуги','Ед. изм.','Кол-во','Стоимость услуг']
    calc=RawTable(None,1,1,ch,[],raw_rows=[ch,['1','Аренда площадки','кв.м.','126','100'],
                                              ['2','Монтаж стенда','услуга','1','200']],page=2)
    fh=['№','Номер пункта','Услуга Наименование','Ед. измерения','Кол-во',
        'Калькуляция стоимость','Реквизиты первичных документов','Фактические затраты']
    fin=RawTable(None,1,1,fh,[],raw_rows=[fh,['1','2','Монтаж стенда','услуга','1','200','Счет № 3','200'],
                                            ['2','1','Аренда площадки','шт','125','110','Счет № 4','110']],page=3)
    found=[]
    check_financial_calculation([doc('contract',tables=[calc]).raw,doc('financial',tables=[fin]).raw],found)
    assert any('Порядок' in f['title'] for f in found)
    assert any('Финансовая строка отличается' in f['title'] and 'единица измерения' in f['explanation'] for f in found)


def test_enp_in_the_middle_of_report_month_is_not_treated_as_current_tax():
    from app.auditor.parse import RawPage
    report=doc('financial')
    period=RawPage(1,'Период 01.11.2025 - 30.11.2025','text')
    report.raw.pages=[period, RawPage(8,'21.11.2025 21.11.2025\nПЛАТЁЖНОЕ ПОРУЧЕНИЕ 2311\nЕдиный налоговый платеж','text')]
    assert 'customer_payment_period' in findings(report)
    report.raw.pages[1].text='23.12.2025 23.12.2025\nПЛАТЁЖНОЕ ПОРУЧЕНИЕ 2577\nЕдиный налоговый платеж'
    assert 'customer_payment_period' not in findings(report)
    report.raw.pages[1].text='25.11.2025 25.11.2025\nПЛАТЁЖНОЕ ПОРУЧЕНИЕ 2500\nЕдиный налоговый платеж'
    assert 'customer_payment_period' not in findings(report)


def test_screenshot_mailing_ids_outside_report_month():
    period=doc('financial','Период 01.11.2025 - 30.11.2025')
    bad=doc('report','Отчеты по рассылкам\n20251022_Опрос\n20251014_Сделано в Москве')
    good=doc('report','Отчеты по рассылкам\n20251112_Диагностика\n20251118_Масштабирование')
    assert 'customer_report_evidence' in findings(period, bad)
    assert 'customer_report_evidence' not in findings(period, good)


def test_mailing_claim_and_act_quantity_against_listed_confirmations():
    report=doc('report',
               'В октябре осуществлено 11 рассылок',
               '1. Первая\n2. Вторая\n3. Третья\n4. Четвертая\n5. Пятая\n6. Шестая')
    act=doc('act','Акт')
    act.raw.paragraphs=['7.1.3 шт 70 27 500,00 1 925 000,00 11 27 500,00 302 500,00']
    found=findings(report, act)
    assert 'customer_report_evidence' in found


def test_one_time_analysis_outside_contract_window():
    from app.auditor.parse import RawPage
    contract=doc('contract','Договор от 11 июля 2025\n3.1. Анализ продуктов Заказчика\n'
                            '3.1.1. Исполнитель в течение 10 дней с даты заключения договора и через 6 месяцев повторно проводит анализ\n'
                            '3.2. Разработка карт коммуникаций\n3.2.1. Карты разрабатываются после анализа')
    financial=doc('financial','Период 01.11.2025 - 30.11.2025')
    financial.raw.pages=[RawPage(1,'Период 01.11.2025 - 30.11.2025','text')]
    financial.raw.tables=[RawTable(None,1,1,
        ['Наименование','Фактические затраты','Реквизиты первичных документов','Стр. отчета'],
        [(2,['Анализ продуктов Заказчика','210000','Бух. справка','5'])],
        page=1,
        raw_rows=[['Наименование','Фактические затраты','Реквизиты первичных документов','Стр. отчета'],
                  ['Анализ продуктов Заказчика','210000','Бух. справка','5']])]
    assert 'customer_service_period' in findings(contract, financial)


def test_report_without_photos_when_regulation_requires_them():
    from app.auditor.parse import RawPage
    contract=doc('contract','Содержательный отчет сопровождается фотоматериалами')
    report=doc('report','Содержательный отчет')
    report.raw.pages=[RawPage(1,'Содержательный отчет','text')]
    report.raw.image_count=0
    assert 'customer_photos' in findings(contract, report)
    report.raw.image_count=3
    assert 'customer_photos' not in findings(contract, report)
