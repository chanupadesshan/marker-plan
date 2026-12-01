import { bomTables, validateBomDraft } from './bom-editor.js';
import { materialCategory } from './marker-materials.js';
import { poSizeTotal, validatePoDraft } from './po-editor.js';

// These order warnings repeat what validatePoDraft reports as a problem, so they are not listed twice.
const TOTAL_WARNINGS = ['Quantity validation incomplete:', 'Size quantity sum differs'];
// These Tech Pack warnings repeat what validateBomDraft reports as a problem.
const BOM_FIELD_WARNING = /^Page \d+: missing (?:or nonnumeric quantity|unit) for /;
const PO_FIX_REASONS = { orders: 'No contracts', contract_number: 'Missing contract no.', size_rows: 'No sizes', size: 'Missing size', quantity: 'Invalid size quantity', total_quantity: 'Total does not match' };
const BOM_FIX_REASONS = { materials: 'No materials', material_code: 'Missing material code', quantity: 'Missing quantity', unit: 'Missing unit' };

/** Purpose: Find the page a note is about. Input: text such as 'Page 4: unclear'. Output: the page number, or null. */
const notePage = text => Number(/^Page (\d+)/.exec(text)?.[1]) || null;

/** Purpose: Remove repeated notes. Input: issues. Output: the issues, keeping the first with each id. */
const uniqueIssues = issues => [...new Map(issues.map(issue => [issue.id, issue])).values()];

/** Purpose: Name the kind of an extraction note for the summary. Input: the note's text. Output: a short label. */
export function noteReason(text) {
  if (/Tech Pack reference differs/i.test(text)) return 'Tech Pack ID differs';
  if (/business-reference/i.test(text)) return 'Reference to review';
  if (/appears in \d+ distinct/i.test(text)) return 'Repeated material';
  if (/^(?:Page \d+: )?Placement/i.test(text)) return 'Placement';
  if (/empty|incomplete|illegible/i.test(text)) return 'Missing fields';
  if (/colou?r/i.test(text)) return 'Colour details';
  return 'Other notes';
}

/** Purpose: Count issues by kind. Input: issues. Output: [[reason, count], ...], most common first. */
export function reasonCounts(issues) {
  const counts = new Map();
  for (const issue of issues) counts.set(issue.reason, (counts.get(issue.reason) || 0) + 1);
  return [...counts].sort((a, b) => b[1] - a[1]);
}

/** Purpose: List the different values of a field. Input: values. Output: text such as '1459, 1460', or '—'. */
const distinct = values => [...new Set(values.filter(Boolean))].join(', ') || '—';

/**
 * Purpose: Add up the pieces of every contract.
 * Input: orders. Output: the total as text, or '—' when any contract's sizes cannot be added up.
 */
function totalPieces(orders) {
  const sums = orders.map(poSizeTotal);
  if (!sums.length || sums.some(sum => sum === null)) return '—';
  return sums.reduce((total, sum) => total + BigInt(sum), 0n).toLocaleString('en-US');
}

/**
 * Purpose: Build the review table of a purchase order: one row per contract, the skipped pages, a summary, and what must be fixed or confirmed.
 * Input: current - the PO from the server.
 * Output: { kind, groups, rows, pages, issues, summary }. pages are the skipped pages. A 'problem' blocks approval until it is fixed;
 * a 'check' is a note to look at. An issue with a rowId belongs to that row; any other applies to the whole document.
 */
