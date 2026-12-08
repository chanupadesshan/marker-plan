"""The Excel has one column per material and colour; plies are divided between the colours without changing the saved plan."""
from io import BytesIO
import openpyxl
from test_marker_plan import client, body


def marker(label, size):
    return {'label': label, 'length_m': '2.5', 'width_cm': '150', 'efficiency_percent': '85', 'verified': True,
            'size_rows': [{'size': size, 'quantity': 1}]}


def material(markers, **changes):
    value = {'material_code': 'R1832', 'consumption': '0.5', 'unit': 'm', 'max_plies': 40, 'nesting_markers': markers,
             'colorways': [{'code': '4298', 'material_color_code': '4209'}, {'code': '8600', 'material_color_code': '8600'}]}
    value.update(changes)
    return value


def sheet_for(client, payload):
    created = client.post('/api/marker-plans', json=payload).json()
    response = client.get(f"/api/marker-plans/{created['id']}/excel")
    assert response.status_code == 200, response.text
    return openpyxl.load_workbook(BytesIO(response.content), data_only=True).active


def fabric_columns(sheet):
    header = next(row for row in range(1, 60) if str(sheet.cell(row, 1).value or '').startswith('MARKER'))
    return header, {sheet.cell(header, col).value: col for col in range(1, sheet.max_column + 1)
                    if sheet.cell(header + 1, col).value == 'TOTAL'}


def orders(a, b):
    return [{'label': '1001', 'color_id': '4298', 'size_rows': a}, {'label': '1002', 'color_id': '8600', 'size_rows': b}]


def test_each_material_and_colour_gets_its_own_column_with_its_own_plies(client):
    payload = body(orders=orders([{'size': 'S', 'quantity': '20'}], [{'size': 'M', 'quantity': '30'}]),
                   materials=[material([marker('mS', 'S'), marker('mM', 'M')])])
    sheet = sheet_for(client, payload)
    header, columns = fabric_columns(sheet)
    assert sorted(columns) == ['1832-4209', '1832-8600']
    marker_rows = [row for row in range(header + 3, sheet.max_row + 1) if sheet.cell(row, 1).value in ('mS', 'mM')]
    # Verified markers keep their own names, and the layer length is the marker length + 1 cm.
    assert sorted(sheet.cell(row, 1).value for row in marker_rows) == ['mM', 'mS']
    assert all(sheet.cell(row, 4).value == sheet.cell(row, 3).value + 1 == 251.0 for row in marker_rows)
    # The S marker is cut only in 4209 (20 plies) and the M marker only in 8600 (30 plies).
    by_plies = {(sheet.cell(row, columns['1832-4209']).value, sheet.cell(row, columns['1832-8600']).value)
                for row in marker_rows}
    assert by_plies == {(20, None), (None, 30)}
    # The top block lists each contract against its own colour column.
    top = {(sheet.cell(row, 4).value, sheet.cell(row, 5).value) for row in range(4, header) if sheet.cell(row, 4).value}
    assert top == {('1001', '1832-4209'), ('1002', '1832-8600')}


def test_material_keeps_one_combined_column_when_plies_cannot_be_divided(client):
    both = {'label': 'both', 'length_m': '2.5', 'width_cm': '150', 'efficiency_percent': '85', 'verified': True,
            'size_rows': [{'size': 'S', 'quantity': 1}, {'size': 'M', 'quantity': 1}]}
    payload = body(orders=orders([{'size': 'S', 'quantity': '30'}], [{'size': 'M', 'quantity': '30'}]), materials=[material([both])])
    sheet = sheet_for(client, payload)
    _, columns = fabric_columns(sheet)
    assert len(columns) == 1 and '1832-4209' in next(iter(columns))


def test_single_colour_materials_keep_their_single_column(client):
    same = [dict(o, color_id='4298') for o in orders([{'size': 'S', 'quantity': '20'}], [{'size': 'M', 'quantity': '30'}])]
    sheet = sheet_for(client, body(orders=same, materials=[material([marker('mS', 'S'), marker('mM', 'M')])]))
    _, columns = fabric_columns(sheet)
    assert list(columns) == ['1832-4209']


