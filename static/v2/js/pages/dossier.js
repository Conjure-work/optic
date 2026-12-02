// Dossier, Overview. One company: a compact header (its logo, and its Weinstein
// stage with Explain), what it does, and the past year's chart with its marked
// dates and the options-implied range ahead of it. Below them, one analysis area
// that shows one of two views, never both (post-demo Phase 06, directive 06):
// - Simple analysis (overview-simple.js): what's happening, why it matters and what
//   else to know, worded for the reader's knowledge level.
// - Advanced analysis: Classic's Overview research (overview-research.js), in
//   separate sections: the four questions, the Optic Score, the key statistics, the
//   bull case and the bear case, Optic's combined read and short-term read, what
//   changed lately, what to look at next, the rest of the ticker and the method.
//   A fund keeps a fund's four answers and its long-term record.
// "Show advanced analysis" swaps one for the other. Which one shows is the density
// setting (core/prefs.js, D-019): one state, kept apart from the data, so a swap
// fetches nothing.
//
// Every answer is worded by a stated rule from the server's own fields. No
// number here is computed differently from the classic app. Every response is
// tied to the visit that asked for it, so nothing from an earlier ticker, or an
// earlier visit to the same one, is ever drawn.
import * as FV from '../core/finviz.js';
import { insiderRead } from '../core/insider.js';
import * as PER from '../core/periods.js';
import { term } from '../ui/term.js';
import { $, $$, html, render as draw, raw } from '../core/dom.js';
import * as api from '../core/api.js';
import * as store from '../core/store.js';
import { sections } from '../ui/sections.js';
import { num, signed, dir, money, compact, clean, longDate, fullDate, shortDate, isNum, score100, plural } from '../core/format.js';
import * as RP from '../core/reports.js';
import { lineChart, mountCharts, spanTone } from '../ui/chart.js';
import { groupedBars } from '../ui/bars.js';
import { donut, pairBars, ARROW } from '../ui/glance.js';
import { skeleton, empty, failed, staleLine, how } from '../ui/states.js';
import { icon } from '../ui/icons.js';
import { header as frameHeader, tabs as frameTabs, isFund, fresher, livePrice, quoteCtx } from './dossier-frame.js';
import { levelControl } from '../ui/levelcontrol.js';
import { miloPrompt, press as askPrompt, resume as resumePrompt, companyQuestion } from '../ui/miloprompt.js';
import { expansions, moreList, moreButton, lessButton, revealOpened } from '../ui/showmore.js';

import * as delays from '../core/delays.js';
import { simpleFacts, simpleSection, simpleAnalysis, plainText } from './overview-simple.js';
import { levelLabel } from '../ui/levelslider.js';
import { button as miloButton, provideContext } from '../ui/milo.js';
import * as drawer from '../ui/drawer.js';
import { hrefFor } from '../nav.js';
import { kindOf, learn } from '../core/instrument.js';
import { mountThesis, disposeThesis, thesisContext, setThesisEdit } from './thesis.js';
import { mountTimeline, startTimeline, disposeTimeline } from '../ui/timeline.js';
import * as OR from './overview-research.js';
import * as prefs from '../core/prefs.js';
import { defineLive } from '../ui/term.js';
import * as TR from '../core/track.js';
import { convictionPhrase } from '../core/research-words.js';
import * as FIG from '../core/figures.js';
let lp = null;   // the header's price refresh (dossier-frame livePrice), stopped in dispose()
let unPrefs = null;   // the analysis view's and the knowledge level's subscription, ended in dispose()
let advMoved = false;   // set when the level swapped the view, so the next paint fades the new one in and keeps its place
// Show more no longer swaps the view: each section of the advanced analysis opens on its own below the simple one
// (round-one corrections, 2026-11-10), and its handler scrolls there smoothly (ui/showmore.js revealOpened).
let VISIT = 0;   // each render is a visit; a response is drawn only into the visit that asked for it

let live = true;
let D = {};
let range = '1Y';
const OPEN = expansions();   // panels opened past the level by Show more, for this visit (ui/showmore.js)

/** The Overview's Milo prompt: "Why is Apple moving today?", or the ticker when no name is known (a fund, an index,
 *  a name the feeds cannot give), with the quote's figures as the page shows them and the company in focus. */
function stockAsk(sym) {
  const q = D.quote || {}, name = q.name || (D.session && (D.session.name || (D.session.profile || {}).name)) || '';
  const figures = [];
  if (isNum(q.price)) figures.push(['Price', num(q.price)]);
  if (isNum(q.change_pct)) figures.push(['Change today', `${signed(q.change, 2, '')} (${signed(q.change_pct)})`]);
  if (isNum(q.volume)) figures.push(['Volume', compact(q.volume)]);
  if (isNum(q.market_cap)) figures.push(['Market value', `$${compact(q.market_cap)}`]);
  return { question: companyQuestion(sym, name), about: `${sym} Overview`, symbol: sym, figures: { name: `${sym} quote`, figures, notes: [] }, screen: 'overview' };
}
// Sessions of change each range spans. The chart draws one more close than that, so its first point is the
// close the one-year answer measures from: the chart started a session later and read 33.7% against the
// answer's 31.5% (pitch audit, 2026-10-22).
const RANGES = { '3M': 63, '6M': 126, '1Y': 252 };
// sessions for a market that has them; calendar months for one that trades every day (OR.windowStart)
export const windowOf = (pts, r) => pts.slice(OR.windowStart(pts.map((p) => p.d), RANGES[r]).i);

// A fund's four answers (a company's are Classic's four questions, overview-research.js).
const stanceWord = { fair: 'priced about in line with that history', expensive: 'priced above that history', cheap: 'priced below that history' };
const timing = { before_open: 'before the open', after_close: 'after the close', during: 'during the session' };

/* ---------------- chart ---------------- */
function series() {
  const ps = ((D.ticker || {}).technicals || {}).price_series || {};
  const dates = (ps.dates || []).map((x) => String(x).slice(0, 10));
  return dates.map((d, i) => ({ d, c: Number((ps.close || [])[i]) })).filter((p) => p.d && isNum(p.c) && p.c > 0);
}
// Classic's earnings reports (E), ex-dividend dates (D) and splits (S), inside the window shown
const chartEvents = (pts) => (pts.length ? OR.chartMarks(D.ticker, D.extras, pts[0].d, pts[pts.length - 1].d) : []);
const RANGE_TITLE = { '1Y': 'The past year', '6M': 'The past six months', '3M': 'The past three months' };
function implied() {
  const im = (D.earnings || {}).implied || {};
  const q = D.quote || {};
  if (!im.available || !isNum(im.implied_move_pct) || !isNum(q.price)) return null;
  return { pct: im.implied_move_pct, expiry: im.expiry, dte: im.dte, sessions: Math.max(1, Math.round(im.dte * 5 / 7)), lo: q.price * (1 - im.implied_move_pct / 100), hi: q.price * (1 + im.implied_move_pct / 100), strike: im.strike, cost: im.straddle_cost };
}
function chartBlock(sym) {
  const pts = series();
  // the chart's own one-line reading is its title, in the heading at 18px (hierarchy change 5: it sat under the range
  // buttons at 16px, so the chart had a period for a heading and no title)
  const head = (bar, title) => html`<div class="section-head"><div><h2 class="t-h2" id="py-h">${RANGE_TITLE[range]}</h2>${title ? html`<p class="py-title">${title}</p>` : ''}</div>${bar || ''}</div>`;
  if (!D.ticker) return html`${head()}<div class="chart-slot">${skeleton('chart', 1, 'Loading the price history')}</div>`;
  if (pts.length < 20) return html`${head()}${empty('No price history to draw', 'The quote above is current; the chart returns when the history does.')}`;
  const im = implied();
  const shown = windowOf(pts, range), last = pts[pts.length - 1];
  const up = ((((D.ticker || {}).company || {}).earnings_history || {}).upcoming || [])[0] || {};
  const next = String(((D.earnings || {}).next_report || {}).date || up.date || '').slice(0, 10);
  // The visual update (2026-11-11, change 9): the line green or red by the span it draws, its start dashed, and the
  // four-line caption one line under it; the period's finding is the page's lead sentence, and the marks stay with
  // their table below. The delay is the header's and the next report is the Next report figure's.
  const tone = spanTone(shown.map((p) => p.c)), src = (D.ticker || {}).data_source === 'tradier' ? 'Tradier and Yahoo Finance' : 'Yahoo Finance';
  const toneWords = tone === 'up' ? 'Green: ends above its start (dashed).' : tone === 'down' ? 'Red: ends below its start (dashed).' : 'Ends at its start (dashed).';
  return html`${head(html`<div class="seg" role="group" aria-label="Chart range">${Object.keys(RANGES).map((r) => html`<button type="button" data-v2-range="${r}" aria-pressed="${r === range}">${r}</button>`)}</div>`, '')}
    <div class="chart-slot" data-chart="price"></div>
    <p class="dchart-cap">Daily closes through ${shortDate(last.d)}, ${src}. ${toneWords}${im ? html` <span class="dchart-cone">Gold: the ±${num(im.pct)}% range options price through ${shortDate(im.expiry)}.</span>` : ''}</p>
    ${OR.marksFold(chartEvents(shown))}
    ${D.freshText ? html`<p class="asof">${D.freshText}</p>` : ''}`;
}
function mountChart(main, sym) {
  const pts = windowOf(series(), range);
  if (pts.length < 20) return;
  const im = implied();
  const evs = chartEvents(pts);
  mountCharts(main, { price: (w) => lineChart(pts, {
    w, h: Math.round(Math.max(220, Math.min(340, w * 0.3))), area: true, tone: 'span', base: true, label: `${sym} closing price`,
    events: evs, monthStep: range === '1Y' ? 3 : 1, pad: { t: 26, r: 52, b: 24, l: 0 },
    future: im ? im.sessions : 0, cone: im ? { lo: im.lo, hi: im.hi, pct: im.pct, expiry: im.expiry, from: (D.quote || {}).price } : null, focusEnd: true,
    onEvent: (iso, el) => {
      const on = evs.filter((x) => x.d === iso), e = on.find((x) => x.kind === 'E');
      if (e) drawer.open({ kicker: `${sym}, earnings`, title: `Reported ${longDate(iso)}`, opener: el, body: html`<p>${sym} reported ${timing[e.r.timing] || ''} on ${fullDate(iso)}. ${e.detail}.</p>${on.filter((x) => x !== e).map((x) => html`<p>${x.label}: ${x.text}.</p>`)}${miloButton('Ask Milo about this report', { ask: `How did ${sym} react to the ${shortDate(iso)} report?`, context: `${sym}, the ${shortDate(iso)} report`, symbol: sym })}` });
      else if (on.length) drawer.open({ kicker: `${sym}, ${on[0].label.toLowerCase()}`, title: longDate(iso), opener: el, body: html`${on.map((x) => html`<p>${x.label} on ${fullDate(iso)}: ${x.text}.</p>`)}` });
    },
  }) });
}

