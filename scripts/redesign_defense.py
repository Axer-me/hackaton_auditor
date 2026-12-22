"""Rebuild the defense deck with varied, editable PowerPoint layouts."""

from pathlib import Path
from html import escape
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.util import Inches, Pt
from reportlab.pdfgen import canvas
from reportlab.lib.colors import HexColor
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

OUT = Path(__file__).resolve().parents[1] / 'delivery' / 'Защита.pptx'
PDF = OUT.with_suffix('.pdf')
prs = Presentation()
prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
W,H=13.333*72,7.5*72
pdfc=canvas.Canvas(str(PDF), pagesize=(W,H))
pdfmetrics.registerFont(TTFont('Segoe',r'C:\Windows\Fonts\segoeui.ttf'))
pdfmetrics.registerFont(TTFont('SegoeBold',r'C:\Windows\Fonts\segoeuib.ttf'))
pdfmetrics.registerFontFamily('Segoe',normal='Segoe',bold='SegoeBold')

BG = '0B1426'; PANEL = '14223A'; PANEL2 = '192A45'; WHITE = 'F4F7FC'
MUTED = 'A9BAD3'; TEAL = '54E0CD'; BLUE = '7DA8FF'; GOLD = 'FFC56F'
RED = 'FF8794'; EDGE = '2A3D5C'

def rgb(h): return RGBColor.from_string(h)

def pdf_background():
    pdfc.setFillColor(HexColor('#'+BG))
    pdfc.rect(0,0,W,H,stroke=0,fill=1)

def rect(sl, x,y,w,h, fill=PANEL, line=None, radius=False):
    sh=sl.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE,
                           Inches(x), Inches(y), Inches(w), Inches(h))
    sh.fill.solid(); sh.fill.fore_color.rgb=rgb(fill)
    sh.line.fill.background() if line is None else None
    if line: sh.line.color.rgb=rgb(line)
    if radius:
        try: sh.adjustments[0]=0.14
        except Exception: pass
    pdfc.setFillColor(HexColor('#'+fill))
    pdfc.setStrokeColor(HexColor('#'+(line or fill)))
    pdfc.setLineWidth(.7 if line else 0)
    if radius: pdfc.roundRect(x*72,H-(y+h)*72,w*72,h*72,9,stroke=bool(line),fill=1)
    else: pdfc.rect(x*72,H-(y+h)*72,w*72,h*72,stroke=bool(line),fill=1)
    return sh

def txt(sl, value, x,y,w,h, size=20, color=WHITE, bold=False, align=None):
    box=sl.shapes.add_textbox(Inches(x),Inches(y),Inches(w),Inches(h))
    tf=box.text_frame; tf.clear(); tf.word_wrap=True
    tf.margin_left=tf.margin_right=Inches(.01); tf.margin_top=tf.margin_bottom=0
    for i,line in enumerate(value.split('\n')):
        p=tf.paragraphs[0] if i==0 else tf.add_paragraph()
        p.text=line; p.font.name='Aptos'; p.font.size=Pt(size); p.font.bold=bold; p.font.color.rgb=rgb(color)
        p.space_after=Pt(5)
        if align is not None:p.alignment=align
    style=ParagraphStyle('text',fontName='SegoeBold' if bold else 'Segoe',fontSize=size,
                         leading=size*1.14,textColor=HexColor('#'+color),
                         alignment={PP_ALIGN.CENTER:1,PP_ALIGN.RIGHT:2}.get(align,0),
                         spaceBefore=0,spaceAfter=0)
    para=Paragraph(escape(value).replace('\n','<br/>'),style)
    _,ph=para.wrap(w*72,h*72)
    para.drawOn(pdfc,x*72,H-y*72-ph)
    return box

def link(sl,label,url,x,y,w):
    sh=txt(sl,label,x,y,w,.4,14,TEAL,True)
    sh.click_action.hyperlink.address=url
    pdfc.linkURL(url,(x*72,H-(y+.4)*72,(x+w)*72,H-y*72),relative=0)

def base(title, n, kicker=None):
    pdfc.showPage()
    pdf_background()
    sl=prs.slides.add_slide(prs.slide_layouts[6]); sl.background.fill.solid(); sl.background.fill.fore_color.rgb=rgb(BG)
    rect(sl,.52,.56,.11,.44,TEAL)
    txt(sl,kicker or 'АУДИТОР ОТЧЁТНОСТИ',.83,.56,6,.25,10,TEAL,True)
    txt(sl,title,.82,.99,11.8,.72,30,WHITE,True)
    rect(sl,.82,7.08,11.68,.012,EDGE)
    txt(sl,'МЭЦ  /  MIFIML-2',.83,7.14,4,.18,9,MUTED)
    txt(sl,f'{n:02d} / 12',11.9,7.14,.6,.18,9,MUTED,align=PP_ALIGN.RIGHT)
    return sl

