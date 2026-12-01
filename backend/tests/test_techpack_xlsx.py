from io import BytesIO
import openpyxl
import pymupdf
from app.techpack_xlsx import build_pdf, parse_workbook


def workbook():
    wb = openpyxl.Workbook()
    qty = wb.active
    qty.title = 'QTY'
    qty.append(['note'])
    qty.append(['Contract', 'Color', 'C44'])
    qty.append([1832, 4298, 361091, 28])
    qty.append([1832, 9900, 361094, 28])
    sheet = wb.create_sheet('SH')
    sheet.append([None] * 5)
    sheet.append(['PO:'])
    sheet.append(['ST:NO', 1750])
    sheet.append([None, None, None, 361091, '1832-4209', 28])
    sheet.append([None, None, None, 361094, '1832-9900', 28])
    sheet.append([None, None, None, None, '1832-4209', 0])
    combined = wb.create_sheet('1645-1933')
    combined.append([None] * 5)
    combined.append([None] * 5)
    combined.append([None] * 5)
    combined.append([None, None, None, '361091 361094', '1645-9900', 5])
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def test_all_sheets_become_one_tech_pack():
    result = parse_workbook(workbook())
    assert result.style_number == '1750' and result.design_numbers == ['1832']
    assert [m.material_code for m in result.materials] == ['1832-4209', '1832-9900', '1645-9900']
    assert result.materials[0].colorways[0].code == '4298'
    assert [c.name for c in result.materials[2].colorways] == ['Contract 361091', 'Contract 361094']


def test_pdf_has_one_page_per_table_and_lists_codes():
    result = parse_workbook(workbook())
    with pymupdf.open(stream=build_pdf(result, 'x'), filetype='pdf') as pdf:
        assert len(pdf) == len(result.page_tables) == 1
        assert '1645-9900' in pdf[0].get_text()