/* ---------------- the four answers ---------------- */
// A fund gets a fund's questions (core/instrument.js): what it holds, what its holdings cost, whether there
// is a trade, what it pays. The company questions answered "Not graded" and printed an SEC 404 (2026-10-19).
const isFundHere = (sym) => kindOf(sym, D) === 'fund';
function fundAnswers(sym, tradeItem) {
  const prof = (D.session || {}).profile || {}, h = (D.longterm || {}).holding || {}, val = h.valuation || {}, q = D.quote || {};
  const yieldPct = isNum(q.dividend_yield) ? q.dividend_yield * 100 : isNum(val.dividend_yield) ? val.dividend_yield * 100 : null;
  return [
    { k: 'quality', q: 'What is it?', a: !D.session ? null : `${prof.category ? `A ${prof.category.toLowerCase()} fund` : 'A fund'}${prof.fund_family ? ` from ${prof.fund_family}` : ''}.`,
      because: clip(clean(prof.summary || 'The feed has no description for this fund.'), 190) },
    { k: 'price', q: 'What do its holdings cost?', a: !D.longterm ? null : isNum(val.trailing_pe) ? `${num(val.trailing_pe, 1)} times trailing earnings.` : 'No valuation for its holdings in the feed.',
      because: `${isNum(val.price_to_book) ? `Price to book ${num(val.price_to_book, 2)}. ` : ''}A fund's price follows what it holds, so Optic gives no fair value range of its own.` },
    tradeItem,
    { k: 'next', q: 'What does it pay?', a: !D.quote && !D.longterm ? null : isNum(yieldPct) ? `${num(yieldPct, 2)}% a year.` : 'No yield in the feed.',
      because: 'Distributions pass on what the holdings pay. A fund reports no earnings of its own; its holdings do.' },
  ];
}
const clip = (t, n) => (t.length > n ? `${t.slice(0, t.lastIndexOf(' ', n))}…` : t);

// How the share price has moved over a year, against its 200-day average: a finding about the price, never
// about the business (the reader is told which is which)
export function trendFinding(pts, sma200) {
  const closes = (pts || []).filter((p) => isNum(p.c));
  if (closes.length < 60) return null;
  // the year's close as windowOf finds it, so the trend answer and the 1Y chart start on the same close
  const w = OR.windowStart(closes.map((p) => p.d), 252), daily = OR.tradesDaily(closes.map((p) => p.d));
  const last = closes[closes.length - 1], back = closes[w.i];
  const ch = FV.pctChange(last.c, back.c), vsAvg = isNum(sma200) && sma200 > 0 ? ((last.c - sma200) / sma200) * 100 : null;
  const months = daily ? Math.round((Date.parse(last.d) - Date.parse(back.d)) / 2629746000) : Math.round((closes.length - 1) / 21);
  return { ch, from: back, to: last, vsAvg, span: w.full ? 'a year' : `${months} months` };
}
function trendItem(sym) {
  const ps = ((D.ticker || {}).technicals || {}).price_series || {}, sma = (ps.sma200 || []).filter(isNum);
  // a failed price history ended the chart's wait but left this card shimmering beside the error (audit 2026-10-22)
  if (D.tickerError && !D.ticker) return { k: 'trend', q: 'How has the share price moved?', a: 'Not available right now.', because: `${clean(String(D.tickerError.message || 'The price history did not load').replace(/\.$/, ''))}. The chart below has a Try again.` };
  const t = D.ticker ? trendFinding(series(), sma[sma.length - 1]) : undefined;
  if (t === undefined) return { k: 'trend', q: 'How has the share price moved?', a: null };
  if (!t || !isNum(t.ch)) return { k: 'trend', q: 'How has the share price moved?', a: 'Not enough price history.', because: 'Optic needs a few months of daily closes for this.' };
  return { k: 'trend', q: 'How has the share price moved?', a: `${t.ch >= 0 ? 'Up' : 'Down'} ${num(Math.abs(t.ch), 1)}% over ${t.span}.`,
    because: html`From ${num(t.from.c)} on ${fullDate(t.from.d)} to ${num(t.to.c)}.${isNum(t.vsAvg) ? ` ${num(Math.abs(t.vsAvg), 1)}% ${t.vsAvg >= 0 ? 'above' : 'below'} its 200-day average, ${t.vsAvg >= 0 ? 'so the longer trend is up' : 'so the longer trend is down'}.` : ''} This is the share price, not the business's results.` };
}

function answers(sym) {
  return answerGrid(fundAnswers(sym, trendItem(sym)));
}
function answerGrid(out) {
  return html`<section class="answers" aria-label="Four questions, answered">${out.map((x) => x.a === null
    ? html`<div class="answer is-loading"><span class="answer-in"><span class="q">${x.q}</span>${skeleton('lines', 3)}</span></div>`
    : html`<button type="button" class="answer" data-v2-answer="${x.k}" aria-expanded="false" aria-labelledby="aq-${x.k} aa-${x.k}" aria-describedby="ab-${x.k}"><span class="answer-in"><span class="q" id="aq-${x.k}">${x.q}</span><span class="a" id="aa-${x.k}">${x.a}</span><span class="because" id="ab-${x.k}">${x.because}</span><span class="go">Evidence and method ${icon('arrow')}</span></span></button>`)}</section>`;
}

/** The "priced against history" line, with its basis beside the ratio (point 4). */
export function historyRatio(pr, im, quartersIn) {
  if (!pr || !pr.available || !isNum(pr.ratio)) return '';
  const k = pr.baseline_kind;
  const n = pr.baseline_sessions;
  const quarters = quartersIn || ((D.earnings || {}).surprise || {}).quarters || 8;
  const basis = k === 'event-plus-ordinary'
    ? `typical for the same ${plural(n, 'session')}: the ±${num(pr.event_day_avg_pct)}% report-day average (${quarters} quarters) combined with a typical ${Math.max(n - 1, 1)}-session move over two years`
    : k === 'event-day' ? `the average move on the session after past reports (${quarters} quarters)`
      : `a matched ${n}-session move over the past two years`;
  return html`<div class="ratio"><p class="t-label">Priced against history</p>
    <p class="ratio-eq"><b>${num(pr.ratio, 2)}×</b> <span>Options price ±${num(pr.implied_move_pct)}%${im ? ` through ${shortDate(im.expiry)}` : ''}, against a typical ±${num(pr.baseline_move_pct)}% for the same period.</span></p>
    <p class="t-note">Options are ${stanceWord[pr.stance] || pr.stance}.</p>
    ${how(html`<p>The ratio is the priced move (±${num(pr.implied_move_pct)}%) divided by ${basis} (±${num(pr.baseline_move_pct)}%).</p>`)}</div>`;
}

function fundEvidence(k, sym) {
  const prof = (D.session || {}).profile || {}, h = (D.longterm || {}).holding || {}, val = h.valuation || {}, q = D.quote || {};
  if (k === 'quality') {
    return html`<p>${clean(prof.summary || 'The feed has no description for this fund.')}</p>
      <dl class="kv"><div><dt>Category</dt><dd>${prof.category || 'n/a'}</dd></div><div><dt>Fund family</dt><dd>${prof.fund_family || 'n/a'}</dd></div><div><dt>Type</dt><dd>${prof.kind_label || 'Fund'}</dd></div></dl>
      <p class="asof">Source: the fund's profile in Yahoo Finance's feed. Its holdings list is not in Optic's feed.</p>`;
  }
  if (k === 'price') {
    return html`<dl class="kv"><div><dt>P/E of its holdings, trailing</dt><dd>${num(val.trailing_pe, 1)}</dd></div><div><dt>Price to book</dt><dd>${num(val.price_to_book, 2)}</dd></div><div><dt>52-week range</dt><dd>${num((h.fundamentals || {}).fifty_two_low)} to ${num((h.fundamentals || {}).fifty_two_high)}</dd></div></dl>
      <p>These are the holdings' figures, weighted by the fund. A fund's price follows what it holds, so there is no business of its own to value and no fair value range.</p><p class="asof">${clean(val.caveat || '')}</p>`;
  }
  if (k === 'next') {
    return html`<p>${isNum(q.dividend_yield) ? html`<b>${num(q.dividend_yield * 100, 2)}% a year</b>, the trailing distribution yield.` : 'No distribution yield in the feed.'}</p>
      <p>A fund reports no earnings; the companies it holds do. Their reports this week are on Home's Earnings panel and in Markets.</p>`;
  }
  return null;
}

function evidence(k, sym) {
  const f = fundEvidence(k, sym); if (f) return f;
  const ps = ((D.ticker || {}).technicals || {}).price_series || {}, sma = (ps.sma200 || []).filter(isNum), t = trendFinding(series(), sma[sma.length - 1]);
  return html`<p>${t && isNum(t.ch) ? `The share price ${t.ch >= 0 ? 'rose' : 'fell'} ${num(Math.abs(t.ch), 1)}% from ${num(t.from.c)} on ${fullDate(t.from.d)} to ${num(t.to.c)} on ${fullDate(t.to.d)}.` : 'Not enough history.'}</p>
    ${t && isNum(t.vsAvg) ? html`<p>It is ${num(Math.abs(t.vsAvg), 1)}% ${t.vsAvg >= 0 ? 'above' : 'below'} its 200-day average, the average close of about the last ten months, which smooths out day-to-day swings.</p>` : ''}
    <p>A rising share price and a growing business are different things: the price moves with what investors expect, and can rise while results weaken, or fall while they improve. Financials and Earnings have the figures.</p>`;
}