def card(sl,x,y,w,h,title,body,accent=TEAL,num=None):
    rect(sl,x,y,w,h,PANEL,EDGE,True); rect(sl,x+.22,y+.23,.07,.45,accent)
    if num: txt(sl,num,x+w-.62,y+.2,.37,.36,13,accent,True,PP_ALIGN.RIGHT)
    txt(sl,title,x+.45,y+.23,w-.75,.45,17,WHITE,True)
    txt(sl,body,x+.27,y+.92,w-.54,h-1.08,14,MUTED)

# 1: cover
s=prs.slides.add_slide(prs.slide_layouts[6]); s.background.fill.solid(); s.background.fill.fore_color.rgb=rgb(BG)
pdf_background()
rect(s,8.35,0,4.98,7.5,PANEL)
for i,(c,t) in enumerate([(TEAL,'ДОКУМЕНТЫ'),(BLUE,'ПРОВЕРКИ'),(GOLD,'ОБЪЯСНЕНИЯ')]):
    rect(s,9.0,1.58+i*1.45,3.55,.9,PANEL2,EDGE,True)
    rect(s,9.28,1.84+i*1.45,.12,.34,c)
    txt(s,t,9.62,1.85+i*1.45,2.4,.28,13,WHITE,True)
txt(s,'ХАКАТОН МЭЦ / MIFIML-2',.9,1.13,6,.32,13,TEAL,True)
txt(s,'Аудитор\nотчётности',.86,2.0,7.25,2.0,47,WHITE,True)
txt(s,'Проверка комплекта подрядчика\nс объяснимыми замечаниями',.91,4.55,6.8,1.0,22,MUTED)
rect(s,.9,6.38,6.8,.02,EDGE)
txt(s,'Тимлид: Константин Гашев',.91,6.57,6.4,.35,13,WHITE)

# 2: problem
s=base('Почему проверка комплекта сложна',2,'ПРОБЛЕМА')
card(s,.85,2.0,3.7,3.65,'Много источников','Договор, акт, счёт, отчёт и подтверждения приходится читать вместе.',TEAL,'01')
card(s,4.82,2.0,3.7,3.65,'Повторяющиеся данные','Сумма, период и название работы встречаются в разных формулировках.',BLUE,'02')
card(s,8.79,2.0,3.7,3.65,'Ошибка теряется','Несоответствие в одной строке легко пропустить при ручной сверке.',GOLD,'03')
rect(s,.85,6.0,11.64,.58,PANEL2,None,True)
txt(s,'Задача: быстро показать специалисту подозрительные места и их источники.',1.08,6.13,11.2,.3,16,WHITE,True)

# 3: flow
s=base('Путь документа в сервисе',3,'ПРОЦЕСС')
steps=[('01','Загрузка','Комплект файлов'),('02','Чтение','Текст, таблицы, OCR'),('03','Извлечение','Факты и реквизиты'),('04','Сверка','Правила и связи'),('05','Результат','Карточки замечаний')]
for i,(n,title,sub) in enumerate(steps):
    x=.87+i*2.47
    rect(s,x,2.22,2.17,2.43,PANEL,EDGE,True)
    txt(s,n,x+.2,2.52,.6,.35,18,TEAL,True)
    txt(s,title,x+.2,3.15,1.78,.42,19,WHITE,True)
    txt(s,sub,x+.2,3.76,1.78,.56,13,MUTED)
    if i<4:txt(s,'→',x+2.2,3.17,.25,.35,18,TEAL,True)
rect(s,1.52,5.25,10.3,1.0,PANEL2,None,True)
txt(s,'Каждая находка содержит причину, критичность, рекомендацию и ссылку на исходный фрагмент.',1.86,5.48,9.7,.56,17,WHITE)