export function buildPoReview(current) {
  const extraction = current.extraction || {};
  const orders = extraction.orders || [];
  const skipped = current.skipped_pages || [];
  const skippedNumbers = new Set(skipped.map(item => item.page));
  const read = extraction.page_results ? new Set(extraction.page_results.map(page => page.page_number)) : null;
  const rows = orders.map((order, index) => ({ id: `order-${index}`, order, pages: order.source_pages || [] }));
  const rowOnPage = page => rows.find(row => row.pages.includes(page))?.id;
  const rowForContract = number => rows.find(row => String(row.order.contract_number) === number)?.id;
  const pages = skipped.map(item => {
    const ids = [item.model_id && `Model ID ${item.model_id}`, item.quality_id && `Quality ID ${item.quality_id}`].filter(Boolean).join(', ');
    return { page: item.page, state: 'skipped', hasIds: Boolean(ids), label: `Page ${item.page}${item.contract_number ? ` · contract ${item.contract_number}` : ''} — ${ids || 'IDs not read'}` };
  });

  const issues = [];
  for (const [key, message] of Object.entries(validatePoDraft({ orders }))) {
    const index = Number(key.split('.')[0]);
    const order = orders[index];
    issues.push({ id: `problem:${key}:${message}`, level: 'problem', reason: PO_FIX_REASONS[key.split('.').pop()] || 'Invalid value', short: key.endsWith('total_quantity') ? message : undefined, rowId: order ? rows[index].id : null,
      page: order?.source_pages?.[0] ?? null, title: order ? `Contract ${order.contract_number || 'not read'}` : 'Purchase order', detail: message });
  }
  for (const text of current.id_mismatches || []) {
    issues.push({ id: `problem:${text}`, level: 'problem', reason: 'ID mismatch', rowId: null, page: null, title: 'Does not match its Tech Pack', detail: text.replace(/^ID mismatch: /, '') });
  }
  for (let page = 1; page <= (current.page_count || 0); page += 1) {
    if (skippedNumbers.has(page)) continue;
    if (read && !read.has(page)) issues.push({ id: `problem:unread:${page}`, level: 'problem', reason: 'Page not read', rowId: null, page, title: `Page ${page}`, detail: 'This page was not read. Retry the extraction.' });
    else if (!rowOnPage(page)) issues.push({ id: `check:empty:${page}`, level: 'check', reason: 'Page with no contract', rowId: null, page, title: `Page ${page}`, detail: 'No contract was found. Check that this page has none.' });
  }
  if (current.id_check === 'no_design') {
    issues.push({ id: 'check:no_design', level: 'check', reason: 'No Quality ID', rowId: null, page: null, title: 'No Quality ID on this purchase order',
      detail: "The Model ID matches the Tech Pack's style number, but there is no Quality ID to check. Compare it with the Tech Pack's Quality IDs." });
  }
  orders.forEach((order, index) => {
    for (const text of order.warnings || []) {
      if (TOTAL_WARNINGS.some(prefix => text.startsWith(prefix))) continue;
      issues.push({ id: `check:${order.contract_number}:${text}`, level: 'check', reason: noteReason(text), rowId: rows[index].id, page: order.source_pages?.[0] ?? notePage(text),
        title: `Contract ${order.contract_number || 'not read'}`, detail: text });
    }
  });
  for (const text of extraction.warnings || []) {
    if (text.startsWith('ID mismatch: ') || /^Page \d+ skipped/.test(text) || TOTAL_WARNINGS.some(prefix => text.includes(prefix))) continue;
    const page = notePage(text);
    const contract = /^Contract ([^:]+):\s*/.exec(text);
    const rowId = (contract && rowForContract(contract[1])) || (page ? rowOnPage(page) ?? null : null);
    const owner = rows.find(row => row.id === rowId)?.order;
    issues.push({ id: `check:${text}`, level: 'check', reason: noteReason(text), rowId, page: page ?? owner?.source_pages?.[0] ?? null, title: owner ? `Contract ${owner.contract_number || 'not read'}` : page ? `Page ${page}` : 'Extraction note',
      detail: rowId ? text.replace(/^(?:Contract [^:]+|Page \d+):\s*/, '') : text });
  }
  const summary = { rowLabel: orders.length === 1 ? 'contract' : 'contracts',
    rowDetail: [`${totalPieces(orders)} pieces`, `${orders.reduce((sum, order) => sum + (order.size_rows?.length || 0), 0)} size rows`],
    pageCount: current.page_count || 0,
    facts: [['Pages read', `${(current.page_count || 0) - skipped.length} of ${current.page_count ?? '—'}`], ['Model ID', distinct(orders.map(order => order.model_id))],
      ['Quality ID', distinct(orders.map(order => order.quality_id))], ['Tech Pack ID', distinct(orders.map(order => order.tech_pack_reference))],
      ['Colors', new Set(orders.map(order => order.color_id).filter(Boolean)).size]] };
  return { kind: 'po', groups: [{ key: 'orders', title: null, label: 'Contracts', rows }], rows, pages, issues: uniqueIssues(issues), summary };
}