/* ---------------- two long-term views (point 3) ---------------- */
function fundRecord(sym) {
  const h = (D.longterm || {}).holding;
  if (!h) return html`<section class="section">${skeleton('lines', 3, 'Loading the long-term record')}</section>`;
  const hz = h.horizons || {}, dd = h.drawdown || {}, rk = h.risk || {};
  const pct = (v) => (isNum(v) ? signed(v, 1) : 'n/a');
  return html`<section class="section" aria-labelledby="lv-h">
    <div class="section-head"><div><h2 class="t-h2" id="lv-h">The long-term record</h2><p class="section-sub">From ${num((h.data_quality || {}).history_years, 0)} years of daily closes.</p></div></div>
    <p class="t-label">Returns a year, and the falls along the way</p>
    <dl class="kv"><div><dt>1 year</dt><dd>${pct(hz.return_1y_pct)}</dd></div><div><dt>3 years</dt><dd>${pct(hz.cagr_3y_pct)}</dd></div><div><dt>5 years</dt><dd>${pct(hz.cagr_5y_pct)}</dd></div><div><dt>10 years</dt><dd>${pct(hz.cagr_10y_pct)}</dd></div>
      <div><dt>Largest fall</dt><dd>${pct(dd.max_drawdown_pct)}${dd.max_drawdown_date ? html` <small>to ${shortDate(dd.max_drawdown_date)} ${String(dd.max_drawdown_date).slice(0, 4)}</small>` : ''}</dd></div><div><dt>Below its high now</dt><dd>${pct(dd.current_drawdown_pct)}</dd></div>
      <div><dt>Volatility, annualised</dt><dd>${isNum(rk.annualised_vol_pct) ? `${num(rk.annualised_vol_pct, 1)}%` : 'n/a'}</dd></div></dl>
    <p class="asof">Compound annual returns from closing prices, before tax; distributions are not reinvested in these figures. The long-term trend score is under Optic Score.</p></section>`;
}

/** One sentence on where the long-term views agree and where they do not, from their own labels (beginner brief item
 * 6): nothing is reweighted or left out to make them agree. Said first under "Taken together". */
export function synthesis(s100, grade, stars, valLabel, convLabel) {
  const good = [], bad = [];
  if (grade) (['A', 'B'].includes(grade) ? good : ['D', 'F'].includes(grade) ? bad : []).push(`the business grades ${grade}`);
  if (isNum(s100)) (s100 >= 70 ? good : s100 < 45 ? bad : []).push(s100 >= 70 ? `the long-term price trend is strong (${num(s100, 0)} of 100)` : `the long-term price trend is weak (${num(s100, 0)} of 100)`);
  const st = stars && stars.available ? stars.stars : null, val = valLabel ? valLabel.toLowerCase() : '';
  // 4 stars is inside the range, below its middle: it was worded "below its fair value range" like 5
  if (isNum(st)) (st >= 4 ? good : st <= 2 ? bad : []).push(st >= 4 ? `the price is ${st === 5 ? 'below' : 'in the lower half of'} its fair value range` : `the price is ${st === 1 ? 'above' : 'in the upper half of'} its fair value range${val ? ` (valuation ${val})` : ''}`);
  else if (/stretch|expensive|rich/.test(val)) bad.push(`the valuation reads ${val}`);
  const join = (xs) => (xs.length > 1 ? `${xs.slice(0, -1).join(', ')} and ${xs[xs.length - 1]}` : xs[0] || '');
  const cap = (t) => t.charAt(0).toUpperCase() + t.slice(1);
  if (!good.length && !bad.length) return convLabel ? `Optic's combined long-term reading: ${convictionPhrase(convLabel)}.` : '';
  const lead = good.length && bad.length ? `${cap(join(good))}, but ${join(bad)}.` : `${cap(join(good.length ? good : bad))}.`;
  return `${lead}${convLabel ? ` Weighing them, Optic's combined long-term reading: ${convictionPhrase(convLabel)}.` : ''}`;
}
function synthesisLine() {
  const h = (D.longterm || {}).holding, lt = (D.framework || {}).long_term || {}, sc = (h && h.conviction_scale) || {};
  const s100 = h && !h.error ? score100(h.conviction_score, sc.min_possible, sc.max_possible) : null;
  return synthesis(s100, (lt.quality || {}).grade, (D.fairValue || {}).stars || {}, (lt.valuation || {}).label, (lt.conviction || {}).label);
}

function combined() {
  const c = (D.framework || {}).combined;
  if (!c || isFundHere(D.sym)) return '';   // the combined verdict weighs a business case a fund does not have
  const syn = synthesisLine();
  return html`<section class="section verdict" aria-labelledby="cv-h"><h2 class="t-h3" id="cv-h">Taken together</h2>
    ${syn ? html`<p class="synth">${syn}</p>` : ''}
    <p class="verdict-line">${clean(c.verdict)}</p>
    <ul class="plain">${(c.lines || []).map((l) => html`<li>${clean(l)}</li>`)}</ul>
    <p class="asof">${clean(c.note || '')}</p></section>`;
}

/* ---------------- what changed lately ---------------- */
function digest(sym) {
  const d = D.digest;
  if (d === undefined) return html`<section class="section">${skeleton('lines', 2, 'Loading what changed')}</section>`;
  if (!d || !d.available) return '';
  const items = [...(d.changed || []).map((c) => ({ when: d.session_date, what: clean(c.text), sub: clean(c.detail || '') })),
    ...(d.explanations || []).slice(0, 3).map((x) => ({ when: String(x.published || '').slice(0, 10), what: clean(x.headline), sub: `${x.publisher || ''}${x.tone ? `, scored ${x.tone}` : ''}`, url: x.url }))];
  if (!items.length) return '';
  return html`<section class="section" aria-labelledby="dg-h"><div class="section-head"><div><h2 class="t-h2" id="dg-h">What changed lately</h2><p class="section-sub">${clean((d.period || {}).label || '')}</p></div>
    ${miloButton('Ask Milo about this', { ask: `What changed for ${sym} lately, and does it matter?`, context: `${sym}, what changed lately`, symbol: sym })}</div>
    ${items.map((x, i) => html`<div class="ev"><button type="button" class="ev-head" aria-expanded="false" aria-controls="dg-${i}" data-v2-ev><span class="who">${x.when ? shortDate(x.when) : ''}</span><span class="what">${x.what}<small>${x.sub}</small></span><span class="ch"></span>${icon('chev')}</button>
      <div class="ev-body" id="dg-${i}" hidden>${x.url ? html`<p><a class="textlink" href="${x.url}" target="_blank" rel="noopener">Read at the source ${icon('out')}</a></p>` : html`<p>${x.sub}</p>`}</div></div>`)}
    <p class="asof">${clean(d.describes || '')}</p></section>`;
}

/* ---------------- what the company is, and its latest news: first on the page (owner, 2026-10-20) ---------------- */
export function firstSentences(t, n = 2, max = 320) {
  // a full stop ends a sentence only before a space or the end, so a decimal ("$187.99") does not split one
  const parts = String(t || '').match(/(?:[^.!?]|[.!?](?!\s|$))+[.!?]+(?:\s+|$)/g) || [String(t || '')];
  let out = ''; for (const x of parts.slice(0, n)) { if ((out + x).length > max && out) break; out += x; }
  return out.trim();
}
function revenueLine() { return revenueLineFor(D.segments); }
/** "Where its revenue comes from", from the segments payload alone (tests/test_fiscal_periods.py checks its period). */
export function revenueLineFor(s) {
  if (!s || !s.available) return '';
  const t = PER.segmentTables(s).filter((x) => x.metric === 'revenue' && ((x.annual || {}).ends || []).length).sort((a, b) => (a.axis === 'product' ? -1 : 1) - (b.axis === 'product' ? -1 : 1))[0];
  if (!t) return '';
  const ends = t.annual.ends, rows = t.annual.rows, k = ends.map((_, i) => rows.some((r) => isNum(r.values[i]))).lastIndexOf(true); if (k < 0) return '';
  // shares only of the total the same filings report for the same year, and the year named and dated as they do
  // (Handoff 2): it read "of 2026 revenue" for Apple's fiscal 2026, set against the provider's fiscal 2025
  const rep = PER.segmentTotal(t, k, true);
  const c = FV.composition(rows.map((r) => clean(r.member)), rows.map((r) => r.values[k]), rep ? rep.value : null);
  if (!c.rows.length || !c.canShare) return '';
  const base = c.reconciles ? c.total : c.sum, top = c.rows.slice(0, 2).map((r) => `${r.label}, ${num((r.v / base) * 100, 0)}%`);
  return `${top.join('; ')} of revenue in ${PER.inText(PER.segmentPeriod(s, ends[k], true))}, ${t.axis_label.toLowerCase()}.`;
}
/** The revenue mix as a donut (visual update, 2026-11-11, change 11): the same product breakdown, year and reconciliation
 *  as revenueLineFor's sentence, drawn only when its shares are of a total the filings report for that year. */