def test_unverified_markers_are_named_after_the_first_contract(client):
    payload = body(orders=[{'label': '4001', 'size_rows': [{'size': 'S', 'quantity': '400'}]},
                           {'label': '4002', 'size_rows': [{'size': 'S', 'quantity': '200'}]}],
                   materials=[{'material_code': 'R1', 'consumption': '2', 'max_plies': 120}])
    sheet = sheet_for(client, payload)
    names = [sheet.cell(row, 1).value for row in range(1, sheet.max_row + 1) if '-B01-M' in str(sheet.cell(row, 1).value or '')]
    assert names and all(name.startswith('4001-B01-M') for name in names)


def not_used_material(code, used, unused):
    """A material the BOM uses for the first Color ID and marks NOT USED for the second."""
    ways = [{'code': used, 'material_color_code': '4209'}, {'code': unused, 'material_color_name': 'NOT USED'}]
    return {'material_code': code, 'consumption': '0.5', 'unit': 'm', 'max_plies': 40, 'colorways': ways}


def test_a_material_is_planned_only_on_the_contracts_it_is_used_on(client):
    two = orders([{'size': 'S', 'quantity': '20'}], [{'size': 'M', 'quantity': '30'}])
    payload = body(orders=two, materials=[not_used_material('R1845', '4298', '8600'), not_used_material('R1800', '8600', '4298')])
    created = client.post('/api/marker-plans', json=payload).json()
    job = client.get(f"/api/marker-plans/{created['id']}").json()
    first, second = job['materials']
    assert first['contracts'] == ['1001'] and first['quantities'] == [20, 0]
    assert second['contracts'] == ['1002'] and second['quantities'] == [0, 30]
    assert job['summary']['complete'] and first['result']['status'] in ('OPTIMAL', 'FEASIBLE')
    # Each material makes exactly its own contracts' pieces.
    assert [row['required'] for row in first['result']['production']] == [20, 0]
    assert [row['required'] for row in second['result']['production']] == [0, 30]
    # The Excel lists each contract only against the material that uses it, with an exact order check.
    response = client.get(f"/api/marker-plans/{created['id']}/excel")
    assert response.status_code == 200, response.text
    sheet = openpyxl.load_workbook(BytesIO(response.content), data_only=True).active
    header, columns = fabric_columns(sheet)
    top = {(sheet.cell(row, 4).value, sheet.cell(row, 5).value) for row in range(4, header) if sheet.cell(row, 4).value}
    assert top == {('1001', '1845-4209'), ('1002', '1800-4209')}


def test_a_material_not_used_on_any_selected_contract_is_reported(client):
    payload = body(orders=[orders([{'size': 'S', 'quantity': '20'}], [{'size': 'M', 'quantity': '30'}])[0]],
                   materials=[not_used_material('R1800', '8600', '4298')])
    created = client.post('/api/marker-plans', json=payload).json()
    job = client.get(f"/api/marker-plans/{created['id']}").json()
    result = job['materials'][0]['result']
    assert result['status'] == 'INVALID_INPUT' and 'NOT USED' in result['message']


def test_materials_with_a_sheet_label_get_their_own_worksheet(client):
    one = [{'label': '1001', 'color_id': '4298', 'size_rows': [{'size': 'S', 'quantity': '20'}]}]
    shell = {'material_code': 'R1', 'consumption': '0.5', 'unit': 'm', 'max_plies': 40, 'sheet': 'SH'}
    lining = {'material_code': 'R2', 'consumption': '0.2', 'unit': 'm', 'max_plies': 40, 'sheet': 'LINING'}
    other = {'material_code': 'R3', 'consumption': '0.3', 'unit': 'm', 'max_plies': 40, 'sheet': 'SH'}
    created = client.post('/api/marker-plans', json=body(orders=one, materials=[shell, lining, other])).json()
    response = client.get(f"/api/marker-plans/{created['id']}/excel")
    assert response.status_code == 200, response.text
    book = openpyxl.load_workbook(BytesIO(response.content), data_only=True)
    assert book.sheetnames == ['SH', 'LINING']
    assert [len(fabric_columns(book[name])[1]) for name in book.sheetnames] == [2, 1]


