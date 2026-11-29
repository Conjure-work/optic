// Table alignment by content (editorial pass, 2026-10-19). table.t right-aligned every column but the first, so
// text columns (an insider's name, a role, a setup's direction) sat right-aligned, and a numeric first column (a
// strike, a support price) sat left. Each column is now read: mostly figures, right; otherwise left. Cells that
// say n/a or are empty do not vote. A column a page marks itself (class "l" or "n") is left as marked.
export const FIG = /^[−+\-±~≈$€£]?\s*[\d][\d,]*(\.\d+)?\s*(%|×|x|[KMBT]|pp|pts?|bp|bps|vol pts?|days?|d|shares)?(\s*\(?[−+\-±]?[\d.,]+%?\)?)?(\s+(to|and|\/)\s+[−+\-$]?[\d.,]+%?)?\s*$/i;
const MISSING = /^(n\/a|not reported|none|\u2014|-)?$/i;

export function alignTable(t) {
  const rows = [...t.querySelectorAll('tr')];
  const width = Math.max(0, ...rows.map((r) => r.children.length));
  for (let c = 0; c < width; c += 1) {
    const cells = rows.map((r) => r.children[c]).filter(Boolean);
    if (cells.some((x) => x.classList.contains('l') || x.classList.contains('n'))) continue;
    const body = cells.filter((x) => x.tagName === 'TD').map((x) => x.textContent.replace(/\s+/g, ' ').trim()).filter((v) => !MISSING.test(v));
    if (!body.length) continue;
    // years and fiscal labels are names for a row, not figures to compare
    if (body.every((v) => /^(FY\s?)?(19|20)\d\d$/i.test(v))) { cells.forEach((x) => x.classList.add('l')); continue; }
    const figs = body.filter((v) => FIG.test(v.split(' (')[0]) || FIG.test(v)).length;
    const cls = figs / body.length >= 0.6 ? 'n' : 'l';
    cells.forEach((x) => x.classList.add(cls));
  }
  t.dataset.aligned = '1';
}