function revenueMix() {
  const s = D.segments;
  if (!s || !s.available) return null;
  const tb = PER.segmentTables(s).filter((x) => x.metric === 'revenue' && ((x.annual || {}).ends || []).length).sort((a, b) => (a.axis === 'product' ? -1 : 1) - (b.axis === 'product' ? -1 : 1))[0];
  if (!tb) return null;
  const ends = tb.annual.ends, rows = tb.annual.rows, k = ends.map((_, i) => rows.some((r) => isNum(r.values[i]))).lastIndexOf(true);
  if (k < 0) return null;
  const tot = PER.segmentTotal(tb, k, true);
  const c = FV.composition(rows.map((r) => clean(r.member)), rows.map((r) => r.values[k]), tot ? tot.value : null);
  if (c.rows.length < 2 || !c.canShare) return null;
  const base = c.reconciles ? c.total : c.sum, per = PER.segmentPeriod(s, ends[k], true), yr = (per && per.short) || '';
  const top = c.rows.slice(0, 4), other = c.rows.slice(4).reduce((a, r) => a + r.v, 0);
  const parts = [...top.map((r) => ({ label: r.label, v: r.v })), ...(other > 0 ? [{ label: 'Other', v: other }] : [])];
  const axis = String(tb.axis_label || 'by part').toLowerCase();
  return { parts, center: `$${compact(base)}`, sub: yr, words: `Revenue ${axis}, ${PER.inText(per)}: ${parts.map((x) => `${x.label} ${num((x.v / base) * 100, 0)}%`).join(', ')}.`,
    caption: `${axis.charAt(0).toUpperCase()}${axis.slice(1)}, from its filings.` };
}
function about(sym) {
  const t = D.ticker || {}, q = D.quote || {}, prof = (D.session || {}).profile || {};
  const news = t.news || {}, name = q.name || prof.name || sym, fund = isFundHere(sym);
  const summary = clean(prof.summary || '').replace(/^The Company\b/, name);
  const lead = firstSentences(summary);
  const mix = fund ? null : revenueMix(), rev = fund || mix ? '' : revenueLine();
  const ses = ((D.session || {}).session) || {};
  const price = isNum(q.price) ? html`${money(q.price)}${isNum(q.change_pct) ? html`, <span class="${dir(q.change_pct)}">${signed(q.change_pct)}</span> ${ses.is_regular ? 'today' : 'at the last close'}` : ''}<small>US dollars. ${delays.label(q, quoteCtx(D))}</small>` : '';
  const items = [
    ...(summary && summary.length > lead.length + 20 ? [[`${fund ? 'What it is' : 'What it does'}, in full`, html`<p>${summary}</p>${prof.summary_source && prof.summary_source.form_name ? html`<p class="asof">From its ${prof.summary_source.form_name}${prof.summary_source.filed ? `, filed ${fullDate(prof.summary_source.filed)}` : ''}.</p>` : ''}`, '']] : []),
    ...((news.articles || []).length ? [['Latest headlines', html`<ul class="plain">${news.articles.slice(0, 6).map((a) => html`<li><a href="${a.url}" target="_blank" rel="noopener">${clean(a.title)}</a> <span class="t-muted">${a.publisher}, published ${a.age_words || ''}${a.tone && (a.keywords || []).length ? `, ${a.tone} wording` : ''}</span></li>`)}</ul><a class="textlink" href="${hrefFor('news', sym)}">All headlines on News ${icon('out')}</a>`, news.overall_tone || '']] : []),
  ];
  // the share price is the header's, at the display size with its arrow (visual update, 2026-11-11, change 9)
  if (!lead && !items.length && !mix && !price) return '';
  return html`<section class="section about" aria-labelledby="ab-h"><h2 class="t-h2" id="ab-h">${fund ? `What ${name} is` : `What ${name} does`}</h2>
    ${lead ? html`<p class="about-lead">${lead}</p>` : ''}
    <dl class="about-kv">
      ${prof.industry || prof.sector || prof.category ? html`<div><dt>${fund ? 'Kind of fund' : 'Industry'}</dt><dd>${fund ? prof.category || 'Fund' : [prof.industry, prof.sector].filter(Boolean).join(', ')}</dd></div>` : ''}
      ${rev ? html`<div><dt>Where its revenue comes from</dt><dd>${rev}</dd></div>` : ''}
      ${isNum(q.market_cap) && !fund ? html`<div><dt>${term('market cap', 'Market value')}</dt><dd>$${compact(q.market_cap)}</dd></div>` : ''}
    </dl>
    ${mix ? html`${donut(mix.parts, { center: mix.center, sub: mix.sub, label: mix.words })}<p class="asof">${mix.caption}</p>` : ''}
    ${items.length ? html`<div class="more">${items.map(([t1, b, hint]) => html`<details><summary>${t1}<span>${hint ? html`<small>${hint}</small>` : ''}${icon('chev')}</span></summary><div class="inner">${b}</div></details>`)}</div>` : ''}</section>`;
}

/* ---------------- the rest, one step away ---------------- */
function more(sym) {
  const t = D.ticker || {}, q = D.quote || {}, prof = (D.session || {}).profile || {};
  const fil = (t.filings || {}).filings || [];
  const name = q.name || sym, fund = isFundHere(sym);
  // a company's key figures, its bull case and bear case, and its trade setup are on the page itself (Classic's Overview)
  const kv = [['P/E of its holdings', num(q.trailing_pe, 1)], ['Distribution yield', isNum(q.dividend_yield) ? `${num(q.dividend_yield * 100, 2)}%` : 'n/a'], ['52-week range', `${num(q.fifty_two_low)} to ${num(q.fifty_two_high)}`],
    ['Volume', compact(q.volume)], ['Average volume', compact(q.avg_volume)], ['Category', prof.category || 'n/a']];
  const items = [
    ...(fund ? [['Key figures', html`<dl class="kv">${kv.map(([k, v]) => html`<div><dt>${k}</dt><dd>${v}</dd></div>`)}</dl>`, '']] : []),
    ...(fil.length ? [['Recent SEC filings', html`<ul class="plain">${fil.slice(0, 5).map((f) => html`<li><a href="${f.url}" target="_blank" rel="noopener">${f.form}</a> ${clean(f.what)}, filed ${fullDate(f.filed)}</li>`)}</ul>`, `${Math.min(5, fil.length)} newest`]] : []),
  ];
  // nothing to hold (a coin: no fund figures, no SEC filings) is no section: drawn, it was a heading over nothing
  // (investor audit, 2026-10-27)
  if (!items.length) return '';
  return html`<section class="section" aria-labelledby="mr-h"><h2 class="t-h2" id="mr-h">More on ${name}</h2>
    <div class="more">${items.map(([t1, b, hint]) => html`<details><summary>${t1}<span>${hint ? html`<small>${hint}</small>` : ''}${icon('chev')}</span></summary><div class="inner">${b}</div></details>`)}</div></section>`;
}

/** The Weinstein stage for the header, Classic's reading and words; what it means for this symbol opens from it. */
function stageFor(sym) {
  const st = OR.stageWords(D.stage);
  // what it means opens from the label, with the stage rule's replay on history (Classic parity B6c)
  const tested = TR.historyLine('stage');
  if (st) defineLive(`stage:${sym}`, [st.about, tested ? `Replayed on history: ${tested}` : ''].filter(Boolean).join(' '));
  return st;
}
/** The session's phase, for "High today" against "High last session". */
const phase = () => ((D.session || {}).prices || {}).phase || ((D.session || {}).session || {}).phase || '';

/* ---------------- the two analysis views ---------------- */
// Simple analysis waits for the payloads it reads (each has a fallback when it fails), so a sentence never says "no
// history" for a history that has not arrived yet.
function simpleView(sym, c) {
  const level = prefs.knowledge(), label = levelLabel(level);
  if (D.tickerError && !D.ticker) return simpleSection({ sym }, level, { label, error: `The figures behind it did not load: ${clean(String(D.tickerError.message || 'no answer').replace(/\.$/, ''))}. Press Try again on the chart above.` });
  if (!D.ticker || D.session === undefined || D.longterm === undefined || D.earnings === undefined) return simpleSection({ sym }, level, { label, loading: true });
  const F = simpleFacts({ sym, kind: kindOf(sym, D), t: D.ticker, lt: D.longterm, quote: D.quote, session: D.session, earnings: D.earnings, price: c.price, f: c.f, today: c.today });
  D.simpleKey = quoteKey();
  return simpleSection(F, level, { label });
}
/** The one sentence lifted to the top of the page (visual hierarchy review, 2026-11-10, change 5): the simple analysis's
 *  first line ("What's happening?") at Beginner and Intermediate, the "Taken together" synthesis at Advanced. Both
 *  are on the page already, from the same figures; nothing new is said. The simple analysis sat about 1,400px down, so
 *  the first screen had a figure and no finding (directive 04's thirty seconds). Null until the figures arrive. */
function leadLine(sym, c, level) {
  if (level === 'advanced') { const s = synthesisLine(); if (s) return s; }
  if (!D.ticker || D.session === undefined || D.longterm === undefined || D.earnings === undefined) return null;
  const F = simpleFacts({ sym, kind: kindOf(sym, D), t: D.ticker, lt: D.longterm, quote: D.quote, session: D.session, earnings: D.earnings, price: c.price, f: c.f, today: c.today });
  const first = ((simpleAnalysis(F, prefs.knowledge())[0] || [])[1] || [])[0];
  return first ? plainText(first, F) : null;
}
const sayBlock = (t) => html`<p class="ov-say${t ? '' : ' is-loading'}" data-v2-ov-say>${t || ''}</p>`;
const quoteKey = () => JSON.stringify([D.quote && D.quote.price, D.quote && D.quote.change_pct, D.quote && D.quote.delayed_minutes, !!(((D.session || {}).session) || {}).is_regular]);
/** The header's price refreshes every 20 seconds (dossier-frame livePrice). The simple analysis says the same day's
 *  move and the same last trade, so when the quote it was written from has moved on it is redrawn in place: the
 *  section alone, not the page, so the chart and the reader's place are left as they are. */
function refreshSimple(main, sym) {
  if (prefs.level() === 'advanced' || quoteKey() === D.simpleKey) return;
  const sec = $('.ov-simple', main); if (!sec || sec.hasAttribute('aria-busy')) return;
  const c = OR.context({ sym, t: D.ticker || null, fw: D.fwRaw, fwError: D.fwNetError, lt: D.longterm || null, stars: (D.fairValue || {}).stars, fund: isFundHere(sym), advanced: false, phase: phase() });
  const tmp = document.createElement('div'); draw(tmp, simpleView(sym, c));
  if (tmp.firstElementChild) sec.replaceWith(tmp.firstElementChild);
  const say = $('[data-v2-ov-say]', main), t = leadLine(sym, c, prefs.level());
  if (say && t && say.textContent !== t) say.textContent = t;
}
function advancedView(sym, c, fund) {
  return html`${fund ? fourAnswers(sym) : OR.fourQuestions(c)}${fund ? OR.fundRisk(sym, c.f) : ''}
    ${OR.scoreSection(c)}${fund ? '' : OR.keyStats(c)}${OR.casesSection(c)}
    ${fund ? fundRecord(sym) : ''}${combined()}${OR.opticRead(c)}${digest(sym)}${fund ? '' : html`<div data-tc-slot></div>`}${OR.nextSection(c)}${OR.restSection(c)}${D.ticker ? more(sym) : ''}${OR.methodSection(c)}`;
}
const fourAnswers = (sym) => (D.fwError && D.fvError && D.earnError ? failed('The four answers', D.fwError, { retry: 'dossier' }) : answers(sym));
/** The advanced analysis's sections, each with its own Show more below Advanced, in the order Advanced shows them.
 *  One stub opened all of them as one block (about ten sections), which made "Each opens on its own" untrue of the
 *  biggest one (round-one corrections, 2026-11-10). The bull and bear case and the thesis check have stubs of their
 *  own already. A section with nothing to show (no digest, a coin's filings) has no stub, as on Home. The ids are
 *  stable: the journeys and the focus moves name them. */