def test_a_sheet_label_with_characters_excel_rejects_is_refused(client):
    one = [{'label': '1001', 'size_rows': [{'size': 'S', 'quantity': '20'}]}]
    bad = {'material_code': 'R1', 'consumption': '0.5', 'unit': 'm', 'max_plies': 40, 'sheet': 'A/B'}
    assert client.post('/api/marker-plans', json=body(orders=one, materials=[bad])).status_code == 422


def test_a_material_can_be_limited_to_the_contracts_it_lists(client):
    two = orders([{'size': 'S', 'quantity': '20'}], [{'size': 'M', 'quantity': '30'}])
    limited = {'material_code': 'R7902', 'consumption': '0.2', 'unit': 'm', 'max_plies': 40, 'contracts': ['1002']}
    everywhere = {'material_code': 'R1832', 'consumption': '0.5', 'unit': 'm', 'max_plies': 40}
    created = client.post('/api/marker-plans', json=body(orders=two, materials=[everywhere, limited])).json()
    job = client.get(f"/api/marker-plans/{created['id']}").json()
    assert [m['contracts'] for m in job['materials']] == [['1001', '1002'], ['1002']]
    assert [m['quantities'] for m in job['materials']] == [[20, 30], [0, 30]]
    assert job['summary']['complete']


def test_markers_are_listed_colour_by_colour(client):
    first = [{'size': 'S', 'quantity': '20'}, {'size': 'L', 'quantity': '10'}]
    second = [{'size': 'M', 'quantity': '30'}, {'size': 'XL', 'quantity': '10'}]
    markers = [marker('mS', 'S'), marker('mL', 'L'), marker('mM', 'M'), marker('mXL', 'XL')]
    sheet = sheet_for(client, body(orders=orders(first, second), materials=[material(markers)]))
    header, columns = fabric_columns(sheet)
    one, two = columns['1832-4209'], columns['1832-8600']
    rows = [row for row in range(header + 3, sheet.max_row + 1) if sheet.cell(row, 1).value in ('mS', 'mL', 'mM', 'mXL')]
    colour_of = ['4209' if sheet.cell(row, one).value else '8600' for row in rows]
    # Every marker of the first colour comes before the markers of the second, most plies first.
    assert colour_of == ['4209', '4209', '8600', '8600']
    assert [sheet.cell(row, one).value for row in rows[:2]] == [20, 10]
    assert [sheet.cell(row, two).value for row in rows[2:]] == [30, 10]


def test_a_two_colour_material_without_real_markers_is_planned_colour_by_colour(client):
    first = [{'size': 'S', 'quantity': '400'}, {'size': 'M', 'quantity': '200'}]
    second = [{'size': 'S', 'quantity': '200'}, {'size': 'L', 'quantity': '100'}]
    payload = body(orders=orders(first, second), materials=[material([])])
    created = client.post('/api/marker-plans', json=payload).json()
    job = client.get(f"/api/marker-plans/{created['id']}").json()
    result = job['materials'][0]['result']
    assert result['status'] == 'FEASIBLE' and result['validated'] and 'colour by colour' in result['message']
    # The combined plan still makes exactly the ordered pieces of every size.
    assert [row['difference'] for row in result['production']] == [0, 0, 0]
    sheet = sheet_for(client, payload)
    header, columns = fabric_columns(sheet)
    assert sorted(columns) == ['1832-4209', '1832-8600']
    one, two = columns['1832-4209'], columns['1832-8600']
    marker_rows = [row for row in range(header + 3, sheet.max_row + 1) if '-B01-M' in str(sheet.cell(row, 1).value or '')]
    totals = {'S': 0, 'M': 0, 'L': 0}
    for row in marker_rows:
        for size, col in zip(('S', 'M', 'L'), range(6, 9)):
            totals[size] += (sheet.cell(row, col).value or 0) * ((sheet.cell(row, one).value or 0) + (sheet.cell(row, two).value or 0))
    assert totals == {'S': 600, 'M': 200, 'L': 100}


