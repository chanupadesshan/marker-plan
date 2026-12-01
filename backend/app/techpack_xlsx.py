"""
Import a BOM workbook (.xlsx) as one combined Tech Pack.
Every component row (a quality-colour code such as 1832-4209 on a sheet) becomes one material row, all in
a single Tech Pack, and a PDF listing them is generated so the Tech Pack can be reviewed like an uploaded one.
"""
import re
from io import BytesIO
import openpyxl
import pymupdf
from .techpack_schema import Colorway, ColorwayHeader, DocumentExtraction, Material, WovensPageTable

CODE = re.compile(r'\d{4}(?:-\d+)+')
ROWS_PER_PAGE = 28


def clean(value):
    """
    Purpose: Turn a cell value into trimmed text.
    Input: value - any cell value.
    Output: the text without surrounding spaces, or '' when the cell is empty.
    """
    return '' if value is None else str(value).strip()


def contract_colours(workbook):
    """
    Purpose: Read the contract-to-colour table of the QTY sheet (columns: quality, colour, contract, ...).
    Input: workbook - an open openpyxl workbook.
    Output: (colours, qualities): a dict of contract number -> colour code, and the list of quality ids found.
    """
    colours, qualities = {}, []
    if 'QTY' not in workbook.sheetnames:
        return colours, qualities
    for row in workbook['QTY'].iter_rows(values_only=True):
        quality, colour, contract = (clean(row[i]) if len(row) > i else '' for i in range(3))
        if re.fullmatch(r'\d{4}', quality) and re.fullmatch(r'\d{4}', colour) and re.fullmatch(r'\d{5,}', contract):
            colours[contract] = colour
            if quality not in qualities:
                qualities.append(quality)
    return colours, qualities


def sheet_rows(sheet):
    """
    Purpose: Find the component rows of one sheet: a code like 1832-4209 in a cell, with the contract number(s) beside it.
    Input: sheet - an openpyxl worksheet.
    Output: a list of (code, contracts) in sheet order; a code repeated lower on the sheet is kept once.
    """
    found, seen = [], set()
    for row in sheet.iter_rows(min_row=1, max_row=60, max_col=6, values_only=True):
        cells = [clean(c) for c in row]
        code = next((c for c in cells if CODE.fullmatch(c)), '')
        if not code or code in seen:
            continue
        seen.add(code)
        contracts = []
        for cell in cells:
            contracts += re.findall(r'\b\d{6}\b', cell)
        found.append((code, contracts))
    return found


def parse_workbook(payload: bytes):
    """
    Purpose: Read the workbook into one Tech Pack extraction.
    Input: payload - the .xlsx file contents.
    Output: a DocumentExtraction with one Material per component row of every sheet, plus the page tables.
    Raises ValueError when the file is not a workbook or has no component rows.
    """
    try:
        workbook = openpyxl.load_workbook(BytesIO(payload), data_only=True, read_only=False)
    except Exception as exc:
        raise ValueError('The file is not a readable Excel workbook') from exc
    colours, qualities = contract_colours(workbook)
    style = ''
    materials = []
    for sheet in workbook.worksheets:
        if sheet.title in ('QTY', 'MINI MKR NAME', 'PTN DTL'):
            continue
        if not style:
            style = next((clean(r[1]) for r in sheet.iter_rows(min_row=1, max_row=6, max_col=2, values_only=True)
                          if clean(r[0]).startswith('ST') and re.fullmatch(r'\d+', clean(r[1]))), '')
        for code, contracts in sheet_rows(sheet):
            codes = [colours[c] for c in contracts if c in colours]
            colorways = [Colorway(code=colour, name=f'Contract {contract}', material_color_code=code.split('-', 1)[1],
                                  fabric_reference=code) for contract, colour in zip(contracts, codes)]
            materials.append(Material(category='wovens', material_code=code, description=f'{sheet.title} component {code}',
                                      placement=sheet.title, colorways=colorways))
    if not materials:
        raise ValueError('No component rows (codes like 1832-4209) were found in the workbook')
    pages = [materials[i:i + ROWS_PER_PAGE] for i in range(0, len(materials), ROWS_PER_PAGE)]
    for number, group in enumerate(pages, 1):
        for material in group:
            material.source_pages = [number]
    headers = [ColorwayHeader(code=colour) for colour in dict.fromkeys(colours.values())]
    return DocumentExtraction(
        style_number=style or None, design_numbers=qualities, design_number=qualities[0] if len(qualities) == 1 else None,
        materials=materials, source_pages=list(range(1, len(pages) + 1)),
        warnings=['Imported from an Excel workbook: descriptions, composition and per-garment quantities are not in the file; add them with Edit BOM.'],
        page_tables=[WovensPageTable(page_number=n, materials=g, colorway_headers=headers) for n, g in enumerate(pages, 1)])