function advParts(sym, c, fund) {
  const parts = [
    ['adv:questions', fund ? 'Four questions, answered' : 'Four questions, answered separately',
      fund ? 'What it is, how its price has moved, what its holdings cost and what it pays.' : 'The business, the share price, what it costs and the next report, each answered on its own.',
      fund ? html`${fourAnswers(sym)}${OR.fundRisk(sym, c.f)}` : OR.fourQuestions(c)],
    ['adv:score', 'Optic Score', 'The short-term and long-term scores, with the inputs behind each.', OR.scoreSection(c)],
    ...(fund ? [] : [['adv:stats', 'Key statistics', 'Every key figure the feed has for the company.', OR.keyStats(c)]]),
    ...(fund ? [['adv:record', 'The long-term record', 'Returns over one, three, five and ten years.', fundRecord(sym)]] : []),
    ['adv:combined', 'Taken together', "Optic's combined long-term reading of the business, its price and its value.", combined()],
    ['adv:read', "Optic's read", 'The short-term signal score and how its inputs scored.', OR.opticRead(c)],
    ['adv:changed', 'What changed lately', 'What moved in the latest session and the headlines behind it.', digest(sym)],
    ['adv:next', 'What should I look at next?', 'Dates coming up and the next things to check.', OR.nextSection(c)],
    ['adv:rest', 'The rest of this ticker', "One reading from each of Optic's other tabs for it.", OR.restSection(c)],
    ['adv:filings', fund ? 'Key figures and filings' : 'Recent SEC filings', fund ? "The fund's key figures and its latest filings." : 'The latest filings, with links to each.', D.ticker ? more(sym) : ''],
    ['adv:method', 'How this page is built', 'Where the figures come from and the rules that word them.', OR.methodSection(c)],
  ];
  return parts.filter((x) => x[3] !== '').map(([id, title, blurb, body]) => ({ id, title, blurb, body }));
}
/** What Show more opened, with its Show less under it. */
const opened = (id, title, body) => html`<div data-v2-ov-panel="${id}">${body}<p class="sm-less">${lessButton(id, title)}</p></div>`;

// the sticky stack a section scrolls under: the top bar, the Dossier header and the jump strip (ui/sections.js). The
// strip is measured itself: it comes and goes with the view (the advanced one has enough sections for it), and its
// height variable is only updated a frame later.
const cssPx = (name) => parseFloat(getComputedStyle(document.documentElement).getPropertyValue(name)) || 0;
function stack(main) {
  const nav = main.querySelector(':scope > .sec-index:not(.sec-only-bulk)');
  return cssPx('--topbar-h') + cssPx('--dstick-h') + cssPx('--secidx-h') * (nav && getComputedStyle(nav).position === 'sticky' ? 1 : 0);
}

// On a phone at Advanced the sections after the four questions start folded, so the page is a list of headings to
// open (visual hierarchy review, 2026-11-10, change 7, F11: the page was 27,482px on a phone at Advanced). The about
// block, the chart and the four questions stay open; a section the reader opened stays open (ui/sections.js).
const phoneAdv = () => prefs.level() === 'advanced' && matchMedia('(max-width: 640px)').matches;
const phoneFold = (s) => {
  if (!phoneAdv()) return false;
  if (s.matches('.about, .dchart')) return false;
  const an = s.closest('#ov-analysis');
  return !(an && s === an.querySelector(':scope > section.section'));
};

// Investigate this company (Handoff 10): the way into the checklist, after the analysis it goes deeper than. It opens
// the plan; nothing runs and nothing is spent until the reader starts it there.
const investigateEntry = (sym) => html`<section class="section gi-entry" aria-labelledby="gi-entry-h"><h2 class="t-h2" id="gi-entry-h">Investigate this company</h2>
  <p class="section-sub">Six steps, each one Milo answer from figures Optic has already read, with their sources: what it does, financial health, segments, peers, recent events, and risks to check. You choose the steps, and see how much of your Milo allowance they use, before anything runs.</p>
  <a class="btn" href="#/${encodeURIComponent(sym)}/investigate">See the steps</a></section>`;

/* ---------------- the figures (the visual update, 2026-11-11, changes 10 to 12) ----------------
 * "Why does it matter?" as four small figures, each with one line of words: revenue by year, net margin by year, the
 * P/E against its usual and the next report; the revenue mix beside what the company does; estimates against results;
 * and at Intermediate and Advanced the day after each report, who owns it and the bull and bear lines. Every value is
 * one the page already reads (/api/ticker, /api/longterm, /api/fair-value, /api/earnings, /api/segments); a series
 * that did not come back says so where its figure would be. The words the simple analysis said are one row away in
 * More, under its own name. A fund, an index or a coin has no statements to draw, so it keeps the simple analysis. */
const KICK = { rev: 'Why does it matter?', margin: 'How much it keeps', pe: 'What it costs', next: 'What else?' };
const say3 = (level, b, i) => (level === 'beginner' ? b : i);
// a company, or a symbol not yet known to be anything else (the session's profile may not have answered): a fund, an
// index or a coin keeps the simple analysis in words
const companyLike = (sym) => !['fund', 'index', 'crypto'].includes(kindOf(sym, D));
function annual() {
  const t = D.ticker, fn = ((t || {}).company || {}).financials || {};
  if (!fn.available) return [];
  const desc = PER.statementPeriods(t, 'annual'), a = fn.annual || {};
  // the company's own name for each year ("FY26") where the filings give one, else the year its column ends, never a
  // name guessed from a date (core/periods.js)
  return desc.map((d, i) => ({ x: d.short || String(d.end || '').slice(0, 4), title: PER.inText(d), rev: (a.revenue || [])[i], ni: (a.net_income || [])[i] }))
    .filter((r) => r.x && isNum(r.rev) && r.rev > 0).slice(0, 4).reverse();
}
function surpriseRows() {
  const s = (D.earnings || {}).surprise || {};
  return (s.rows || []).filter((r) => isNum(r.eps_reported) || isNum(r.eps_estimate)).slice(0, 8).reverse();
}
const qGroups = (rows) => rows.map((r, i) => { const [q, fy] = String(r.fiscal || '').split(' '); return { x: q || shortDate(r.date), sub: fy && (q === 'Q1' || i === 0) ? fy : '', title: r.fiscal || fullDate(r.date) }; });
const figCard = (k, title, body, line) => html`<section class="ov-fig" aria-labelledby="of-${k}"><p class="ov-fig-k">${KICK[k]}</p><h3 class="ov-fig-h" id="of-${k}">${title}</h3>${body}${line ? html`<p class="ov-fig-c">${line}</p>` : ''}</section>`;
const gone = (what) => html`<p class="ov-fig-none">${what}</p>`;
function figRevenue(F, level) {
  const rows = annual();
  if (rows.length < 2) return figCard('rev', 'Revenue', gone(D.tickerError ? 'The statements did not load.' : 'No yearly revenue came back for it.'), '');
  const g = F.rev;
  const title = isNum(g) ? `Revenue ${g >= 1 ? 'grew' : g <= -1 ? 'fell' : 'was flat'}${Math.abs(g) >= 1 ? ` ${num(Math.abs(g), 0)}%` : ''}` : 'Revenue';
  return figCard('rev', title, html`<div class="chart-slot ov-fig-chart" data-chart="of-rev"></div>`,
    say3(level, 'By fiscal year. Revenue is the money it makes from sales.', F.fyEnd ? `${rows[rows.length - 1].x} to ${shortDate(F.fyEnd)}, ${String(F.fyEnd).slice(0, 4)}.` : 'By fiscal year.'));
}
function figMargin(F, level) {
  const rows = annual().filter((r) => isNum(r.ni));
  if (rows.length < 2) return figCard('margin', 'Net margin', gone('No yearly profit came back for it.'), '');
  const last = rows[rows.length - 1], m = (last.ni / last.rev) * 100;
  return figCard('margin', `Net margin ${F.netFig ? F.netFig.text : `${num(m, 1)}%`}`, html`<div class="chart-slot ov-fig-chart" data-chart="of-margin"></div>`,
    say3(level, m >= 0 ? 'Profit kept from each sales dollar.' : 'It lost money on each sales dollar.', isNum(F.ni) ? `Net income ${F.ni >= 1 ? 'rose' : F.ni <= -1 ? 'fell' : 'was flat'} ${num(Math.abs(F.ni), 1)}%.` : 'Net income over revenue, each year.'));
}
function figPe(F, level) {
  const v = OR.valuationRead(D.longterm);
  if (!v) return figCard('pe', 'P/E', isNum(F.pe) ? html`<p class="ov-fig-big">${num(F.pe, 1)}×</p>` : gone(F.losing ? 'No P/E: it is losing money.' : 'No P/E history came back for it.'), isNum(F.pe) ? 'No record of its usual P/E to compare with.' : '');
  const word = v.tone === 'bad' ? 'above' : v.tone === 'good' ? 'below' : 'near';
  return figCard('pe', `P/E ${word} its usual`, pairBars([{ label: 'Today', v: v.cur, text: `${num(v.cur, 1)}×`, cls: 'gold' }, { label: `Its ${v.years}-year median`, v: v.med, text: `${num(v.med, 1)}×`, cls: 'mute' }], { label: `The P/E today, ${num(v.cur, 1)}, against its ${v.years}-year median, ${num(v.med, 1)}` }),
    say3(level, 'A higher P/E means more good news is already expected.', `${num(Math.abs(v.prem), 0)}% ${v.prem >= 0 ? 'above' : 'below'} its ${v.years}-year median.`));
}
function figNext(F) {
  const st = ((D.fairValue || {}).stars) || {}, r = F.report;
  const stars = st.available && isNum(st.stars) ? html`<p class="ov-fig-c">Optic's star rating: <b>${st.stars} of 5</b>${st.word ? `, ${String(st.word).toLowerCase()}` : ''}.</p>` : '';
  if (!r) return figCard('next', 'Next report', html`${gone('No report date came back yet.')}${stars}`, '');
  return figCard('next', 'Next report', html`<p class="ov-fig-big">${r.days === 0 ? 'Today' : shortDate(r.date)}<small>${r.days === 0 ? '' : `in ${plural(r.days, 'day')}`}</small></p>${stars}`, 'Results can move the price sharply either way.');
}
function figEps(level) {
  const rows = surpriseRows(), s = (D.earnings || {}).surprise || {};
  const body = rows.length < 2 ? gone(D.earnError ? 'The earnings history did not load.' : 'No reported quarters came back for it.')
    : html`<div class="chart-slot ov-fig-chart" data-chart="of-eps"></div>
      <p class="legend-line ov-key"><span><i class="sw hollow s0"></i>Estimate</span><span><i class="sw ov-sw-up"></i>Reported, beat</span>${rows.some((r) => r.beat === false) ? html`<span><i class="sw ov-sw-down"></i>Reported, missed</span>` : ''}${isNum(s.beat_count) ? html`<span>${s.beat_count} of ${rows.length} beats</span>` : ''}</p>`;
  return html`<section class="ov-card" aria-labelledby="oc-eps"><h2 class="t-h3" id="oc-eps">${level === 'beginner' ? 'Earnings against estimates' : 'Earnings against estimates'} <small>last ${rows.length || 8} quarters</small></h2>${body}</section>`;
}
function figReactions() {
  const rows = surpriseRows().filter((r) => isNum(r.next_day_move_pct));
  if (rows.length < 2) return html`<section class="ov-card" aria-labelledby="oc-react"><h2 class="t-h3" id="oc-react">The day after each report</h2>${gone('No day-after moves came back for it.')}</section>`;
  const beats = rows.filter((r) => r.beat === true), fell = beats.filter((r) => r.next_day_move_pct < 0).length;
  return html`<section class="ov-card" aria-labelledby="oc-react"><h2 class="t-h3" id="oc-react">The day after each report</h2><div class="chart-slot ov-fig-chart" data-chart="of-react"></div>
    <p class="ov-fig-c">Next-day move, percent.${beats.length ? ` It fell after ${fell} of ${beats.length} beats.` : ''}</p></section>`;
}
function figOwners() {
  const o = (((D.ticker || {}).company) || {}).ownership || {};
  const inst = isNum(o.institutional_pct_held) ? o.institutional_pct_held * 100 : null, ins = isNum(o.insider_pct_held) ? o.insider_pct_held * 100 : null;
  if (!o.available || (inst === null && ins === null)) return html`<section class="ov-card" aria-labelledby="oc-own"><h2 class="t-h3" id="oc-own">Who owns it</h2>${gone('No holder figures came back for it.')}</section>`;
  const sig = insiderRead(o).headline;
  return html`<section class="ov-card" aria-labelledby="oc-own"><h2 class="t-h3" id="oc-own">Who owns it</h2>
    ${pairBars([{ label: 'Institutions', v: inst, text: `${num(inst, 0)}%`, cls: 'gold' }, { label: 'Insiders', v: ins, text: `${num(ins, 1)}%`, cls: 'mute' }], { max: 100, label: 'Share of the company held by institutions and by insiders' })}
    <p class="ov-fig-c">${sig}</p><p class="asof">Holders' filings, via Yahoo Finance.</p></section>`;
}
/** The bull and bear case as lines with arrows, each opening its evidence (Intermediate; the full section is Advanced's
 *  and one row away at Beginner). The lines are casesSection's own, from the same fixed rules. */
