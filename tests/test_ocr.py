import time
from fpdf import FPDF
from app.auditor import parse
from app.auditor.images import OCRResult


def test_hidden_pdf_text_never_enters_paragraphs(tmp_path, monkeypatch):
    p=tmp_path/'masked.pdf'
    pdf=FPDF(); pdf.add_page(); pdf.set_font('Helvetica',size=12)
    pdf.text(15,20,'PRIVATE_SECRET')
    pdf.set_fill_color(0,0,0);pdf.rect(10,12,100,12,style='F')
    pdf.text(15,40,'Visible information for the auditor with enough text to read.')
    pdf.output(str(p))
    monkeypatch.setattr(parse,'_ocr_pdf_page',lambda *a:OCRResult('Visible OCR','test'))
    d=parse.parse_file(p)
    assert 'PRIVATE_SECRET' not in d.text
    assert 'Visible' in d.text
    assert d.pages[0].number==1


def test_mixed_pdf_ocr_preserves_page_numbers(tmp_path,monkeypatch):
    p=tmp_path/'mixed.pdf'
    pdf=FPDF();pdf.add_page();pdf.set_font('Helvetica',size=12)
    pdf.text(15,20,'A text page with sufficient readable characters for extraction.')
    pdf.add_page();pdf.output(str(p))
    monkeypatch.setattr(parse,'_ocr_pdf_page',lambda *a:OCRResult('Scanned result','test-ocr'))
    d=parse.parse_file(p)
    assert [page.method for page in d.pages]==['text','test-ocr']
    assert d.paragraph_pages[-1]==2


def test_exhausted_budget_is_explicit(tmp_path):
    p=tmp_path/'budget.pdf'
    pdf=FPDF();pdf.add_page();pdf.output(str(p))
    d=parse.parse_file(p,deadline=time.monotonic()-1)
    assert d.error
    assert d.pages[0].error


def test_scan_with_signature_text_still_runs_ocr(tmp_path, monkeypatch):
    from PIL import Image
    image=tmp_path/"scan.png"
    Image.new("RGB", (800,1000), "white").save(image)
    path=tmp_path/"signed-scan.pdf"
    pdf=FPDF(); pdf.add_page(); pdf.image(str(image),x=10,y=10,w=190,h=230)
    pdf.set_font("Helvetica",size=10)
    pdf.text(10,260,"Electronic signature stamp with enough characters to look like a text page.")
    pdf.output(str(path))
    called=[]
    def recognize(*args):
        called.append(args[1])
        return OCRResult("Recognized primary document", "test-ocr")
    monkeypatch.setattr(parse,"_ocr_pdf_page",recognize)
    doc=parse.parse_file(path)
    assert called==[1]
    assert doc.pages[0].method=="test-ocr"


def test_pdf_vertical_span_is_preserved(tmp_path):
    path=tmp_path/"merged.pdf"
    pdf=FPDF(); pdf.add_page();pdf.set_font("Helvetica",size=12)
    for x in (10,40,70,100):pdf.line(x,20,x,60)
    pdf.line(10,20,100,20);pdf.line(10,60,100,60);pdf.line(10,40,70,40)
    pdf.text(12,30,"First");pdf.text(42,30,"100");pdf.text(72,30,"Shared")
    pdf.text(12,50,"Second");pdf.text(42,50,"200")
    pdf.text(10,80,"Additional text to avoid unnecessary image recognition.")
    pdf.output(str(path))
    doc=parse.parse_file(path)
    assert doc.tables
    assert (1,2,2) in doc.tables[0].row_spans


def test_read_error_links_failed_pdf_page(tmp_path):
    from app.auditor.audit import _check_read_errors
    from app.auditor.extract import DocFacts
    from app.auditor.parse import RawDoc, RawPage

    raw = RawDoc(tmp_path / 'scan.pdf', 'scan.pdf', '.pdf', role='financial',
                 error='Не удалось прочитать страницу 7',
                 pages=[RawPage(6, 'Текст', 'text'), RawPage(7, '', 'ocr', 'Текст не обнаружен')])
    findings = []
    _check_read_errors([DocFacts(raw)], findings)
    assert findings[0]['locations'][0]['page'] == 7
    assert findings[0]['locations'][0]['document'] == 'scan.pdf'