# 4: checks
s=base('Какие ошибки ищем',4,'ПОКРЫТИЕ')
items=[('Арифметика','Количество, ставка и итог',TEAL),('Период','Даты и отчётный месяц',BLUE),('Позиции','Калькуляция и УПД',GOLD),('Расходы','Строки и подтверждения',TEAL),('ТЗ','Требования и отчёт',BLUE),('Результат','Отдельная оценка риска',GOLD)]
for i,(a,b,c) in enumerate(items):card(s,.85+(i%3)*3.95,2.0+(i//3)*2.12,3.65,1.83,a,b,c)
txt(s,'Формальное выполнение условия и пригодность результата показываются отдельно.',.89,6.49,11.5,.36,15,MUTED)

# 5: methods
s=base('Для разных задач — разные методы',5,'МЕТОДЫ')
for i,(name,desc,col) in enumerate([('Правила','Суммы, даты и реквизиты',TEAL),('OCR','Сканы и изображения',BLUE),('E5','Смысловая близость формулировок',GOLD),('LLM','Только неоднозначные пары',RED)]):
    y=2.0+i*1.04; rect(s,.86,y,11.62,.82,PANEL,EDGE,True); rect(s,.86,y,.1,.82,col)
    txt(s,name,1.2,y+.2,2.0,.38,19,col,True); txt(s,desc,3.15,y+.22,8.7,.37,17,WHITE)
txt(s,'Проверка ТЗ работает по проверяемым правилам и не требует LLM.',.9,6.57,11.5,.36,15,MUTED)

# 6: equation
s=base('Пример: ошибка видна до копейки',6,'ПРИМЕР ПРОВЕРКИ')
rect(s,.85,2.0,5.46,3.48,PANEL,EDGE,True); rect(s,6.56,2.0,5.93,3.48,PANEL2,EDGE,True)
txt(s,'В КАЛЬКУЛЯЦИИ',1.2,2.37,4.7,.3,12,MUTED,True)
txt(s,'T-02',1.18,2.92,4.6,.6,28,WHITE,True)
txt(s,'12 часов × 2 000 ₽',1.19,3.75,4.75,.48,20,WHITE)
txt(s,'Указано: 30 000 ₽',1.19,4.5,4.8,.48,19,GOLD,True)
txt(s,'ПРОВЕРКА',6.9,2.37,4.7,.3,12,TEAL,True)
txt(s,'24 000 ₽',6.89,2.9,4.9,.75,36,WHITE,True)
txt(s,'12 × 2 000 ₽',6.91,3.85,4.5,.42,19,MUTED)
txt(s,'Разница: 6 000 ₽',6.9,4.51,4.95,.45,22,RED,True)
txt(s,'Карточка ведёт к строке 6 листа «Калькуляция» и предлагает пересчитать позицию.',1.03,5.9,11.25,.78,17,WHITE)

# 7: demo
s=base('Демонстрационный прогон',7,'РЕЗУЛЬТАТ')
for i,(n,label,col) in enumerate([('10','документов',TEAL),('25','замечаний',BLUE),('12','критичных',GOLD),('24/24','известных проблем',TEAL)]):
    x=.86+i*2.97; rect(s,x,2.22,2.7,3.2,PANEL,EDGE,True)
    txt(s,n,x+.18,2.75,2.34,.9,38,col,True,PP_ALIGN.CENTER)
    txt(s,label,x+.22,4.07,2.26,.55,16,WHITE,align=PP_ALIGN.CENTER)
txt(s,'Найдено 24 из 24 заранее размеченных проблем демо-комплекта.',1.11,5.96,11.1,.55,18,MUTED)

# 8: customer
s=base('На документах заказчика',8,'РЕЗУЛЬТАТ')
rect(s,.85,2.02,6.43,3.88,PANEL,EDGE,True)
txt(s,'40',1.13,2.46,5.85,1.4,67,TEAL,True,PP_ALIGN.CENTER)
txt(s,'пунктов карты отмечены',1.28,4.32,5.55,.53,22,WHITE,align=PP_ALIGN.CENTER)
for i,(n,t) in enumerate([('0','пропущено'),('0','частично'),('0','с рекомендациями')]):
    y=2.02+i*1.29;rect(s,7.57,y,4.91,1.05,PANEL2,EDGE,True)
    txt(s,n,7.87,y+.23,.7,.5,27,BLUE,True);txt(s,t,8.7,y+.32,3.42,.45,16,WHITE)
txt(s,'Модуль ТЗ добавил предупреждение по п. 3.2 договора 1. Принятые комплекты новых замечаний не дали.',.94,6.2,11.4,.6,15,MUTED)

# 9: UI schematic
s=base('Как выглядит результат',9,'ИНТЕРФЕЙС')
rect(s,.85,1.95,11.63,4.7,PANEL,EDGE,True)
rect(s,.85,1.95,11.63,.65,PANEL2)
txt(s,'АУДИТОР     Обзор     Документы     Замечания',1.15,2.15,9.8,.27,12,WHITE,True)
for i,(n,t,c) in enumerate([('10','документов',TEAL),('25','замечаний',GOLD),('12','критичных',RED)]):
    x=1.16+i*3.65;rect(s,x,2.91,3.32,1.0,BG,None,True);txt(s,n,x+.17,3.05,.74,.5,25,c,True);txt(s,t,x+1.02,3.2,2.1,.35,13,WHITE)
rect(s,1.16,4.17,10.94,1.56,BG,None,True)
txt(s,'T-02  ·  сумма строки расходится с расчётом',1.47,4.4,9.8,.38,18,WHITE,True)
txt(s,'Калькуляция, лист 1, строка 6    →    рекомендация: пересчитать позицию',1.48,4.99,9.75,.48,14,MUTED)
txt(s,'В интерфейсе также доступны найденные работы, расходы и ограничения охвата. Данные можно получить в JSON.',.89,6.71,11.6,.34,14,MUTED)

# 10: setup
s=base('Локальный запуск',10,'АРХИТЕКТУРА')
for i,(t,b,c) in enumerate([('Браузер','Интерфейс проверки',TEAL),('FastAPI','Загрузка и отчёт',BLUE),('Модули аудита','Правила, OCR, E5',GOLD)]):
    x=.85+i*4.02;rect(s,x,2.4,3.56,2.2,PANEL,EDGE,True);txt(s,t,x+.25,2.78,3.0,.45,21,c,True);txt(s,b,x+.25,3.51,3.0,.5,16,MUTED)
    if i<2:txt(s,'→',x+3.67,3.22,.3,.4,22,TEAL,True)
rect(s,.85,5.03,11.62,1.17,PANEL2,None,True)
txt(s,'Зависимости — requirements.txt. Docker доступен для правил, OCR и эмбеддингов.',1.13,5.25,11.0,.43,17,WHITE)
txt(s,'Файл LLM хранится отдельно от образа: он крупный и необязательный. Внешние API не вызываются.',.92,6.47,11.45,.36,14,MUTED)

# 11: manual
s=base('Что остаётся для ручной сверки',11,'ГРАНИЦЫ ПРОВЕРКИ')
for i,(t,b,c) in enumerate([('Реквизиты','Мелкий текст на сканах',TEAL),('Условия','Часть допсоглашений',BLUE),('Фото и ТЗ','Полнота подтверждения',GOLD),('Курс валют','Числовая сверка курса',RED)]):
    x=.85+(i%2)*5.97;y=2.02+(i//2)*1.92;card(s,x,y,5.66,1.63,t,b,c)
txt(s,'Эти пункты отмечены в результатах проверки заказчика.',.91,6.32,11.3,.44,16,MUTED)

# 12: team
s=base('Команда и сдача',12,'КОМАНДА')
members=[('Роман Иванов','данные и оценка качества'),('Артем Чурмаев','разбор документов и OCR'),('Александр Зотов','проверка ТЗ и логика аудита'),('Сергей Смирнов','веб-интерфейс и API'),('Виталий Протопопов','развёртывание и запуск'),('Константин Гашев','архитектура и интеграция')]
for i,(name,role) in enumerate(members):
    x=.85+(i%3)*3.95;y=1.95+(i//3)*1.66
    rect(s,x,y,3.67,1.42,PANEL,EDGE,True);rect(s,x+.21,y+.27,.06,.36,[TEAL,BLUE,GOLD][i%3])
    txt(s,name,x+.39,y+.25,3.04,.36,17,WHITE,True);txt(s,role,x+.39,y+.79,3.0,.43,13,MUTED)
rect(s,.85,5.66,11.62,.77,PANEL2,None,True)
txt(s,'Выступление и демонстрация — Константин Гашев',1.14,5.86,10.9,.38,18,WHITE,True)
link(s,'Текстовый отчёт','https://github.com/Axer-me/hackaton_auditor_final/blob/main/delivery/Итоговый_отчёт.docx',.9,6.68,2.55)
link(s,'Материалы проекта','https://github.com/Axer-me/hackaton_auditor_final',3.65,6.68,3.0)

prs.save(OUT)
pdfc.save()
print(OUT,PDF)
