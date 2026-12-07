"""Build downloadable, branded financial reports."""
from decimal import Decimal
from html import escape
from io import BytesIO
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

INK = colors.HexColor('#151515')
ACCENT = colors.HexColor('#FEA75E')
PAPER = colors.HexColor('#F5F5F2')
MUTED = colors.HexColor('#555550')
LINE = colors.HexColor('#DEDED8')
LOGO = Path(__file__).parent / 'static' / 'logo.png'


def generate_report(title, headers, rows, filters, generated, stats=None):
    output = BytesIO()
    doc = SimpleDocTemplate(output, pagesize=landscape(A4), leftMargin=32, rightMargin=32,
                            topMargin=100, bottomMargin=47, title=title, author='Venue Defected Studio')
    width, height = doc.pagesize

    def page_brand(canvas, document):
        canvas.saveState()
        canvas.setFillColor(INK)
        canvas.rect(0, height-82, width, 82, fill=1, stroke=0)
        canvas.setFillColor(ACCENT)
        canvas.rect(0, height-85, width, 3, fill=1, stroke=0)
        canvas.drawImage(str(LOGO), 32, height-57, width=150, height=39.2, mask='auto')
        canvas.setFillColor(colors.white)
        canvas.setFont('Helvetica-Bold', 20)
        canvas.drawRightString(width-32, height-39, title)
        canvas.setFont('Helvetica', 9)
        canvas.drawRightString(width-32, height-57, 'Venue Defected Studio  |  Cape Town  |  ZAR')
        canvas.setStrokeColor(LINE)
        canvas.line(32, 33, width-32, 33)
        canvas.setFillColor(MUTED)
        canvas.setFont('Helvetica', 8)
        canvas.drawString(32, 20, 'Internal financial report  |  Generated ' + generated)
        canvas.drawRightString(width-32, 20, f'Page {document.page}')
        canvas.restoreState()

    normal = ParagraphStyle('Cell', fontName='Helvetica', fontSize=8, leading=10, textColor=INK)
    numeric = ParagraphStyle('Amount', parent=normal, alignment=TA_RIGHT)
    heading = ParagraphStyle('Column', parent=normal, fontName='Helvetica-Bold', textColor=colors.white)
    label = ParagraphStyle('Label', parent=normal, fontName='Helvetica-Bold', textColor=MUTED, fontSize=9)
    value = ParagraphStyle('Value', parent=normal, fontName='Helvetica-Bold', fontSize=17, leading=22)
    info = ParagraphStyle('Filters', parent=normal, fontSize=9, leading=13, textColor=MUTED)

    def paragraph(text, style=normal):
        return Paragraph(escape(str(text) if text != '' else '—'), style)

    def rand(amount):
        return f'R {Decimal(amount):,.2f}'

    if stats is not None:
        stats = list(stats)
    elif 'Turnover' in headers:
        indices = [headers.index(name) for name in ('Turnover','Expenses','Profit')]
        stats = [(name, rand(sum(Decimal(row[index]) for row in rows)))
                 for name, index in zip(('Recorded turnover','Recorded expenses','Actual profit'),indices)]
        if title == 'Upcoming events':
            indices = [headers.index(name) for name in ('Forecast income','Budgeted expenses','Projected profit')]
            stats = [(name, rand(sum(Decimal(row[index]) for row in rows if row[index] != '')))
                     for name, index in zip(('Predicted income','Budgeted expenses','Projected profit'), indices)]
    else:
        stats = [(kind, rand(sum(Decimal(row[-1]) for row in rows if row[2]==kind)))
                 for kind in ('Income','Expense')]
    if len(stats) < 6:
        stats.append(('Records', str(len(rows))))
    cards = Table([[paragraph(name,label) for name, _ in stats],
                   [paragraph(total,value) for _, total in stats]], colWidths=[doc.width/len(stats)]*len(stats))
    cards.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,-1),PAPER),
                               ('LINEABOVE',(0,0),(-1,0),2,ACCENT),
                               ('TOPPADDING',(0,0),(-1,0),9),
                               ('BOTTOMPADDING',(0,-1),(-1,-1),9),
                               ('LEFTPADDING',(0,0),(-1,-1),11)]))
    story = [paragraph(filters,info),Spacer(1,10),cards,Spacer(1,15)]
    if not rows:
        story.append(paragraph('No records match the selected filters.'))
    else:
        money_columns = {'Forecast income','Budgeted expenses','Projected profit','Turnover',
                         'Expenses','Profit','Profit variance','Amount (ZAR)'}
        widths = {'Event':2.1,'Organizer':1.75,'Client':1.4,'Description':2.8,'Reference':1.5,'Date':1.1,'Supporting file':1.5}
        weights = [widths.get(name,1) for name in headers]
        data = [[paragraph(name,heading) for name in headers]]
        for row in rows:
            data.append([paragraph(rand(cell) if cell != '' and name in money_columns else cell,
                                   numeric if name in money_columns else normal)
                         for name, cell in zip(headers,row)])
        table = LongTable(data, colWidths=[doc.width*w/sum(weights) for w in weights],
                          repeatRows=1, splitInRow=1)
        table.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),INK),
                                    ('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,PAPER]),
                                    ('LINEBELOW',(0,0),(-1,0),1,ACCENT),
                                    ('VALIGN',(0,0),(-1,-1),'TOP'),
                                    ('LEFTPADDING',(0,0),(-1,-1),5),
                                    ('RIGHTPADDING',(0,0),(-1,-1),5),
                                    ('TOPPADDING',(0,0),(-1,-1),6),
                                    ('BOTTOMPADDING',(0,0),(-1,-1),6)]))
        story.append(table)
    doc.build(story, onFirstPage=page_brand, onLaterPages=page_brand)
    output.seek(0)
    return output