/**
 * Purpose: Build the review table of a Tech Pack: one row per material, grouped into Wovens and Knits, with a summary.
 * Input: current - the Tech Pack from the server.
 * Output: { kind, groups, rows, pages, issues, summary }, as buildPoReview. A Tech Pack has no skipped pages.
 */
export function buildTechPackReview(current) {
  const extraction = current.extraction || {};
  const tables = bomTables(extraction);
  const rows = tables.flatMap((table, tableIndex) => (table.materials || []).map((material, rowIndex) => ({ id: `material-${tableIndex}-${rowIndex}`, material,
    tableIndex, rowIndex, pages: [table.page_number ?? material.source_pages?.[0]].filter(Boolean) })));
  const rowAt = (tableIndex, rowIndex) => rows.find(row => row.tableIndex === tableIndex && row.rowIndex === rowIndex);
  const name = row => `Material ${row.material.material_code || `row ${row.rowIndex + 1}`}`;
  const namesCode = (text, code) => Boolean(code) && new RegExp(`(^|[^A-Za-z0-9])${code.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}($|[^A-Za-z0-9])`).test(text);
  const issues = [];
  for (const [key, message] of Object.entries(validateBomDraft(extraction))) {
    const [tableIndex, rowIndex] = key.split('.').map(Number);
    const row = rowAt(tableIndex, rowIndex);
    issues.push({ id: `problem:${key}:${message}`, level: 'problem', reason: BOM_FIX_REASONS[key.split('.').pop()] || 'Invalid value', short: BOM_FIX_REASONS[key.split('.').pop()], rowId: row?.id ?? null,
      page: row?.pages[0] ?? null, title: row ? name(row) : 'Bill of materials', detail: message });
  }
  if (!extraction.style_number) issues.push({ id: 'check:style', level: 'check', reason: 'No style number', rowId: null, page: null, title: 'Style number', detail: 'No style number was read.' });
  if (extraction.page_tables?.length) for (const page of current.selected_pages || []) {
    if (!rows.some(row => row.pages.includes(page))) issues.push({ id: `check:empty:${page}`, level: 'check', reason: 'BOM page with no rows', rowId: null, page, title: `Page ${page}`, detail: 'No material was found on this BOM page.' });
  }
  for (const row of rows) if (!row.material.colorways?.length) {
    issues.push({ id: `check:colours:${row.id}`, level: 'check', reason: 'No colours', rowId: row.id, page: row.pages[0] ?? null, title: name(row), detail: 'No colours were read for this row.' });
  }
  for (const text of extraction.warnings || []) {
    if (BOM_FIELD_WARNING.test(text)) continue;
    const page = notePage(text);
    const row = rows.find(entry => (!page || entry.pages.includes(page)) && namesCode(text, entry.material.material_code));
    issues.push({ id: `check:${text}`, level: 'check', reason: noteReason(text), rowId: row?.id ?? null, page: row?.pages[0] ?? page, title: row ? name(row) : page ? `Page ${page}` : 'Extraction note',
      detail: row ? text.replace(/^Page \d+:\s*/, '') : text });
  }
  const section = (key, title, label) => ({ key, title, label, rows: rows.filter(row => materialCategory(row.material) === key) });
  const groups = [section('wovens', 'Wovens BOM', 'Wovens table'), section('knits', 'Knits BOM', 'Knits table')].filter(group => group.rows.length);
  const bomPages = new Set([...(current.selected_pages || []), ...rows.flatMap(row => row.pages)]);
  const colours = new Set(rows.flatMap(row => (row.material.colorways || []).map(variant => variant.code).filter(Boolean)));
  const designs = extraction.design_numbers?.length ? extraction.design_numbers : [extraction.design_number];
  const summary = { rowLabel: rows.length === 1 ? 'material' : 'materials',
    rowDetail: groups.map(group => `${group.rows.length} ${group.key === 'knits' ? 'Knits' : 'Wovens'}`),
    pageTile: { label: 'BOM pages', value: bomPages.size, detail: `of ${current.page_count ?? '—'} PDF pages` },
    facts: [['Style', extraction.style_number || '—'], ['Quality ID', distinct(designs)], ['Tech Pack ID', extraction.tech_pack_number || '—'],
      ['Unique materials', new Set(rows.map(row => row.material.material_code).filter(Boolean)).size], ['Colourways', colours.size]] };
  return { kind: 'techpack', groups, rows, pages: [], issues: uniqueIssues(issues), summary };
}