function casesGlance(c) {
  const f = c.f || { pos: [], neg: [] }, sym = c.sym;
  if (!c.t) return '';
  const li = (x, d) => html`<li><span class="mv ${d}"><span class="mv-a" aria-hidden="true">${ARROW[d]}</span><span class="sr">${d === 'up' ? 'For' : 'Against'}: </span></span>${x.view ? html`<a class="textlink" href="${hrefFor(x.view, sym)}">${x.text}</a>` : html`<span>${x.text}</span>`}</li>`;
  return html`<section class="ov-card" data-v2-ov-panel="cases" aria-labelledby="cs-h"><h2 class="t-h3" id="cs-h">Bull case and bear case <small>${f.pos.length} for, ${f.neg.length} against</small></h2>
    ${f.pos.length || f.neg.length ? html`<ul class="cs-glance">${f.pos.map((x) => li(x, 'up'))}${f.neg.map((x) => li(x, 'down'))}</ul>` : html`<p class="t-muted">No point for or against stands out in the data Optic holds. That is not the same as no risk.</p>`}
    <p class="asof">By fixed rules; each line opens its evidence.</p></section>`;
}
function figuresView(sym, c, level, fund) {
  if (fund || !companyLike(sym)) return level === 'advanced' ? '' : simpleView(sym, c);
  // while the figures load, or when they failed, Intermediate's bull and bear case keeps its place (empty until the
  // figures arrive), as it had before the figures
  // what the company does is said whether or not the figures came, as every level has said it
  const casesHeld = level === 'intermediate' ? html`<div data-v2-ov-panel="cases">${OR.casesSection(c)}</div>` : '';
  const aboutHeld = level === 'advanced' ? '' : html`<div class="ov-row2">${about(sym)}</div>`;
  if (D.tickerError && !D.ticker) return level === 'advanced' ? '' : html`${aboutHeld}${simpleView(sym, c)}${casesHeld}`;
  if (!D.ticker || D.longterm === undefined || D.earnings === undefined || D.session === undefined) return html`<div class="ov-figs is-loading" role="status" aria-label="Loading the figures for ${sym}">${skeleton('lines', 3)}</div>${aboutHeld}${casesHeld}`;
  const F = simpleFacts({ sym, kind: kindOf(sym, D), t: D.ticker, lt: D.longterm, quote: D.quote, session: D.session, earnings: D.earnings, price: c.price, f: c.f, today: c.today });
  return html`<div class="ov-figs">${figRevenue(F, level)}${figMargin(F, level)}${figPe(F, level)}${figNext(F)}</div>
    ${level === 'advanced' ? '' : html`<div class="ov-row2">${about(sym)}${level === 'beginner' ? figEps(level) : casesGlance(c)}</div>`}
    ${level === 'beginner' ? '' : html`<div class="ov-row3">${figEps(level)}${figReactions()}${figOwners()}</div>`}`;
}
function mountFigures(main) {
  const rows = annual(), q = surpriseRows(), rq = q.filter((r) => isNum(r.next_day_move_pct));
  // a year's revenue in whole billions over its bar ("$479B"), as the prototype labels them; the exact figure is in the
  // tip and on Financials. The small figures carry no value axis: each bar states its own value.
  const usd = (v) => (Math.abs(v) >= 1e9 ? `$${num(v / 1e9, Math.abs(v) >= 1e11 ? 0 : 1)}B` : `$${compact(v)}`), none = () => '';
  const H = (w) => Math.round(Math.max(130, Math.min(170, w * 0.6)));
  mountCharts(main, {
    'of-rev': (w) => groupedBars(rows.map((r) => ({ x: r.x, title: r.title })), [{ name: 'Revenue', cls: 'gold', values: rows.map((r) => r.rev) }],
      { w, h: H(w), fmt: usd, axisFmt: none, valueLabels: 'all', tickCount: 2, labelWidth: 30, label: 'Revenue by fiscal year', pad: { l: 4, r: 4 } }),
    'of-margin': (w) => { const m = rows.filter((r) => isNum(r.ni)); return groupedBars(m.map((r) => ({ x: r.x, title: r.title })), [{ name: 'Net margin', cls: 'gold', values: m.map((r) => (r.ni / r.rev) * 100) }],
      { w, h: H(w), fmt: (v) => `${num(v, 1)}%`, axisFmt: none, valueLabels: 'all', tickCount: 2, labelWidth: 30, label: 'Net margin by fiscal year', pad: { l: 4, r: 4 } }); },
    'of-eps': (w) => groupedBars(qGroups(q), [
      { name: "Analysts' estimate", cls: 's0', hollow: true, values: q.map((r) => r.eps_estimate) },
      { name: 'Reported EPS', clsOf: (i) => (q[i].beat === true ? 'upb' : q[i].beat === false ? 'downb' : 'flatb'), values: q.map((r) => r.eps_reported) }],
      { w, h: Math.round(Math.max(150, Math.min(190, w * 0.4))), fmt: (v) => `$${num(v, 2)}`, axisFmt: (v) => `$${num(v, 2)}`, tickCount: 2, label: 'Earnings per share against the estimate, by quarter', labelWidth: 30 }),
    'of-react': (w) => groupedBars(qGroups(rq), [{ name: 'Next-day move', clsOf: (i) => (rq[i].next_day_move_pct > 0 ? 'upb' : rq[i].next_day_move_pct < 0 ? 'downb' : 'flatb'), values: rq.map((r) => r.next_day_move_pct) }],
      { w, h: Math.round(Math.max(150, Math.min(190, w * 0.4))), fmt: (v) => signed(v, 1, ''), axisFmt: none, valueLabels: 'all', tickCount: 2, label: 'Share price move the day after each report, percent', labelWidth: 30 }),
  });
}

