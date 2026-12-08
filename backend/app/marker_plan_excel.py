"""One production sheet: stacked marker groups and colour-coded material columns."""
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from io import BytesIO
import xlsxwriter
from xlsxwriter.utility import xl_rowcol_to_cell, xl_col_to_name
from .marker_plan import (PlanRequest, material_colour, material_demand, one_piece, order_demand, planner_input, used_orders,
                          whole_quantity, nesting_details)
from decimal import Decimal
from .marker_plan_colour import colour_split
from .marker_planner import Lay, validate_plan

# Sampled from the user's production-sheet screenshot, in material order.
PLIES_COLORS = ['DAEEF3', 'DDD9C4', 'FCD5B4', 'B8CCE4']
USAGE_COLORS = ['D8E4BC', 'B1A0C7', 'FDE9D9', 'FDE9D9']
HEADER_COLORS = ['DCE6F1', 'E4DFEC', 'FCD5B4', '92CDDC']
SEPARATOR = 'FABF8F'
# Layer length = marker length + this many cm (the production sheet adds 1 cm, e.g. 587.20 -> 588.20).
LAYER_ALLOWANCE_CM = 1


def validate_export(job):
    if job['status'] != 'complete' or not job.get('saved') or not (job.get('summary') or {}).get('complete'):
        raise ValueError('Only complete, saved plans with a validated result for every material can be downloaded.')
    request = PlanRequest.model_validate(job['request'])
    demand = order_demand(request.orders)
    if list(demand.sizes) != job['sizes'] or list(demand.quantities) != job['quantities']:
        raise ValueError('The saved order quantities do not match the plan.')
    if len(request.materials) != len(job['materials']):
        raise ValueError('The saved materials do not match the plan.')
    for material, entry in zip(request.materials, job['materials']):
        result = entry['result'] or {}
        if result.get('status') not in ('OPTIMAL', 'FEASIBLE') or not result.get('validated'):
            raise ValueError('Every material must have a validated plan.')
        # Each material is planned on only the contracts it is used on; older plans (no 'quantities') used every contract.
        material_plan_demand = demand
        if 'quantities' in entry:
            material_plan_demand = material_demand(request.orders, material, demand.sizes)
            if entry['quantities'] != list(material_plan_demand.quantities):
                raise ValueError('The saved material quantities do not match the plan.')
        checked = planner_input(material_plan_demand, material, request)
        if result.get('planned_by_colour'):
            # Planned colour by colour: each colour has its own final lay, so only the minimum-plies rule is relaxed here.
            checked = replace(checked, min_plies=1)
        validate_plan(checked,
                      [Lay(tuple(lay['counts']), lay['plies']) for lay in result['lays']])
    return request


def _joined(values):
    return ', '.join(dict.fromkeys(str(v) for v in values if v))


def grouped_markers(lays):
    """Group identical ratios within one material; keep original lay numbers and limits visible."""
    groups = {}
    for lay in lays:
        key = tuple(lay['counts'])
        if key not in groups:
            groups[key] = {'marker_id': lay['marker_id'], 'counts': list(key), 'plies': 0, 'lays': []}
        group = groups[key]
        group['plies'] += lay['plies']
        group['lays'].append((lay['number'], lay['plies']))
    return list(groups.values())


def order_by_colour(markers, plies_by_colour):
    """
    Purpose: List the markers fabric by fabric, as the production sheet does: the first colour's markers come first, the
    next colour starts on the next row, and a marker shared with an earlier colour stays where it was first used.
    Inside a colour the markers with the most plies come first (ties keep the plan's order).
    Input: markers - the grouped markers of one material; plies_by_colour - for each colour in column order, a dict of
    marker counts tuple -> plies.
    Output: the same markers in the new order (markers no colour uses go last).
    """
    placed, ordered = set(), []
    for plies in plies_by_colour:
        own = [marker for marker in markers if id(marker) not in placed and plies.get(tuple(marker['counts']), 0) > 0]
        own.sort(key=lambda marker: -plies[tuple(marker['counts'])])
        ordered += own
        placed |= {id(marker) for marker in own}
    return ordered + [marker for marker in markers if id(marker) not in placed]


