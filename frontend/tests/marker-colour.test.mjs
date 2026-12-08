import assert from 'node:assert/strict';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

const result = { status: 'FEASIBLE', validated: true, marker_count: 2, lay_count: 2, elapsed_seconds: 1, message: '',
  markers: [{ id: 'B01-M01', counts: [1, 0], sets_per_marker: 1, lay_numbers: [1], total_plies: 50, sets_cut: 50 },
    { id: 'B01-M02', counts: [0, 2], sets_per_marker: 2, lay_numbers: [2], total_plies: 15, sets_cut: 30 }],
  lays: [{ number: 1, marker_id: 'B01-M01', counts: [1, 0], plies: 50, sets: 50 }, { number: 2, marker_id: 'B01-M02', counts: [0, 2], plies: 15, sets: 30 }],
  production: [{ size: 'S', required: 50, produced: 50, difference: 0 }, { size: 'M', required: 30, produced: 30, difference: 0 }], progress: [] };
const entry = { number: 1, marker_prefix: 'B01-', material_code: 'R1832', consumption: '0.5', unit: 'm', consumption_m: '0.5',
  max_plies: 90, capacity: 2, state: 'done', result };
const jobWith = extra => ({ id: 'j', status: 'complete', sizes: ['S', 'M'], total_quantity: 80, warnings: [],
  settings: { time_limit_seconds: 60 }, summary: { complete: true, marker_count: 2, lay_count: 2, failed: 0 }, materials: [{ ...entry, ...extra }] });

test('the plan screen shows each colour with its contracts, plies and pieces', async () => {
  const server = await createServer({ root: fileURLToPath(new URL('../', import.meta.url)), server: { middlewareMode: true }, appType: 'custom', logLevel: 'silent' });
  try {
    const { MarkerPlanResults } = await server.ssrLoadModule('/src/MarkerCuttingPlan.jsx');
    const render = extra => renderToStaticMarkup(React.createElement(MarkerPlanResults, { job: jobWith(extra) }));
    const colours = [{ label: '1832-4209', contracts: ['1001'], plies: { 'B01-M01': 50 } },
      { label: '1832-8600', contracts: ['1002'], plies: { 'B01-M02': 15 } }];
    const html = render({ colour_plies: colours, colour_split_missing: false });
    assert.match(html, /Plies by colour/);
    assert.match(html, /1832-4209<div>PO 1001<\/div>/);
    assert.match(html, /<strong>Pieces cut<\/strong><\/td><td><strong>50<\/strong><\/td><td><strong>30<\/strong><\/td><td><strong>80<\/strong>/);
    assert.doesNotMatch(render({ colour_plies: null }), /Plies by colour/);
    assert.match(render({ colour_plies: null, colour_split_missing: true }), /could not be divided/);
  } finally {
    await server.close();
  }
});

test('the request carries "same piece for all sizes" only when it is ticked', async () => {
  const { buildPlanRequest } = await import('../src/marker-plan.js');
  const row = { material_code: 'R1948' };
  const request = same_piece => buildPlanRequest([], [{ row, settings: { consumption: '0.09', unit: 'm', max_plies: '50', same_piece } }],
    { table_length_m: '8', min_plies: '5', time_limit_seconds: '60' }).materials[0];
  assert.equal(request(true).same_piece, true);
  assert.equal('same_piece' in request(false), false);
});
