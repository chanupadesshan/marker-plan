import assert from 'node:assert/strict';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';
import { buildPoReview, buildTechPackReview, reasonCounts } from '../src/verification.js';

const order = { contract_number: '100', model_id: '1530', quality_id: '1371', color_id: '9', total_quantity: '30',
  size_rows: [{ size: 'S', quantity: '10' }, { size: 'M', quantity: '20' }], source_pages: [1], warnings: [] };
const po = (extra = {}) => ({ id: 'p1', filename: 'po.pdf', status: 'needs_review', page_count: 2, approval_ready: true, id_check: 'match',
  extraction: { orders: [order], page_results: [{ page_number: 1, result: { page_kind: 'purchase_order' } }], warnings: [] },
  skipped_pages: [{ page: 2, model_id: '1655', quality_id: null, contract_number: '200' }], ...extra });
const material = { material_code: 'R1', quantity: '1.2', unit: 'm', colorways: [{ code: '10' }] };
const techPack = (extra = {}) => ({ id: 't1', status: 'needs_review', selected_pages: [3],
  extraction: { style_number: '1530', page_tables: [{ page_number: 3, materials: [material] }], warnings: [] }, ...extra });
const levels = review => review.issues.map(issue => issue.level);

async function withServer(run) {
  const server = await createServer({ root: fileURLToPath(new URL('../', import.meta.url)), server: { middlewareMode: true, watch: null, hmr: false }, appType: 'custom' });
  try { await run(server); } finally { await server.close(); }
}

test('a clean PO and Tech Pack have no issues', () => {
  assert.deepEqual(buildPoReview(po()).issues, []);
  assert.deepEqual(buildPoReview(po()).pages.map(page => page.page), [2]);
  assert.deepEqual(buildTechPackReview(techPack()).issues, []);
});

test('wrong totals, unread pages and ID mismatches are issues to fix', () => {
  const wrong = buildPoReview(po({ extraction: { ...po().extraction, orders: [{ ...order, total_quantity: '31', warnings: ['Size quantity sum differs from the printed total quantity'] }] } }));
  assert.deepEqual(levels(wrong), ['problem']);
  assert.match(wrong.issues[0].short, /add up to 30/);
  assert.ok(levels(buildPoReview(po({ skipped_pages: [] }))).includes('problem'));
  assert.ok(levels(buildPoReview(po({ id_mismatches: ['ID mismatch: Model 1 is not 2'] }))).includes('problem'));
});

test('a read page with no contract is a note to check', () => {
  const review = buildPoReview(po({ page_count: 3, extraction: { ...po().extraction, page_results: [{ page_number: 1, result: { page_kind: 'purchase_order' } }, { page_number: 3, result: { page_kind: 'other' } }] } }));
  assert.deepEqual(review.issues.map(issue => [issue.id, issue.level]), [['check:empty:3', 'check']]);
});

test('notes name their row, repeated field warnings are not counted twice, and the summary names each kind', () => {
  const poReview = buildPoReview(po({ extraction: { ...po().extraction, warnings: ['Contract 100: Tech Pack reference differs from the linked extraction', 'Uploaded alongside a Tech Pack; business-reference matching requires review'] } }));
  assert.deepEqual(poReview.issues.map(issue => [issue.reason, issue.rowId, issue.title]), [['Tech Pack ID differs', 'order-0', 'Contract 100'], ['Reference to review', null, 'Extraction note']]);
  assert.ok(poReview.summary.rowDetail.includes('30 pieces'));
  const blank = { ...material, material_code: 'R1845', quantity: '', unit: '' };
  const other = { ...material, material_code: 'R18450' };
  const review = buildTechPackReview(techPack({ extraction: { style_number: '1530', page_tables: [{ page_number: 3, materials: [other, blank] }],
    warnings: ['Page 3: missing or nonnumeric quantity for R1845', 'Page 3: missing unit for R1845', 'Page 3: Material R1845 has empty Description and Composition fields'] } }));
  assert.deepEqual(reasonCounts(review.issues.filter(issue => issue.level === 'problem')).sort(), [['Missing quantity', 1], ['Missing unit', 1]]);
  assert.deepEqual(review.issues.filter(issue => issue.level === 'check').map(issue => [issue.reason, issue.rowId]), [['Missing fields', 'material-0-1']]);
});

test('the summary lists issues once with one Edit button, rows have no status, and missing values do not lock Approve', async () => {
  await withServer(async server => {
    const { default: TechPackWorkspace } = await server.ssrLoadModule('/src/DocumentWorkspace.jsx');
    const blank = { ...material, material_code: 'R7902', quantity: '', unit: '' };
    const broken = techPack({ extraction: { style_number: '1530', page_tables: [{ page_number: 3, materials: [material, blank] }], warnings: [] } });
    const html = renderToStaticMarkup(React.createElement(TechPackWorkspace, { current: broken, canEdit: true }));
    assert.match(html, /Material R7902<\/strong> Missing quantity · Missing unit/);
    assert.match(html, /class="wovens-table"/);
    assert.doesNotMatch(html, /review-status|I confirm|>Confirm</);
    assert.equal((html.match(/<\/svg> Edit BOM</g) || []).length, 1);
    assert.doesNotMatch(html, /disabled=""[^>]*>(?:(?!<button).)*Approve BOM/s);
    assert.match(html, /If it is blank in the PDF too, you can approve as it is/);
    const clean = renderToStaticMarkup(React.createElement(TechPackWorkspace, { current: techPack(), canEdit: true }));
    assert.doesNotMatch(clean, /disabled=""[^>]*>(?:(?!<button).)*Approve BOM/s);
  });
});

test('the same summary is on the PO, with the skipped pages and Approve open even with a wrong total', async () => {
  await withServer(async server => {
    const { default: PoWorkspace } = await server.ssrLoadModule('/src/PurchaseOrderWorkspace.jsx');
    const html = renderToStaticMarkup(React.createElement(PoWorkspace, { current: po(), canEdit: true }));
    assert.match(html, /review-summary-card/);
    assert.match(html, /po-contract/);
    assert.match(html, /Page 2 · contract 200 — Model ID 1655/);
    assert.doesNotMatch(html, /alert warning|warning-box|I confirm/);
    assert.equal((html.match(/disabled=""[^>]*>Approve PO/g) || []).length, 0);
    const bad = po({ extraction: { ...po().extraction, orders: [{ ...order, total_quantity: '31' }] } });
    assert.equal((renderToStaticMarkup(React.createElement(PoWorkspace, { current: bad, canEdit: true })).match(/disabled=""[^>]*>Approve PO/g) || []).length, 0);
  });
});