def _label(entry, source, orders):
    colors = source.get('colorways') or []
    selected = {str(order.get('color_id')) for order in orders if order.get('color_id')}
    relevant = [color for color in colors if color.get('code') in selected] or colors
    code = entry.get('material_code') or 'Material'
    number = code[1:] if code.startswith('R') else code
    fabric = _joined(color.get('material_color_code') for color in relevant)
    return f'{number}-{fabric}' if fabric else code


LETTER_SIZES = {'XXS': 0, 'XS': 1, 'S': 2, 'M': 3, 'L': 4, 'XL': 5, 'XXL': 6, '2XL': 6, 'XXXL': 7, '3XL': 7, '4XL': 8, '5XL': 9}


def size_key(label):
    """
    Purpose: Order size labels as the production sheet does: C44-C64 (regular), then D sizes (short), then C146 upwards
    (long); letter sizes from small to large; plain numbers upwards. Unknown labels stay last, in their original order.
    Input: label - a size label such as '-C44'.
    Output: a sort key.
    """
    text = str(label).strip().lstrip('-').upper()
    if text[:1] in ('C', 'D') and text[1:].isdigit():
        number = int(text[1:])
        return (1 if text[0] == 'D' else 2 if number >= 100 else 0), number
    if text in LETTER_SIZES:
        return 3, LETTER_SIZES[text]
    if text.isdigit():
        return 4, int(text)
    return 5, 0


def in_size_order(job):
    """
    Purpose: List a plan's sizes in production-sheet order without changing the saved plan.
    Input: job - a completed, validated plan.
    Output: a copy of the job with sizes, quantities and every marker's counts reordered together.
    """
    order = sorted(range(len(job['sizes'])), key=lambda i: size_key(job['sizes'][i]))

    def arrange(values):
        return [values[i] for i in order]

    materials = []
    for entry in job['materials']:
        result = entry.get('result') or {}
        if result.get('lays'):
            result = {**result, 'lays': [{**lay, 'counts': arrange(lay['counts'])} for lay in result['lays']],
                      'markers': [{**marker, 'counts': arrange(marker['counts'])} for marker in result.get('markers', [])]}
        changed = {**entry, 'result': result or entry.get('result')}
        if 'quantities' in entry:
            changed['quantities'] = arrange(entry['quantities'])
        materials.append(changed)
    return {**job, 'sizes': arrange(job['sizes']), 'quantities': arrange(job['quantities']), 'materials': materials}


def divide_material(request, job, index, markers):
    """
    Purpose: Divide one material's plies between its colours. The Excel and the plan screen both use this, so they agree.
    Input: request - the PlanRequest; job - the saved plan; index - the material's position; markers - its grouped_markers.
    Output: (positions of the contracts the material is used on, colour_split's result or None).
    """
    # Only the contracts this material is used on (older plans used every contract).
    if 'quantities' in job['materials'][index]:
        kept = used_orders(request.materials[index], request.orders)
        positions = [i for i, order in enumerate(request.orders) if any(order is other for other in kept)]
    else:
        positions = list(range(len(request.orders)))
    return positions, colour_split(request, request.materials[index], markers, job['sizes'], [request.orders[i] for i in positions])


def colour_name(entry, colour):
    """
    Purpose: Name a material colour the way the production sheet does, for example '1832-4209'.
    Input: entry - the material's job entry; colour - the material colour code.
    Output: the material code without its leading R, a dash and the colour.
    """
    code = entry.get('material_code') or 'Material'
    return f"{code[1:] if code.startswith('R') else code}-{colour}"


def colour_view(job):
    """
    Purpose: Tell the plan screen how many plies of each marker belong to each material colour.
    Input: job - a completed plan.
    Output: one (colours, missing) pair per material. colours is a list of {label, contracts, plies by marker id}, or None
    when the material has a single colour or no plan; missing is True when it has several colours that could not be divided.
    """
    request = PlanRequest.model_validate(job['request'])
    job = in_size_order(job)  # the Excel divides the plies in this order too, so both get the same split
    views = []
    for index, entry in enumerate(job['materials']):
        result = entry.get('result') or {}
        if result.get('status') not in ('OPTIMAL', 'FEASIBLE'):
            views.append((None, False))
            continue
        positions, divided = divide_material(request, job, index, grouped_markers(result['lays']))
        mine = [request.orders[i] for i in positions]
        if divided is None:
            views.append((None, len({material_colour(request.materials[index], order) for order in mine}) > 1))
            continue
        ids = {tuple(marker['counts']): marker['id'] for marker in result['markers']}
        views.append(([{'label': colour_name(entry, colour), 'contracts': [mine[i].label for i in members],
                        'plies': {ids[counts]: value for counts, value in plies.items() if value}}
                       for colour, members, plies in divided], False))
    return views