/** Align every shared table under root now, and any drawn later. */
/** Mark a table's sideways scroller when the table is wider than it, so the scroller can say so (components.css). */
// A box that scrolls, either way, is also a stop on the keyboard with a name, so a reader without a mouse can scroll
// it (axe scrollable-region-focusable, Pass 2 round two: Financials' congress table scrolls down inside its box, and
// its earnings table sideways on a phone). Only what this function added is taken off again when the box stops
// scrolling; a box a page made focusable itself is left as the page made it.
// Names (round three, then the final audit run 2026-11-27). Round three: several boxes in one section all read
// "Financials, table", so a box is named by its own caption, else the nearest heading before it, and a name still
// shared gets its place added ("Balance sheet, table 2 of 3"). The final run measured two faults left in that, at 375 px:
// Earnings' growth fold was named with a sentence cut mid-clause ("... to $114.5B in Q4 FY26 (t, table 1 of 2"), and
// Financials' four segment boxes were all "Revenue, by geography: View data" and told apart only by number. Three rules:
// a name is complete (whole words, a short lead clause; never a cut word); a neighbouring figure's heading names that
// figure, not a box outside it; and the heading over a table inside a fold names that table, "View data" being used
// only when the fold holds no heading of its own.
const textOf = (el) => (el ? el.textContent.replace(/\s+/g, ' ').trim() : '');
const NAME_MAX = 60;
/** A complete short name: the whole text when it fits; else its lead clause; else whole words, never a cut word. */
export function shortName(text, max = NAME_MAX) {
  const t = String(text || '').replace(/\s+/g, ' ').trim();
  if (t.length <= max) return t;
  const lead = t.split(/[:.;]\s|\s\(/)[0].trim();          // "$114.5B" has no space after its point, so it is not split
  if (lead.length >= 8 && lead.length <= max) return lead;
  const cut = t.slice(0, max + 1), at = cut.lastIndexOf(' ');
  return cut.slice(0, at > 0 ? at : max).replace(/[\s,;:.(\[\u201c"'-]+$/, '');
}
/** Two parts at most, each complete; when the pair is too long the more specific one stands alone. */
export function joinName(parts) {
  const p = parts.map((x) => shortName(x)).filter(Boolean);
  const all = p.join(': ');
  return all.length <= 80 || p.length < 2 ? all : p[p.length - 1];
}
// a caption's own heading; else the caption when it is short; a caption that is one long sentence names nothing
function capName(cap) {
  const h = cap.querySelector('h2, h3, h4, h5, .milo-fig-h, .t-label');
  if (h) return textOf(h);
  const t = textOf(cap);
  return t.length <= NAME_MAX ? t : '';
}
function nearestHeading(el) {
  // the heading that comes last before `el` inside its figure or section (a figure's caption, an h3 or h4 under the h2)
  const fig = el.closest('figure');
  const own = fig && fig.querySelector(':scope > figcaption');
  if (own && capName(own)) return capName(own);
  const scope = (el.parentElement || el).closest('section, figure');
  if (!scope) return '';
  let best = '';
  scope.querySelectorAll('h2, h3, h4, figcaption').forEach((h) => {
    if (!(h.compareDocumentPosition(el) & 4) || h.contains(el)) return;
    if (h.closest('figure') && !h.closest('figure').contains(el)) return;
    if (h.closest('details') && !h.closest('details').contains(el)) return;
    best = (h.tagName === 'FIGCAPTION' ? capName(h) : textOf(h)) || best;
  });
  return best;
}
// the heading over a table inside its own fold: what the table is, where the fold's summary only says "View data"
function innerHeading(det, sc) {
  let best = '';
  det.querySelectorAll('h3, h4, h5').forEach((h) => { if ((h.compareDocumentPosition(sc) & 4) && h.closest('details') === det) best = textOf(h) || best; });
  return best;
}
export const nameFor = (sc) => {
  const cap = textOf(sc.querySelector('caption'));
  if (cap) return `${shortName(cap)}, table`;
  const det = sc.closest('details');
  const sum = det ? textOf(det.querySelector(':scope > summary')) : '';
  const inner = det ? innerHeading(det, sc) : '';
  const head = nearestHeading(det || sc);
  // a heading over the table inside the fold says what the table is; "View data" is used only when there is none
  const t = joinName(inner ? [head, inner] : [head, sum]) || shortName(textOf((sc.closest('section') || {}).querySelector?.('h2, h3')));
  return t ? `${t}, table` : 'Table';
};
/** Number the boxes that would otherwise share a name, in page order. */
function distinct(root) {
  const boxes = [...root.querySelectorAll('.tscroll[data-scroll-stop]')];
  const groups = {};
  boxes.forEach((b) => { const n = b.dataset.baseName || b.getAttribute('aria-label'); b.dataset.baseName = n; (groups[n] = groups[n] || []).push(b); });
  Object.entries(groups).forEach(([n, list]) => list.forEach((b, i) => b.setAttribute('aria-label', list.length > 1 ? `${n} ${i + 1} of ${list.length}` : n)));
}
export function markWide(root) {
  // only a box that scrolls: Compare's phone table lets its box overflow visibly, and "scroll sideways" would be wrong
  root.querySelectorAll('.tscroll').forEach((sc) => {
    const cs = getComputedStyle(sc);
    const wide = /(auto|scroll)/.test(cs.overflowX) && sc.scrollWidth > sc.clientWidth + 4;
    const tall = /(auto|scroll)/.test(cs.overflowY) && sc.scrollHeight > sc.clientHeight + 4;
    if (wide !== sc.hasAttribute('data-wide')) sc.toggleAttribute('data-wide', wide);
    const ours = sc.hasAttribute('data-scroll-stop');
    if ((wide || tall) && !ours && !sc.hasAttribute('tabindex')) {
      sc.setAttribute('tabindex', '0'); sc.setAttribute('role', 'region'); sc.setAttribute('aria-label', nameFor(sc)); sc.setAttribute('data-scroll-stop', '');
    } else if (!(wide || tall) && ours) {
      ['tabindex', 'role', 'aria-label', 'data-scroll-stop', 'data-base-name'].forEach((a) => sc.removeAttribute(a));
    }
  });
  distinct(root);
}

export function watchTables(root) {
  const run = () => { root.querySelectorAll('table.t:not([data-aligned])').forEach(alignTable); markWide(root); };
  run();
  let queued = false;
  new MutationObserver(() => { if (queued) return; queued = true; setTimeout(() => { queued = false; run(); }, 0); }).observe(root, { childList: true, subtree: true });
  let rz = 0;
  window.addEventListener('resize', () => { clearTimeout(rz); rz = setTimeout(() => markWide(root), 150); });
  // a fold opened shows a table that was not measured while it was shut
  root.addEventListener('toggle', () => markWide(root), true);
}