/* ---------------- page ---------------- */
// Where focus is when the page redraws (a redraw comes whenever one of its reads lands, so it can fall between any two key
// presses): on a Show more or a Show less, or on the heading Show more moved focus to. Each is found again in the new
// page, so a keyboard reader's place is never lost to data arriving (the keyboard journey, gauntlet round three).
function sectionFocusKey(el) {
  const sm = el.dataset.v2ShowMore, sl = el.dataset.v2ShowLess;
  if (sm) return `sm:${sm}`;
  if (sl) return `sl:${sl}`;
  if (el.getAttribute('tabindex') !== '-1') return '';
  if (el.id) return `hd:${el.id}`;
  const box = el.closest('[data-v2-ov-panel]');
  return box ? `ph:${box.dataset.v2OvPanel}` : '';
}
function sectionFocusEl(key, main) {
  const at = key.indexOf(':'), kind = key.slice(0, at), id = key.slice(at + 1);
  if (kind === 'sm') return $(`[data-v2-show-more="${id}"]`, main);
  if (kind === 'sl') return $(`[data-v2-show-less="${id}"]`, main);
  if (kind === 'hd') return document.getElementById(id);
  if (kind === 'ph') { const box = $(`[data-v2-ov-panel="${id}"]`, main); return box && ($('h2', box) || box); }
  return null;
}
function paint(main, sym) {
  if (!live) return;
  const swapped = advMoved; advMoved = false;
  // The level decides what the Overview shows (2026-11-09, decision card B: no View setting or "Show advanced
  // analysis" here any more). Beginner and Intermediate read the simple analysis, with each advanced section a Show
  // more away; Advanced, the advanced one.
  const level = prefs.level();
  const mode = level === 'advanced' ? 'advanced' : 'simple';
  const keepFocus = document.activeElement && main.contains(document.activeElement) ? document.activeElement : null;
  // the page's heading, focused on arrival for a screen reader, keeps focus through the redraws as data arrives
  const key = keepFocus && (keepFocus.dataset.v2Answer || keepFocus.dataset.v2Range || keepFocus.dataset.v2Watch || (keepFocus.dataset.v2Level ? `lv:${keepFocus.dataset.v2Level}` : '') || (keepFocus.tagName === 'H1' ? 'h1' : '') || sectionFocusKey(keepFocus));
  // what the reader opened stays open while later data arrives
  const openDetails = $$('details[open] summary', main).map((x) => x.textContent.trim());
  const openEvs = $$('[data-v2-ev][aria-expanded="true"]', main).map((x) => x.getAttribute('aria-controls'));
  const scrollY = window.scrollY;
  // where the analysis area began on screen before a swap: a reader reading inside it is shown the new view from its
  // start, and one above it stays where they are
  const before = swapped ? $('#ov-analysis', main) : null, anchor = before ? before.getBoundingClientRect().top : null, wasTop = before ? stack(main) : 0;
  const fund = isFundHere(sym);
  const c = OR.context({ sym, t: D.ticker || null, fw: D.fwRaw, fwError: D.fwNetError, lt: D.longterm || null, stars: (D.fairValue || {}).stars, fund, advanced: mode === 'advanced', phase: phase() });
  // No quote and no price history, both "not found": the symbol is not listed, and the page says that once. Drawn in
  // full it went on to a red "price history did not load, Try again" and four "Insufficient Data" verdicts for a
  // symbol that does not exist (investor audit, 2026-10-27).
  const unlisted = !!(D.quoteError && !D.quote && D.quoteError.kind === 'notfound' && D.tickerError && D.tickerError.kind === 'notfound' && !D.ticker);
  if (unlisted) {
    draw(main, html`<div class="dstick has-tools">${frameHeader(sym, D, 'overview', { stage: () => stageFor(sym), level })}${frameTabs(sym, 'overview', { fund: isFund(D) })}</div>
      ${empty(`Optic has no listing for ${sym}`, 'No quote and no price history came back for this symbol. It may be misspelled, delisted, or listed outside the US under another form.', html`<div class="cluster"><button type="button" class="btn btn-primary btn-sm" data-v2-open-palette>Search for the company</button><a class="btn btn-sm" href="#/">Go to Home</a></div>`)}`);
    return;
  }
  // The level matrix for the Overview (workflow map section C, three levels). Beginner: the simple Overview, the quote,
  // the past year's chart, Watch and Ask Milo. Intermediate: adds the bull and bear case, the thesis check (to read;
  // writing it is one Show more away), Alert and Compare. Advanced: the advanced analysis, thesis edits, Export and
  // every panel the Overview had. A panel a level leaves out is listed with Show more. Figures, caveats and the
  // disclaimer are the same at every level: the header, the about block, the chart and the notices are never trimmed.
  const has = (id) => level === 'advanced' || OPEN.has(id);
  const adv = mode === 'advanced';
  const cases = !adv && (level === 'intermediate' || OPEN.has('cases'));
  // the thesis check is one row away below Advanced since the visual update (2026-11-11), as the prototype lists it
  const thesisShown = adv || OPEN.has('thesis');
  setThesisEdit(level === 'advanced' || OPEN.has('thesis:edit'), moreButton('thesis:edit', 'Your thesis check', { label: 'Show more' }),
    level !== 'advanced' && OPEN.has('thesis:edit') ? lessButton('thesis:edit', 'Your thesis check') : '');
  // the advanced sections are read with the advanced context (its longer list of dates ahead), as Advanced reads them
  const parts = adv ? [] : advParts(sym, { ...c, advanced: true }, fund);
  const company = !fund && companyLike(sym);
  const out = [
    ...(company && !adv && !OPEN.has('words') ? [['words', 'Simple analysis', 'What is happening, why it matters and what else to know, in words.']] : []),
    ...parts.filter((x) => !OPEN.has(x.id)).map((x) => [x.id, x.title, x.blurb]),
    ...(adv || cases || level === 'intermediate' ? [] : [['cases', 'Bull and bear case', 'The strongest arguments on each side, from the figures on this page.']]),
    ...(thesisShown ? [] : [['thesis', 'Your thesis check', 'Write down why you are interested and what would change your mind; Optic checks it each visit.']]),
    ...(has('investigate') ? [] : [['investigate', 'Investigate this company', 'Six steps, each one Milo answer from figures Optic has already read.']]),
    ...(has('timeline') ? [] : [['timeline', 'Company events', 'Reports, filings, dividends and other dated events for the company.']]),
  ].map(([id, title, blurb]) => ({ id, title, blurb }));
  // the level control on the tabs row, right-aligned (visual hierarchy review, 2026-11-10, change 3): it shared a row
  // with the Milo bar at y 280 to 340, so neither led; the bar now has its row to itself
  draw(main, html`<div class="dstick has-tools">${frameHeader(sym, D, 'overview', { stage: () => stageFor(sym), level })}${frameTabs(sym, 'overview', { fund: isFund(D) })}${levelControl({ id: 'ov-lc' })}</div>
    ${sayBlock(leadLine(sym, c, level))}
    <div class="page-lead ov-lead" data-v2-level-now="${level}">${miloPrompt(stockAsk(sym))}</div>
    ${D.quoteError && !D.quote ? (D.quoteError.kind === 'notfound' ? empty(`Optic has no listing for ${sym}`, 'No quote came back for this symbol. It may be misspelled, delisted, or listed outside the US under another form.', html`<button type="button" class="btn btn-sm" data-v2-open-palette>Search for the company</button>`) : failed(`${sym}'s quote`, D.quoteError, { retry: 'dossier' })) : ''}
    ${((D.framework || {}).freshness || {}).state === 'stale' ? staleLine({ text: clean(D.framework.freshness.text) }) : ''}
    ${adv || !company ? about(sym) : ''}
    <section class="section dchart" aria-labelledby="py-h">${D.tickerError ? failed('The price history', D.tickerError, { retry: 'dossier' }) : chartBlock(sym)}</section>
    <div class="ov-analysis" id="ov-analysis" data-v2-analysis="${mode}" ${swapped ? 'data-swapped' : ''}>${adv ? html`${figuresView(sym, c, level, fund)}${advancedView(sym, c, fund)}` : figuresView(sym, c, level, fund)}</div>
    ${company && !adv && OPEN.has('words') ? opened('words', 'Simple analysis', simpleView(sym, c)) : ''}
    ${parts.filter((x) => OPEN.has(x.id)).map((x) => opened(x.id, x.title, x.body))}
    ${cases && level !== 'intermediate' ? opened('cases', 'Bull and bear case', OR.casesSection(c)) : ''}
    ${cases && level === 'intermediate' && !company ? html`<div data-v2-ov-panel="cases">${OR.casesSection(c)}</div>` : ''}
    ${!adv && thesisShown ? opened('thesis', 'Your thesis check', html`<div data-tc-slot></div>`) : ''}
    ${has('investigate') ? (adv ? investigateEntry(sym) : opened('investigate', 'Investigate this company', investigateEntry(sym))) : ''}
    ${has('timeline') ? (phoneAdv() ? html`<details class="ov-tl-fold"><summary>Company events</summary><div data-tl-slot></div></details>` : adv ? html`<div data-tl-slot></div>` : opened('timeline', 'Company events', html`<div data-tl-slot></div>`)) : ''}
    ${moreList(out, { heading: `More on ${sym}`, screen: 'overview' })}
    <p class="sr" role="status" data-v2-analysis-status></p>
    <p class="asof disclaimer">${clean((D.ticker || {}).disclaimer || 'Not financial advice. For research and education only.')}</p>`);
  mountThesis(main, sym, () => D);   // the thesis check: one node for the visit, so a half-typed note survives this redraw and a swap
  mountTimeline(main, sym);   // the company's events (Handoff 9): one node for the visit, read once /api/ticker settles
  if (D.ticker) mountChart(main, sym);
  mountFigures(main);
  $$('details summary', main).forEach((x) => { if (openDetails.includes(x.textContent.trim())) x.parentElement.open = true; });
  openEvs.forEach((id) => { const b = $(`[aria-controls="${id}"]`, main); const body = document.getElementById(id); if (b && body) { b.setAttribute('aria-expanded', 'true'); body.hidden = false; } });
  if (Math.abs(window.scrollY - scrollY) > 2) window.scrollTo(0, scrollY);
  if (swapped) {
    // after ui/sections.js has redrawn its strip for the new view (its observer's microtask comes first), and before
    // the browser draws a frame, so the new view is never seen in the wrong place
    queueMicrotask(() => {
      const now = $('#ov-analysis', main), top = stack(main);
      if (now && anchor !== null && anchor < wasTop) window.scrollTo(0, Math.max(0, window.scrollY + now.getBoundingClientRect().top - top - 8));
    });
    // said once the new view is in the page, so a screen reader hears what changed and focus stays on the button
    const st = $('[data-v2-analysis-status]', main);
    setTimeout(() => { if (st && st.isConnected) st.textContent = `Showing the ${mode} analysis.`; }, 60);
  }
  if (key) {
    const el = sectionFocusEl(key, main) || (key.startsWith('lv:') ? $(`[data-v2-level="${key.slice(3)}"]`, main) : key === 'h1' ? $('h1', main) : $(`[data-v2-answer="${key}"],[data-v2-range="${key}"],[data-v2-watch="${key}"]`, main));
    if (el) { if (key === 'h1') el.setAttribute('tabindex', '-1'); else if (key.startsWith('ph:') || key.startsWith('hd:')) el.setAttribute('tabindex', '-1'); el.focus({ preventScroll: true }); }
  }
}

export async function render(main, route) {
  live = true; OPEN.clear();
  const sym = route.symbol, visit = ++VISIT;
  D = { sym, visit };
  const mine = () => live && D.visit === visit;
  // data_as_of: when the company data was read, so the server's stale-context line can fire, as Classic's does (Phase 09, B11)
  provideContext(() => ({ view: 'overview', ticker: sym, data_as_of: (D.ticker || {}).generated_at || null, quote: FIG.quoteForMilo(D.quote), figures: FIG.forMilo((D.ticker || {}).figures), verdict: (D.ticker || {}).verdict, company: FIG.companyForMilo((D.ticker || {}).company, (D.ticker || {}).figures), news: (D.ticker || {}).news, framework: D.framework, fair_value: D.fairValue, earnings: D.earnings, digest: D.digest, stage: D.stage && D.stage.available ? { stage: D.stage.stage, name: D.stage.name, transition: D.stage.transition_short } : null, thesis_check: thesisContext() }));
  document.title = `${sym} Dossier, Optic`;
  if (lp) lp.stop();
  lp = livePrice(main, route.symbol, () => D, 'overview', { stage: () => stageFor(sym), onQuote: () => { if (mine()) refreshSimple(main, sym); } });
  if (unPrefs) unPrefs();
  // "Show advanced analysis" here or Settings' "How much each page shows" (density) swaps the view; the knowledge
  // level, from anywhere, rewords the simple analysis
  unPrefs = prefs.onChange((what) => {
    if (!mine()) return;
    // the level, from this page's control or anywhere else: the panels and the words follow it, and what Show more
    // opened closes (it was opened past the old level). The View setting no longer changes this page.
    if (what === 'knowledge' || what === 'knowledge-synced') { OPEN.clear(); advMoved = true; paint(main, sym); }
  });
  paint(main, sym);
  wire(main);
  // the strip floats in only past the header, and Expand all, Collapse all and Panels are in the header's More (hierarchy
  // change 4)
  sections(main, 'overview', { float: true, bulkIn: '.dhead .acts-more .menu-body', folded: phoneFold, norm: (t) => { const n = ((main.querySelector('.dhead .name span') || {}).textContent || '').trim(); return n ? t.split(n).join('the company') : t; } });   // folds, Expand all, Panels (Classic parity B3)
  const enc = encodeURIComponent(sym);
  const step = (p, ok, bad) => { p.then((d) => { if (mine()) ok(d); }, (e) => { if (mine()) bad(e); }).finally(() => { if (mine()) paint(main, sym); }); };
  // A copy kept past its time is drawn at once and asked for again behind it; the fresh one is drawn when it lands. It
  // never was: a company opened earlier showed its old figures until a reload (BUG-065, Phase 10)
  const fresh = (url, opts, ok, bad) => step(api.get(url, { ...opts, onUpdate: (d) => { if (mine()) { ok(d); paint(main, sym); } } }), ok, bad);
  // `unreachable` is the source failing, not the symbol being unknown: read as one, a feed outage said "Optic has no
  // listing for NVDA" (investor audit, 2026-10-27). The symbol joins the recents once a quote confirms it: kept from
  // the first paint, a mistyped ZZZZQ whose quote timed out stayed, and a guest's Home linked its panels to it.
  fresh(`/api/quote/${enc}`, { ttl: 20000, timeout: 15000 }, (d) => { if (d && d.available !== false) { D.quote = fresher(D.quote, d.quote || d); store.pushRecent(sym); } else if (d && d.unreachable) D.quoteError = new api.ApiError('server', 503, `The quote source did not answer for ${sym}`); else { D.quoteError = new api.ApiError('notfound', 404, `No quote for ${sym}`); store.forgetRecent(sym); } }, (e) => { D.quoteError = e; });
  fresh(`/api/session/${enc}`, { ttl: 60000 }, (d) => { D.session = d; learn(sym, { session: d, quote: D.quote }); }, () => { D.session = null; });
  // the company's events (Handoff 9) are read once these figures have arrived or failed: never alongside them
  fresh(`/api/ticker/${enc}?max_expiries=4&macro=true`, { ttl: 120000, timeout: 60000 }, (d) => {
    D.ticker = d; if (d.quote) D.quote = fresher(D.quote, d.quote);
    if (d.data_caveat) D.freshText = clean(String(d.data_caveat).split(/(?<=\.)\s/)[0]);   // the delay; Greeks and Black-Scholes belong to Options
    startTimeline(sym);
  // started on every answer: a 404 here is the price feed saying "No price data found" (an outage on a listed symbol;
  // an unknown one never reaches this page), and skipping the start left "Loading company events" on screen for good
  // (Pass 2 workflow walk, 2026-11-17)
  }, (e) => { D.tickerError = e; startTimeline(sym); });
  fresh(`/api/framework/${enc}?mode=combined`, { ttl: 300000, timeout: 60000 }, (d) => { D.fwRaw = d; D.framework = d.available === false ? null : d; if (d.available === false) D.fwError = new api.ApiError('notfound', 404, d.reason || 'No framework read'); }, (e) => { D.fwError = e; D.fwNetError = e; D.fwRaw = null; D.framework = {}; });
  fresh(`/api/fair-value/${enc}`, { ttl: 600000, timeout: 30000 }, (d) => { D.fairValue = d; }, (e) => { D.fvError = e; D.fairValue = {}; });
  fresh(`/api/longterm/${enc}?indices=false`, { ttl: 600000, timeout: 45000 }, (d) => { D.longterm = d; }, () => { D.longterm = {}; });
  fresh(`/api/earnings/${enc}`, { ttl: 600000, timeout: 45000 }, (d) => { D.earnings = d; }, (e) => { D.earnError = e; D.earnings = {}; });
  fresh(`/api/digest/${enc}`, { ttl: 300000, timeout: 30000 }, (d) => { D.digest = d; }, () => { D.digest = null; });
  fresh(`/api/segments/${enc}`, { ttl: 600000, timeout: 60000 }, (d) => { D.segments = d; }, () => { D.segments = null; });
  // the chart's ex-dividend and split marks (Classic's extras), and the header's Weinstein stage: both free reads
  fresh(`/api/extras/${enc}?benchmark=SPY`, { ttl: 600000, timeout: 30000 }, (d) => { D.extras = d; }, () => { D.extras = null; });
  // a failed stage read is asked once more after half a minute, as Classic asks again on its next paint: a missing
  // stage is otherwise silent, where a missing grade says so
  const stageRead = (tries) => fresh(`/api/stage?symbol=${enc}`, { ttl: 1800000, timeout: 45000 }, (d) => { D.stage = d; },
    () => { D.stage = null; if (tries > 0) setTimeout(() => { if (mine()) stageRead(tries - 1); }, 30000); });
  stageRead(1);
  TR.load().then(() => { if (mine() && D.stage) stageFor(sym); });   // the stage's explanation adds what history says (B6c)
  // a question asked from this page's prompt before signing in: Milo asks it now (ui/miloprompt.js)
  resumePrompt('overview', sym);
}

export function dispose() { if (lp) { lp.stop(); lp = null; } if (unPrefs) { unPrefs(); unPrefs = null; } live = false; disposeThesis(); disposeTimeline(); drawer.close({ silent: true }); }

// once per page element: Try again renders into the same element, and a second listener made one press of "Show
// advanced analysis" swap the view twice, back to where it was. Handlers read the visit's symbol, not a captured one.
function wire(main) {
  if (main.dataset.v2Wired) return;
  main.dataset.v2Wired = '1';
  main.addEventListener('click', (e) => {
    const sym = D.sym;
    const r = e.target.closest('[data-v2-range]');
    if (r) { range = r.dataset.v2Range; paint(main, sym); return; }
    if (e.target.closest('[data-v2-mp-ask]')) { askPrompt(() => stockAsk(sym), e.target.closest('[data-v2-mp-ask]')); return; }
    const more = e.target.closest('[data-v2-show-more]');
    if (more) {
      const id = more.dataset.v2ShowMore; OPEN.add(id); paint(main, sym);
      const to = { words: '#sa-h', cases: '[data-v2-ov-panel="cases"] h2', thesis: '#tc-h', 'thesis:edit': '#ov-thesis [data-tc-start], #ov-thesis [data-tc-edit]', investigate: '#gi-entry-h', timeline: '#tl-h' }[id];
      // an advanced section's heading, or its block when it has none (a fund's four answers are a grid of buttons)
      const box = id.startsWith('adv:') ? $(`[data-v2-ov-panel="${id}"]`, main) : null;
      // focus moves into what opened (the keyboard journey relies on it); ui/showmore.js scrolls there smoothly first
      const el = box ? $('h2', box) || box : to && $(to, main); if (el) { if (!el.matches('button, a')) el.setAttribute('tabindex', '-1'); revealOpened(el); }
      const st = $('[data-v2-analysis-status]', main); if (st) setTimeout(() => { if (st.isConnected) st.textContent = 'Opened. Your level is unchanged.'; }, 60);
      return;
    }
    const less = e.target.closest('[data-v2-show-less]');
    if (less) {
      // that panel only closes and goes back to the list; focus goes back to its Show more, so a keyboard reader is
      // where they were before they opened it. The level is not touched.
      const id = less.dataset.v2ShowLess; OPEN.remove(id); paint(main, sym);
      revealOpened($(`[data-v2-show-more="${id}"]`, main));
      const st = $('[data-v2-analysis-status]', main); if (st) setTimeout(() => { if (st.isConnected) st.textContent = 'Closed. Your level is unchanged.'; }, 60);
      return;
    }
    const a = e.target.closest('[data-v2-answer]');
    if (a) {   // a fund's answers (a company's four questions carry their own folds)
      const k = a.dataset.v2Answer;
      const titles = { trend: 'How has the share price moved?' };
      if (isFundHere(sym)) Object.assign(titles, { quality: 'What is it?', price: 'What do its holdings cost?', next: 'What does it pay?' });
      drawer.open({ kicker: `${sym}, evidence and method`, title: titles[k], opener: a,
        body: html`${evidence(k, sym)}${miloButton('Ask Milo about this', { ask: k === 'trend' ? `How has ${sym}'s share price moved?` : `${titles[k].replace('?', '')}, for ${sym}?`, context: `${sym}, ${titles[k]}`, symbol: sym })}` });
      return;
    }
    const evb = e.target.closest('[data-v2-ev]');
    if (evb) {
      const open = evb.getAttribute('aria-expanded') === 'true';
      evb.setAttribute('aria-expanded', String(!open));
      const b = document.getElementById(evb.getAttribute('aria-controls')); if (b) b.hidden = open;
    }
  });
}

export const retry = { dossier: (main, route) => { api.invalidate(`/api/quote/${route.symbol}`); api.invalidate(`/api/ticker/${route.symbol}`); render(main, route); } };