def build_marker_plan_excel(job):
    request = validate_export(job)
    job = in_size_order(job)
    buffer = BytesIO()
    workbook = xlsxwriter.Workbook(buffer, {'in_memory': True, 'strings_to_formulas': False, 'strings_to_urls': False})
    workbook.set_properties({'title': 'Marker plan', 'author': 'Concord Apparel'})
    cache = {}

    def fmt(color=None, bold=False, border=True, number='0', align='center', wrap=False):
        key = color, bold, border, number, align, wrap
        if key not in cache:
            options = {'font_name': 'Arial', 'font_size': 8, 'font_color': '#000000',
                       'valign': 'vcenter', 'align': align, 'bold': bold, 'num_format': number,
                       'text_wrap': wrap}
            if color:
                options['bg_color'] = '#' + color
            if border:
                options['border'] = 1
            cache[key] = workbook.add_format(options)
        return cache[key]

    sizes, quantities, orders = job['sizes'], job['quantities'], job['request']['orders']
    materials = list(zip(job['materials'], job['request']['materials']))
    normalize = lambda value: ' '.join(str(value or '').split()).casefold()

    def order_values(order):
        by_size = {}
        for size_row in order['size_rows']:
            key = normalize(size_row['size'])
            by_size[key] = by_size.get(key, 0) + whole_quantity(size_row['quantity'])
        return [by_size.get(normalize(size), 0) for size in sizes]

    # One column group per material and colour. Contracts whose material colour differs are split into their own
    # columns when the saved plies can be divided exactly; otherwise the material keeps one combined column.
    fabrics = []
    for index, (entry, source) in enumerate(materials):
        markers = grouped_markers(entry['result']['lays'])
        positions, divided = divide_material(request, job, index, markers)
        mine_orders = [orders[i] for i in positions]
        if divided is None:
            fabrics.append({'material': index, 'label': _label(entry, source, mine_orders), 'orders': mine_orders, 'plies': None})
            continue
        for colour, members, plies in divided:
            fabrics.append({'material': index, 'label': colour_name(entry, colour) if colour else _label(entry, source, mine_orders),
                            'orders': [mine_orders[i] for i in members], 'plies': plies, 'colour': colour})
    for fabric in fabrics:
        fabric['demand'] = [sum(column) for column in zip(*[order_values(order) for order in fabric['orders']])] or [0] * len(sizes)
        source = request.materials[fabric['material']]
        fabric['demand'] = one_piece(fabric['demand'], sizes, source)
        fabric['same_piece'] = source.same_piece
        fabric['quantity'] = sum(fabric['demand'])
    labels = [fabric['label'] for fabric in fabrics]
    repetitions = Counter(labels)
    labels = [f'{label} (B{fabric["material"]+1:02d})' if repetitions[label] > 1 else label for label, fabric in zip(labels, fabrics)]
    material_labels = [_label(entry, source, next(f['orders'] for f in fabrics if f['material'] == i)) for i, (entry, source) in enumerate(materials)]
    repeated = Counter(material_labels)
    material_labels = [f'{label} (B{i+1:02d})' if repeated[label] > 1 else label for i, label in enumerate(material_labels)]
    def write_sheet(sheet, indices):
        """One worksheet for a group of materials: their fabric columns, markers, totals, order check and summary."""
        sheet.set_zoom(85)
        sheet.set_landscape()
        sheet.set_paper(8)
        sheet.fit_to_pages(1, 0)
        sheet.set_margins(0.2, 0.2, 0.25, 0.25)
        sheet.set_default_row(14)
        sheet.hide_gridlines(2)
        local = [number for number, fabric in enumerate(fabrics) if fabric['material'] in indices]
        fabs = [fabrics[number] for number in local]
        names_here = [labels[number] for number in local]
        columns = len(fabs)
        slots = max(12, len(sizes))
        ratio_start, pcs = 5, 5 + slots
        plies_start = pcs + 1
        usage_start = plies_start + columns
        lay_count_col = usage_start + columns * 3
        breakdown_col = lay_count_col + 1
        last_col = breakdown_col
        sheet.set_column(0, 0, 26)
        sheet.set_column(1, 4, 11)
        sheet.set_column(ratio_start, pcs - 1, 5.5)
        sheet.set_column(pcs, pcs, 7)
        sheet.set_column(plies_start, usage_start - 1, 12)
        sheet.set_column(usage_start, lay_count_col, 10)
        sheet.set_column(breakdown_col, breakdown_col, 48)
        model = _joined(order.get('model_id') for order in orders) or request.style_number or ''
        contracts = _joined(order.get('label') for order in orders)
        created = datetime.fromisoformat(job['created_at']).astimezone(timezone(timedelta(hours=5, minutes=30))).replace(tzinfo=None)
        metadata = [('ST:NO', model), ('VA...', model), ('DATE', created),
                    ('COLOUR', _joined(order.get('color_id') for order in orders)), ('PO NO', contracts), ('BUYER', '')]
        for row, (title, value) in enumerate(metadata):
            sheet.write_string(row, 0, title, fmt(bold=True, border=False, align='left'))
            if isinstance(value, datetime):
                sheet.write_datetime(row, 1, value, fmt(border=False, number='m/d/yyyy'))
            elif value:
                sheet.write_string(row, 1, str(value), fmt(border=False, bold=True))
            else:
                sheet.write_blank(row, 1, None, fmt(border=False))
        # The top PO/colour block repeats the demand for each material and colour, as in the reference.
        sheet.write_string(1, 3, 'PO#', fmt(bold=True))
        sheet.write_string(1, 4, 'COLOUR', fmt(bold=True))
        for offset in range(slots):
            if offset < len(sizes):
                sheet.write_string(2, ratio_start + offset, sizes[offset].lstrip('-'), fmt(bold=True))
            else:
                sheet.write_blank(2, ratio_start + offset, None, fmt(bold=True))
        for index in range(columns):
            sheet.write_string(2, plies_start + index, 'ORD/QTY', fmt(bold=True))
        # As on the production sheet: one row per fabric colour, listing all its contracts and their combined sizes.
        top_row = 3
        widest = 11
        for index, fabric in enumerate(fabs):
            contract_list = ' '.join(order.get('label') or '' for order in fabric['orders']).strip()
            widest = max(widest, len(contract_list) + 2)
            sheet.write_string(top_row, 3, contract_list, fmt(bold=True))
            sheet.write_string(top_row, 4, names_here[index], fmt(bold=True))
            for offset, value in enumerate(fabric['demand']):
                if fabric['same_piece'] and not value:
                    sheet.write_blank(top_row, ratio_start + offset, None, fmt())
                else:
                    sheet.write_number(top_row, ratio_start + offset, value, fmt())
            sheet.write_formula(top_row, plies_start + index,
                                f'=SUM({xl_rowcol_to_cell(top_row,ratio_start)}:{xl_rowcol_to_cell(top_row,ratio_start+len(sizes)-1)})',
                                fmt(PLIES_COLORS[index % 4], bold=True), fabric['quantity'])
            top_row += 1
        sheet.set_column(3, 3, widest)
        header = max(7, top_row)
        for col, title in enumerate(['MARKER\nNAME', 'MARKER\nWIDTH', 'MARKER\nLENGTH', 'LAYER\nLENGTH', 'MARKER\nEFF']):
            sheet.merge_range(header, col, header + 2, col, title, fmt(bold=True, wrap=True))
        sheet.merge_range(header, ratio_start, header, pcs - 1, 'MARKER RATIO BREAKDOWN', fmt(bold=True))
        for offset in range(slots):
            sheet.merge_range(header + 1, ratio_start + offset, header + 2, ratio_start + offset,
                              sizes[offset].lstrip('-') if offset < len(sizes) else '',
                              fmt('FFC000' if offset < 6 else '92D050', bold=True))
        sheet.merge_range(header, pcs, header + 2, pcs, 'PCS', fmt(bold=True))
        for index in range(columns):
            color = PLIES_COLORS[index % 4]
            for line, title in enumerate([names_here[index], 'TOTAL', 'PLIES']):
                sheet.write_string(header + line, plies_start + index, title, fmt(color, bold=True, wrap=True))
            start = usage_start + 3 * index
            sheet.merge_range(header, start, header, start + 2, names_here[index], fmt(HEADER_COLORS[index % 4], bold=True))
            for offset, title in enumerate(['CUT\nQTY', 'MARKER\nFABRIC (m)', 'USED\nFABRIC (m)']):
                sheet.merge_range(header + 1, start + offset, header + 2, start + offset, title,
                                  fmt(HEADER_COLORS[index % 4], bold=True, wrap=True))
        sheet.set_row(header, 23)
        sheet.set_row(header + 1, 17)
        sheet.set_row(header + 2, 17)
        for col, title in [(lay_count_col, 'NO. OF\nLAYS'), (breakdown_col, 'PLY BREAKDOWN\n(per lay)')]:
            sheet.merge_range(header, col, header + 2, col, title, fmt(bold=True, wrap=True))
        first_row = header + 3
        sheet.freeze_panes(first_row, ratio_start)
        sheet.repeat_rows(header, header + 2)
        row = first_row
        fabric_totals = [[Decimal(0), Decimal(0)] for _ in fabs]  # cached marker/used fabric (m) per material and colour
        lay_total = 0
        for index in indices:
            entry, source = materials[index]
            mine = [number for number, fabric in enumerate(fabs) if fabric['material'] == index]
            # A full orange separator identifies the material belonging to this marker group.
            for col in range(last_col + 1):
                sheet.write_blank(row, col, None, fmt(SEPARATOR))
            sheet.merge_range(row, 0, row, 4, f'B{index+1:02d} - {material_labels[index]} | {entry.get("placement") or ""}',
                              fmt(SEPARATOR, bold=True, align='left', wrap=True))
            sheet.set_row(row, 26)
            row += 1
            markers = grouped_markers(entry['result']['lays'])
            if fabs[mine[0]]['plies'] is not None:
                markers = order_by_colour(markers, [fabs[number]['plies'] for number in mine])
            verified = nesting_details(request.materials[index], sizes)
            for position in range(max(4, len(markers) + 2)):
                lay = markers[position] if position < len(markers) else None
                for col in range(5):
                    sheet.write_blank(row, col, None, fmt(SEPARATOR if col == 3 else None, number='0.00'))
                row_plies = {}
                dimensions = {}
                if lay:
                    for number in mine:
                        own = fabs[number]['plies']
                        row_plies[number] = lay['plies'] if own is None else own.get(tuple(lay['counts']), 0)
                    dimensions = verified.get(tuple(lay['counts']), {})
                    # A verified marker keeps its own name (for example 361091-3); otherwise first contract + the plan's marker id.
                    sheet.write_string(row, 0, dimensions.get('nesting_label') or f"{orders[0].get('label') or ''}-{lay['marker_id']}",
                                       fmt(align='left', wrap=True))
                    if fabs[mine[0]]['plies'] is None:
                        lays_here = len(lay['lays'])
                        breakdown = '; '.join(f'L{number}: {plies}' for number, plies in lay['lays'])
                        sheet.write_comment(row, plies_start + mine[0],
                                            f'Total across {len(lay["lays"])} lays. Maximum per lay: {entry["max_plies"]}. See the ply breakdown.')
                    else:
                        # Each lay is one colour, so a colour with more plies than the maximum is cut in several lays.
                        parts = [(fabs[number]['colour'] or fabs[number]['label'], row_plies[number]) for number in mine if row_plies[number]]
                        lays_here = sum(-(-plies // entry['max_plies']) for _, plies in parts)
                        breakdown = '; '.join(f'{name}: {plies}' + (f' ({-(-plies // entry["max_plies"])} lays)' if plies > entry['max_plies'] else '')
                                              for name, plies in parts)
                    lay_total += lays_here
                    sheet.set_row(row, max(24, 12 * ((len(breakdown) // 48) + 1)))
                    sheet.write_number(row, lay_count_col, lays_here, fmt(bold=True))
                    sheet.write_string(row, breakdown_col, breakdown, fmt(align='left', wrap=True))
                    for col, key, factor in [(1, 'width_cm', 1), (2, 'length_m', 100), (4, 'efficiency_percent', 1)]:
                        if dimensions.get(key) is not None:
                            sheet.write_number(row, col, float(Decimal(dimensions[key]) * factor), fmt(number='0.00'))
                    # Layer length = marker length + the allowance; blank until a marker length exists.
                    marker_length = dimensions.get('length_m')
                    if marker_length:
                        length_cm = Decimal(marker_length) * 100
                        for number in mine:
                            fabric_totals[number][0] += length_cm * row_plies[number] / 100
                            fabric_totals[number][1] += (length_cm + LAYER_ALLOWANCE_CM) * row_plies[number] / 100
                    sheet.write_formula(row, 3,
                                        f'=IF(ISNUMBER({xl_rowcol_to_cell(row,2)}),{xl_rowcol_to_cell(row,2)}+{LAYER_ALLOWANCE_CM},"")',
                                        fmt(SEPARATOR, number='0.00'),
                                        float(Decimal(marker_length) * 100 + LAYER_ALLOWANCE_CM) if marker_length is not None else '')
                else:
                    sheet.write_blank(row, lay_count_col, None, fmt())
                    sheet.write_blank(row, breakdown_col, None, fmt())
                for offset in range(slots):
                    if lay and offset < len(sizes):
                        sheet.write_number(row, ratio_start + offset, lay['counts'][offset], fmt(number='0;-0;;@'))
                    else:
                        sheet.write_blank(row, ratio_start + offset, None, fmt())
                sheet.write_formula(row, pcs, f'=SUM({xl_rowcol_to_cell(row,ratio_start)}:{xl_rowcol_to_cell(row,pcs-1)})',
                                    fmt(SEPARATOR, bold=True), sum(lay['counts']) if lay else 0)
                for number in range(columns):
                    ply_col = plies_start + number
                    own_plies = row_plies.get(number, 0) if lay else 0
                    if own_plies:
                        sheet.write_number(row, ply_col, own_plies, fmt(PLIES_COLORS[number % 4], bold=True))
                    else:
                        sheet.write_blank(row, ply_col, None, fmt(PLIES_COLORS[number % 4]))
                    usage = usage_start + 3 * number
                    sheet.write_formula(row, usage, f'={xl_rowcol_to_cell(row,pcs)}*{xl_rowcol_to_cell(row,ply_col)}',
                                        fmt(USAGE_COLORS[number % 4]), sum(lay['counts']) * own_plies if own_plies else 0)
                    for offset, length_col in [(1, 2), (2, 3)]:
                        length, plies = xl_rowcol_to_cell(row, length_col), xl_rowcol_to_cell(row, ply_col)
                        sheet.write_formula(row, usage + offset,
                                            f'=IF(AND(ISNUMBER({length}),ISNUMBER({plies})),{length}*{plies}/100,"")',
                                            fmt(USAGE_COLORS[number % 4], number='0.00'),
                                            float((Decimal(dimensions['length_m']) * 100 + (LAYER_ALLOWANCE_CM if offset == 2 else 0)) * own_plies / 100)
                                            if own_plies and dimensions.get('length_m') else '')
                row += 1
        total_row = row
        for col in range(last_col + 1):
            sheet.write_blank(row, col, None, fmt('C0C0C0' if col <= pcs else None))
        sheet.merge_range(row, 0, row, 4, 'TOTAL CUT', fmt('C0C0C0', bold=True, align='left'))
        for index in range(columns):
            for offset in range(3):
                col = usage_start + index * 3 + offset
                region = f'{xl_rowcol_to_cell(first_row,col)}:{xl_rowcol_to_cell(total_row-1,col)}'
                formula = f'=SUM({region})' if offset == 0 else f'=IF(COUNT({region})=0,"",SUM({region}))'
                cached = fabs[index]['quantity'] if offset == 0 else (float(fabric_totals[index][offset - 1]) if fabric_totals[index][offset - 1] else '')
                sheet.write_formula(row, col, formula, fmt(USAGE_COLORS[index % 4], bold=True, number='0' if offset == 0 else '0.00'),
                                    cached)
        sheet.write_formula(row, lay_count_col,
                            f'=SUM({xl_rowcol_to_cell(first_row,lay_count_col)}:{xl_rowcol_to_cell(total_row-1,lay_count_col)})',
                            fmt(bold=True), lay_total)
        row += 2
        sheet.merge_range(row, 0, row, last_col, 'REMAINING QTY / EXACT ORDER CHECK', fmt(bold=True, border=False, align='left'))
        row += 1
        for index in range(columns):
            color = 'FCD5B4' if index % 4 == 2 else 'DCE6F1'
            sheet.write_string(row, 4, names_here[index], fmt(color, bold=True))
            ply = xl_col_to_name(plies_start + index)
            for offset, quantity in enumerate(fabs[index]['demand']):
                count_col = xl_col_to_name(ratio_start + offset)
                formula = f'={quantity}-SUMPRODUCT({count_col}{first_row+1}:{count_col}{total_row},${ply}${first_row+1}:${ply}${total_row})'
                sheet.write_formula(row, ratio_start + offset, formula, fmt(color, bold=True), 0)
            row += 1
        # Per-material summary (green band): totals from the TOTAL CUT row and the two consumptions.
        green = '00B050'
        summary_titles = ['CUT QTY', 'MARKER FABRIC (m)', 'USED FABRIC (m)', 'MARKER CONSUMPTION', 'USED CONSUMPTION']
        for col in range(last_col + 1):
            sheet.write_blank(row, col, None, fmt(green))
        sheet.merge_range(row, 0, row, 4, 'SUMMARY BY MATERIAL', fmt(green, bold=True, align='left'))
        for position, title in enumerate(summary_titles):
            start = ratio_start + 2 * position
            sheet.merge_range(row, start, row, start + 1, title, fmt(green, bold=True, wrap=True))
        sheet.set_row(row, 24)
        row += 1
        for index, fabric in enumerate(fabs):
            entry, source = materials[fabric['material']]
            cut, marker_fabric, used_fabric = (xl_rowcol_to_cell(total_row, usage_start + 3 * index + k) for k in range(3))
            cached_cut = fabric['quantity']
            cached = [cached_cut, float(fabric_totals[index][0]) or '', float(fabric_totals[index][1]) or '']
            cached += [float(fabric_totals[index][k] / cached_cut) if fabric_totals[index][k] and cached_cut else '' for k in (0, 1)]
            formulas = [f'={cut}', f'={marker_fabric}', f'={used_fabric}',
                        f'=IF(AND(ISNUMBER({marker_fabric}),N({cut})>0),{marker_fabric}/{cut},"")',
                        f'=IF(AND(ISNUMBER({used_fabric}),N({cut})>0),{used_fabric}/{cut},"")']
            for col in range(last_col + 1):
                sheet.write_blank(row, col, None, fmt(green))
            sheet.merge_range(row, 0, row, 1, names_here[index], fmt('FFFF00', bold=True))
            sheet.merge_range(row, 2, row, 4, source.get('placement_type') or entry.get('placement') or '',
                              fmt(green, bold=True, align='left', wrap=True))
            for position, formula in enumerate(formulas):
                start = ratio_start + 2 * position
                number = '0' if position == 0 else '0.00' if position < 3 else '0.0000'
                sheet.merge_range(row, start, row, start + 1, '', fmt(green, bold=True, number=number))
                sheet.write_formula(row, start, formula, fmt(green, bold=True, number=number), cached[position])
            row += 1
        for col in range(last_col + 1):
            sheet.write_blank(row, col, None, fmt(green, border=False))
        for start, title in [(0, 'PREPARED BY'), (2, 'CHECKED BY'), (ratio_start, 'APPROVED BY')]:
            end = {0: 1, 2: 4, ratio_start: ratio_start + 5}[start]
            sheet.merge_range(row, start, row, end, f'........................  {title}', fmt(green, bold=True, border=False))
        sheet.print_area(0, 0, row, last_col)
    # Materials with the same sheet label share one worksheet (like the separate sheets of the production workbook);
    # materials without a label share the first worksheet, named 'Marker plan'.
    groups = {}
    for index, source in enumerate(request.materials):
        groups.setdefault(source.sheet or 'Marker plan', []).append(index)
    for name, indices in groups.items():
        write_sheet(workbook.add_worksheet(name), indices)
    workbook.close()
    return buffer.getvalue()
