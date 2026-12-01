/** Purpose: Put a label in front of each value, as the list shows it. Input: label, e.g. 'Style'; values. Output: e.g. ['Style 1449']. */
const labelled = (label, values) => values.filter(Boolean).map(value => `${label} ${value}`);

/** Purpose: A Tech Pack number as people type it: 'TP 1530', 'TP1530', 'Tech Pack 1530'. Input: values. Output: the spellings. */
const techPackSpellings = values => values.filter(Boolean).flatMap(value => {
  const number = String(value).replace(/^(?:tech\s*pack|tp)[\s:#-]*/i, '');
  return [value, `tp ${number}`, `tp${number}`, `tech pack ${number}`];
});

/**
 * Purpose: Collect everything a user might type to find a document: file name, status and extracted identifiers,
 * plus the labels the list shows next to them ('Style 1449', 'Quality ID 1845', 'TP 1530'), so copying what is on screen finds it.
 * Input: item - a Tech Pack or PO list entry.
 * Output: one lowercase string to search in.
 */
export function searchText(item) {
  return [item.filename, item.status?.replaceAll('_', ' '), item.linked_to,
    ...labelled('style', [item.style_number]),
    ...labelled('quality id', [item.design_number, ...(item.design_numbers || [])]),
    ...labelled('contract', item.contract_numbers || []),
    ...techPackSpellings([item.tech_pack_number, ...(item.tech_pack_references || [])])]
    .filter(Boolean).join(' ').toLowerCase();
}

/**
 * Purpose: Keep only the documents that match a search. Every whitespace-separated word must match somewhere, in any order.
 * Input: items - a list of Tech Pack or PO entries; query - the typed text.
 * Output: the matching items, or the same list when the query is blank.
 */
export function filterDocuments(items, query) {
  const terms = (query || '').toLowerCase().split(/\s+/).filter(Boolean);
  if (!terms.length) return items;
  return items.filter(item => {
    const text = searchText(item);
    return terms.every(term => text.includes(term));
  });
}

/** Newest uploads first; missing dates sort last and the source list stays unchanged. */
export function latestDocuments(items, limit = 5) {
  const timestamp = item => Date.parse(item.created_at) || 0;
  return [...items].sort((a, b) => timestamp(b) - timestamp(a)).slice(0, limit);
}

/**
 * Purpose: Tell whether any document is still being extracted, so the lists keep refreshing.
 * Input: items - a list of Tech Pack or PO entries.
 * Output: true when any is queued or processing.
 */
export function inProgress(items) {
  return items.some(item => ['queued', 'processing'].includes(item.status));
}

/** Keep every Tech Pack selectable, including BOM-only PDFs without a printed TP number. */
export function filterTechPacks(items, query) {
  const normalize = value => String(value ?? '').trim().toLowerCase()
    .replace(/^(?:tech\s*pack|tp)[\s:#-]*/i, '').replace(/\s+/g, '');
  const term = normalize(query);
  return items.filter(item => !term || normalize(item.tech_pack_number).includes(term)
    || normalize(item.filename).includes(term));
}