FONT = 7
LEADING = 9


def wrap(text, width):
    """
    Purpose: Break text into lines that fit a column width.
    Input: text - the cell text; width - the usable width in points.
    Output: a list of lines (one empty line for empty text).
    """
    lines = []
    for part in (text or '').split(chr(10)):
        line = ''
        for word in part.split():
            trial = f'{line} {word}'.strip()
            if line and pymupdf.get_text_length(trial, 'helv', FONT) > width:
                lines.append(line)
                line = word
            else:
                line = trial
        lines.append(line)
    return lines or ['']


def colour_text(material, header):
    """
    Purpose: The text of one colourway cell: the material colour used for a garment colourway column.
    Input: material - a Material; header - the ColorwayHeader of the column.
    Output: for example '4209 Forest Night', 'NOT USED', or '' when the material has no entry for that colourway.
    """
    for colorway in material.colorways:
        if colorway.code == header.code:
            if (colorway.material_color_name or '').upper() == 'NOT USED':
                return 'NOT USED'
            return ' '.join(x for x in (colorway.material_color_code, colorway.material_color_name) if x) or ''
    return ''


def build_pdf(extraction: DocumentExtraction, title: str) -> bytes:
    """
    Purpose: Draw the combined BOM as a PDF in the Tech Pack layout (No / Dev No, Description, Composition, Placement,
    Qty and one column per garment colourway), so it can be viewed beside the extraction.
    Input: extraction - the DocumentExtraction; title - the heading, normally the file name.
    Output: the PDF file contents. Page n holds exactly the materials of page table n.
    """
    pdf = pymupdf.open()
    left, total = 30, 782
    for table in extraction.page_tables:
        headers = table.colorway_headers
        colour_width = min(80, 270 / max(1, len(headers)))
        fixed = [('No / Dev No', 52), ('Description', 150), ('Composition', 110), ('Placement type / Placement', 190), ('Qty', 38)]
        widths = [w for _, w in fixed] + [colour_width] * len(headers)
        xs = [left + sum(widths[:i]) for i in range(len(widths))]
        page = pdf.new_page(width=842, height=595)
        page.insert_text((left, 24), f'{extraction.style_number or ""} - Wovens BOM - {title}'.strip(' -'), fontsize=11, fontname='hebo')
        page.insert_text((left, 36), f'Page {table.page_number} of {len(extraction.page_tables)}', fontsize=7, fontname='helv')
        y = 46
        labels = [label for label, _ in fixed] + [' '.join(x for x in (h.code, h.name) if x) for h in headers]
        head = [wrap(label, w - 6) for label, w in zip(labels, widths)]
        height = max(len(c) for c in head) * LEADING + 6
        page.draw_rect(pymupdf.Rect(left, y, left + sum(widths), y + height), color=(0, 0, 0), fill=(0.9, 0.9, 0.9), width=0.6)
        for x, cell in zip(xs, head):
            for n, line in enumerate(cell):
                page.insert_text((x + 3, y + 9 + n * LEADING), line, fontsize=FONT, fontname='hebo')
        y += height
        category = None
        for material in table.materials:
            if material.category != category:
                category = material.category
                page.insert_text((left, y + 10), category.capitalize(), fontsize=8, fontname='hebo')
                y += 14
            cells = [' '.join(x for x in (material.material_code, material.developer_code) if x), material.description,
                     material.composition, ' - '.join(x for x in (material.placement_type, material.placement) if x),
                     ' '.join(x for x in (material.quantity, material.unit) if x)]
            cells += [colour_text(material, h) for h in headers]
            wrapped = [wrap(c or '', w - 6) for c, w in zip(cells, widths)]
            height = max(len(c) for c in wrapped) * LEADING + 6
            page.draw_rect(pymupdf.Rect(left, y, left + sum(widths), y + height), color=(0, 0, 0), width=0.5)
            for x, cell in zip(xs, wrapped):
                for n, line in enumerate(cell):
                    page.insert_text((x + 3, y + 9 + n * LEADING), line, fontsize=FONT, fontname='helv')
            y += height
    data = pdf.tobytes()
    pdf.close()
    return data
