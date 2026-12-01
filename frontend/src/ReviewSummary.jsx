import React, { useState } from 'react';
import { AlertTriangle, CircleAlert, ExternalLink, Pencil } from 'lucide-react';
import { openFile } from './api.js';
import { reasonCounts } from './verification.js';

/** Purpose: The kinds of issue in a summary tile. Input: issues; empty - the text when there are none. Output: up to three lines. */
function ReasonLines({ issues, empty }) {
  const reasons = reasonCounts(issues);
  if (!reasons.length) return <small>{empty}</small>;
  const hidden = reasons.slice(3);
  return <>{reasons.slice(0, 3).map(([reason, number]) => <small key={reason}><b>{number}</b> {reason}</small>)}
    {!!hidden.length && <small title={hidden.map(([reason, number]) => `${number} ${reason}`).join(', ')}>+{hidden.reduce((sum, [, number]) => sum + number, 0)} more</small>}</>;
}

/** Purpose: A link to one PDF page. Input: pdfUrl; page. Output: the link, opening in a new tab. */
function PageLink({ pdfUrl, page }) {
  const href = `${pdfUrl}#page=${page}`;
  return <a className="summary-page" href={href} target="_blank" rel="noreferrer" title={`Open PDF page ${page}`} onClick={event => openFile(event, href)}>Page {page}<ExternalLink size={11}/></a>;
}

/**
 * Purpose: Join the issues of the same row into one line, so a material missing two values is listed once.
 * Input: issues. Output: [{ key, title, page, texts }].
 */
function issueLines(issues) {
  const lines = new Map();
  for (const issue of issues) {
    const key = issue.rowId || issue.id;
    if (!lines.has(key)) lines.set(key, { key, title: issue.title, page: issue.page, texts: [] });
    lines.get(key).texts.push(issue.short || issue.detail);
  }
  return [...lines.values()];
}

/**
 * Purpose: The summary above a Tech Pack or purchase order: what was extracted, and one list of what to fix or check.
 * Input: props - review (from verification.js); pdfUrl; editLabel; onEdit (omitted when the user cannot edit); busy;
 * canExtractSkipped and onExtractSkipped (read the skipped pages).
 * Output: the summary section.
 */
export default function ReviewSummary({ review, pdfUrl, editLabel, onEdit, busy = false, canExtractSkipped = false, onExtractSkipped }) {
  const toFix = review.issues.filter(issue => issue.level === 'problem');
  const toCheck = review.issues.filter(issue => issue.level === 'check');
  const [open, setOpen] = useState(toFix.length ? 'fix' : toCheck.length ? 'check' : null);
  const noIds = review.pages.filter(page => !page.hasIds).length;
  const tile = (key, label, number, body) => <button type="button" className={`summary-tile ${key} ${open === key ? 'active' : ''}`} aria-pressed={open === key}
    onClick={() => setOpen(current => current === key ? null : key)}><span>{label}</span><strong>{number}</strong>{body}</button>;
  const list = (key, Icon, issues, heading, empty) => <div className={`summary-list ${key}`} hidden={open !== key}>
    <div className="summary-list-head"><div><h3>{heading}</h3>{key === 'fix' && !!issues.length && onEdit && <p>Compare with the PDF. If the PDF has a value, click {editLabel} and add it. If it is blank in the PDF too, you can approve as it is.</p>}</div>
      {!!issues.length && onEdit && <button type="button" className="secondary-button" disabled={busy} onClick={onEdit}><Pencil size={14}/> {editLabel}</button>}</div>
    {issues.length ? <ul>{issueLines(issues).map(line => <li key={line.key}><Icon size={14}/><span><strong>{line.title}</strong> {line.texts.join(' · ')}</span>
      {line.page && <PageLink pdfUrl={pdfUrl} page={line.page}/>}</li>)}</ul> : <p className="summary-empty">{empty}</p>}
  </div>;

  return <section className="review-summary-card" aria-label="Extraction summary">
    <div className="summary-tiles" role="group" aria-label="Summary">
      <div className="summary-tile static"><span>All</span><strong>{review.rows.length}</strong><small>{review.summary.rowLabel}</small>{review.summary.rowDetail.map(text => <small key={text}>{text}</small>)}</div>
      {tile('fix', 'Missing / invalid', toFix.length, <ReasonLines issues={toFix} empty="Nothing missing"/>)}
      {tile('check', 'To check', toCheck.length, <ReasonLines issues={toCheck} empty="Nothing to check"/>)}
      {review.pages.length ? tile('skipped', 'Skipped', review.pages.length, <><small>of {review.summary.pageCount} PDF pages</small>{!!noIds && <small><b>{noIds}</b> without IDs</small>}</>)
        : review.summary.pageTile ? <div className="summary-tile static"><span>{review.summary.pageTile.label}</span><strong>{review.summary.pageTile.value}</strong><small>{review.summary.pageTile.detail}</small></div>
          : <div className="summary-tile static"><span>Pages</span><strong>{review.summary.pageCount}</strong><small>Every page was read</small></div>}
    </div>
    <dl className="summary-facts">{review.summary.facts.map(([label, text]) => <div key={label}><dt>{label}</dt><dd title={String(text)}>{text}</dd></div>)}</dl>
    {list('fix', AlertTriangle, toFix, `${toFix.length} missing or invalid ${toFix.length === 1 ? 'value' : 'values'} to compare with the PDF`, 'Nothing missing.')}
    {list('check', CircleAlert, toCheck, `${toCheck.length} ${toCheck.length === 1 ? 'note' : 'notes'} to check`, 'Nothing to check.')}
    {!!review.pages.length && <div className="summary-list skipped" hidden={open !== 'skipped'}>
      <div className="summary-list-head"><div><h3>{review.pages.length} skipped {review.pages.length === 1 ? 'page' : 'pages'}</h3><p>Their IDs belong to another style or Quality ID. Open a page if an ID looks misread.</p></div>
        {canExtractSkipped && <button type="button" className="secondary-button" disabled={busy} onClick={onExtractSkipped}>Extract the skipped pages too</button>}</div>
      <ul>{review.pages.map(page => <li key={page.page}><span>{page.label}</span><PageLink pdfUrl={pdfUrl} page={page.page}/></li>)}</ul>
    </div>}
  </section>;
}