def test_colourways_from_other_bom_pages_are_added_to_a_picked_row():
    from app.marker_plan import PlanMaterial, with_all_colorways
    picked = PlanMaterial(material_code='R7902', placement='Waist', consumption='0.16', max_plies=100,
                          colorways=[{'code': '8600', 'material_color_code': '9900'}])
    extraction = {'page_tables': [
        {'materials': [{'material_code': 'R7902', 'placement': 'Waist', 'colorways': [{'code': '4298', 'material_color_code': '9900'}]}]},
        {'materials': [{'material_code': 'R7902', 'placement': 'Waist', 'colorways': [{'code': '8600', 'material_color_code': 'OTHER'}]},
                       {'material_code': 'R7902', 'placement': 'Hem', 'colorways': [{'code': '1111', 'material_color_code': '1'}]}]}]}
    [completed] = with_all_colorways([picked], extraction)
    # The missing colourway is added; the picked row's own value stays and another placement is ignored.
    assert [(way.code, way.material_color_code) for way in completed.colorways] == [('8600', '9900'), ('4298', '9900')]


def test_the_plan_response_divides_plies_by_colour_for_the_screen(client):
    payload = body(orders=orders([{'size': 'S', 'quantity': '20'}], [{'size': 'M', 'quantity': '30'}]),
                   materials=[material([marker('mS', 'S'), marker('mM', 'M')])])
    created = client.post('/api/marker-plans', json=payload).json()
    entry = client.get(f"/api/marker-plans/{created['id']}").json()['materials'][0]
    sizes = {row['id']: row['counts'] for row in entry['result']['markers']}
    cut = {colour['label']: (colour['contracts'], sorted((sizes[name], plies) for name, plies in colour['plies'].items()))
           for colour in entry['colour_plies']}
    assert cut == {'1832-4209': (['1001'], [([1, 0], 20)]), '1832-8600': (['1002'], [([0, 1], 30)])}
    assert entry['colour_split_missing'] is False


def test_a_single_colour_material_has_no_colour_table(client):
    payload = body(orders=[{'label': '1001', 'color_id': '4298', 'size_rows': [{'size': 'S', 'quantity': '20'}]}],
                   materials=[material([marker('mS', 'S')])])
    created = client.post('/api/marker-plans', json=payload).json()
    entry = client.get(f"/api/marker-plans/{created['id']}").json()['materials'][0]
    assert entry['colour_plies'] is None and entry['colour_split_missing'] is False


def test_the_top_table_has_one_row_per_colour_with_sizes_in_sheet_order(client):
    rows = [{'size': '-C150', 'quantity': '10'}, {'size': '-D92', 'quantity': '10'}, {'size': '-C44', 'quantity': '10'}]
    payload = body(orders=[{'label': '1001', 'color_id': '4298', 'size_rows': rows},
                           {'label': '1002', 'color_id': '4298', 'size_rows': rows}],
                   materials=[material([marker(size, size) for size in ('-C150', '-D92', '-C44')])])
    sheet = sheet_for(client, payload)
    header, columns = fabric_columns(sheet)
    top = [(sheet.cell(row, 4).value, [sheet.cell(row, col).value for col in (6, 7, 8)])
           for row in range(4, header) if sheet.cell(row, 4).value]
    assert top == [('1001 1002', [20, 20, 20])]
    assert [sheet.cell(3, col).value for col in (6, 7, 8)] == ['C44', 'D92', 'C150']


def test_a_same_piece_material_is_cut_as_one_size_under_the_biggest_size(client):
    rows = [{'size': '-C44', 'quantity': '30'}, {'size': '-C50', 'quantity': '70'}]
    payload = body(orders=[{'label': '1001', 'color_id': '4298', 'size_rows': rows},
                           {'label': '1002', 'color_id': '4298', 'size_rows': rows}],
                   materials=[{'material_code': 'R1948', 'consumption': '0.5', 'unit': 'm', 'max_plies': 50, 'same_piece': True}])
    created = client.post('/api/marker-plans', json=payload).json()
    job = client.get(f"/api/marker-plans/{created['id']}").json()
    entry = job['materials'][0]
    assert (entry['same_piece'], entry['piece_size'], entry['quantities']) == (True, '-C50', [0, 200])
    assert entry['result']['marker_count'] == 1
    assert [(row['size'], row['produced']) for row in entry['result']['production']] == [('-C44', 0), ('-C50', 200)]
    sheet = sheet_for(client, payload)
    header, _ = fabric_columns(sheet)
    top = [[sheet.cell(row, col).value for col in (4, 6, 7)] for row in range(4, header) if sheet.cell(row, 4).value]
    assert top == [['1001 1002', None, 200]]
