"use strict";
// Tick replay client: home (quick start, record, accounts), chart panes with forming candles, one-click panel
// with lot calculator, depth-of-market ladder, terminal (trade, history, experts, journal), evaluation.
const $ = (id) => document.getElementById(id);
const TFS = [[5, "S5"], [15, "S15"], [30, "S30"], [60, "M1"], [120, "M2"], [300, "M5"], [600, "M10"],
  [900, "M15"], [1800, "M30"], [3600, "H1"], [14400, "H4"]];
const ZONES = ["Europe/Berlin", "Europe/London", "America/New_York", "America/Chicago", "UTC", "Asia/Tokyo",
  "Asia/Hong_Kong", "Australia/Sydney"];
let fmtT, fmtTS, fmtD, fmtDay, fmtCal, TZ = "Europe/Berlin";
function setTz(tz) {
  TZ = tz;
  fmtT = new Intl.DateTimeFormat("de-DE", { timeZone: tz, hour: "2-digit", minute: "2-digit" });
  fmtTS = new Intl.DateTimeFormat("de-DE", { timeZone: tz, hour: "2-digit", minute: "2-digit", second: "2-digit" });
  fmtD = new Intl.DateTimeFormat("de-DE", { timeZone: tz, weekday: "short", day: "2-digit", month: "2-digit", year: "numeric" });
  fmtDay = new Intl.DateTimeFormat("en-CA", { timeZone: tz });
  fmtCal = new Intl.DateTimeFormat("de-DE", { timeZone: tz, weekday: "short", day: "2-digit", month: "2-digit" });
}
setTz(TZ);
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const C = { up: css("--up"), dn: css("--dn"), dim: css("--dim"), line: css("--line"), text: css("--text"),
  acc: css("--acc"), blue: css("--blue"), bg: css("--bg"), warn: css("--warn") };

let META = null, SID = null, WS = null, ST = null, SESSION_SYMS = [];
const sel = new Set();            // accounts that receive hand orders
let logLines = [], ocMode = "lots", OCTEXT = "";

function el(tag, props = {}, kids = []) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "text") e.textContent = v; else if (k === "html") e.innerHTML = v;
    else if (k.startsWith("on")) e[k] = v; else if (k in e) e[k] = v; else e.setAttribute(k, v);
  }
  for (const c of [].concat(kids)) if (c) e.append(c);
  return e;
}
const digits = (sym) => META.symbols[sym].digits;
const roundTo = (p, sym) => +p.toFixed(digits(sym));
const money = (v, d = 2) => v == null ? "" : v.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
const cls = (v) => v > 0 ? "up" : v < 0 ? "dn" : "";
const num = (v, d = 2) => v == null ? "–" : v.toFixed(d);
const sgn = (v, d = 2) => v == null ? "–" : (v > 0 ? "+" : "") + v.toFixed(d);
const send = (o) => WS && WS.readyState === 1 && WS.send(JSON.stringify(o));
async function api(path, body, method) {
  const r = await fetch(path, body || method ? { method: method || "POST", headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined } : undefined);
  const j = await r.json(); if (!r.ok) throw new Error(j.detail || r.statusText); return j;
}


// chart panes: see chart.js (class Chart, objects, indicators)
function resizeAll() { for (const c of charts) c.resize(); drawDom(); }
window.addEventListener("resize", () => { resizeAll(); drawCurve(); });

function savePanes() { localStorage.setItem("tr_panes", JSON.stringify(charts.map((c) => ({ sym: c.sym, tf: c.tf })))); }
function markTf() {
  for (const x of document.querySelectorAll("[data-tf]")) x.classList.toggle("on", !!ACTIVE && +x.dataset.tf === ACTIVE.tf);
}
function setActive(c) {
  if (ACTIVE === c) return;
  const symChanged = !ACTIVE || ACTIVE.sym !== c.sym;
  ACTIVE = c;
  for (const x of charts) x.root.classList.toggle("active", x === c);
  activeChanged(symChanged);
}
function activeChanged(symChanged) {
  if (!ACTIVE) return;
  markTf();
  if (symChanged) clearLevels(); else levelsChanged();
  drawDom();
}
function setLayout(n, saved) {
  while (charts.length > n) charts.pop().root.remove();
  while (charts.length < n) {
    const i = charts.length, s = saved && saved[i];
    const c = new Chart(s ? s.sym : SESSION_SYMS[i % SESSION_SYMS.length],
      s ? s.tf : TF_CYCLE[Math.floor(i / SESSION_SYMS.length) % TF_CYCLE.length]);
    charts.push(c); $("charts").append(c.root); c.load();
  }
  const g = $("charts");
  g.style.gridTemplateColumns = n === 4 ? "1fr 1fr" : `repeat(${n}, 1fr)`; g.style.gridTemplateRows = n === 4 ? "1fr 1fr" : "1fr";
  for (const b of document.querySelectorAll("[data-layout]")) b.classList.toggle("on", +b.dataset.layout === n);
  if (!charts.includes(ACTIVE)) { ACTIVE = null; setActive(charts[0]); }
  savePanes(); expKey = "";
  requestAnimationFrame(resizeAll);
}
function initPanes() {
  let saved = null;
  try { saved = JSON.parse(localStorage.getItem("tr_panes") || "null"); } catch (e) { saved = null; }
  const ok = Array.isArray(saved) && saved.length && saved.every((p) => SESSION_SYMS.includes(p.sym) && TFS.some(([s]) => s === p.tf))
    && SESSION_SYMS.every((s) => saved.some((p) => p.sym === s) || saved.length >= 4);
  setLayout(ok ? saved.length : Math.min(2, SESSION_SYMS.length), ok ? saved : null);
}
for (const b of document.querySelectorAll("[data-layout]")) b.onclick = () => ST && setLayout(+b.dataset.layout);

// ------------------------------------------------------------------ one-click panel and levels
const fv = (id) => $(id).value === "" ? null : +$(id).value;
function levels() {
  return { kind: $("kind").value, entry: fv("entry"), sl: fv("sl"), tp: fv("tp"), sldist: fv("sldist"),
    tpdist: fv("tpdist"), size: fv("ocsize") };
}
function plan(side, a, ov) {                   // what a click on BUY / SELL (or on the ladder: ov) would send for account a
  const sym = ACTIVE.sym, q = ST.quotes[sym]; if (!q) return null;
  const t = levels(), kind = ov ? ov.kind : t.kind, entry = ov ? ov.entry : t.entry;
  const ref = kind === "market" ? (side > 0 ? q[1] : q[0]) : entry;
  if (ref == null) return { err: "set an entry price for a pending order" };
  const sl = !ov && t.sl != null ? t.sl : (t.sldist ? roundTo(ref - side * t.sldist, sym) : null);
  const tp = !ov && t.tp != null ? t.tp : (t.tpdist ? roundTo(ref + side * t.tpdist, sym) : null);
  if (sl != null && (ref - sl) * side <= 0) return { err: "stop is on the wrong side" };
  const out = { kind, entry, ref, sl, tp, lots: null, riskPct: null };
  if (a) {
    const spec = META.symbols[sym], val = spec.contract * META.usd_per[spec.quote] / META.usd_per[a.currency];
    if (ocMode === "risk") {
      if (sl == null) return { err: "risk sizing needs a stop: set SL dist or press S on the chart, or switch to lots" };
      out.riskPct = t.size || a.risk_pct;
      out.lots = Math.floor(a.balance * out.riskPct / 100 * a.multiplier / (Math.abs(ref - sl) * val) / 0.01 + 1e-9) * 0.01;
    } else {
      out.lots = t.size;
      if (sl != null) out.riskPct = Math.abs(ref - sl) * val * t.size / a.balance * 100;
    }
  }
  return out;
}
function renderOneClick() {
  if (!ST || !ACTIVE) return;
  const q = ST.quotes[ACTIVE.sym], dg = digits(ACTIVE.sym);
  const parts = [];
  for (const a of ST.accounts) {
    if (!sel.has(a.id)) continue;
    const p = plan(1, a); if (!p) continue;
    if (p.err) { parts.push(ocMode === "risk" ? "set a stop for risk sizing" : p.err); break; }
    const short = a.name.split(" ")[0];
    parts.push(ocMode === "risk" ? `${short} ${p.lots.toFixed(2)} lots` :
      p.riskPct != null ? `${short} risk ${p.riskPct.toFixed(2)} %` : `${short} no stop`);
  }
  OCTEXT = (q ? `spread ${(q[1] - q[0]).toFixed(dg)}   ` : "") + parts.join("   ");
  if ($("ocinfo").textContent) { $("ocinfo").textContent = ""; $("ocinfo").className = "num"; }
}
function order(side, ov) {
  if (!ST || !ACTIVE) return;
  if (!sel.size) return addLog({ kind: "reject", text: "tick at least one account" });
  const p = plan(side, ST.accounts.find((a) => sel.has(a.id)), ov);
  if (!p) return; if (p.err) return addLog({ kind: "reject", text: p.err });
  const t = levels();
  if (ocMode === "lots" && !(t.size > 0)) return addLog({ kind: "reject", text: "enter a lot size" });
  send({ cmd: "order", accounts: [...sel], symbol: ACTIVE.sym, side, kind: p.kind, price: p.entry, sl: p.sl, tp: p.tp,
    lots: ocMode === "lots" ? t.size : null, risk_pct: ocMode === "risk" ? t.size : null,
    tag: $("tag").value, note: $("note").value });
  const tg = $("tag").value;
  if (tg && ![...$("tags").options].some((o) => o.value === tg)) $("tags").append(new Option(tg, tg));
  if (ov) return;
  for (const f of ["entry", "sl", "tp", "note"]) $(f).value = "";
  $("kind").value = "market"; levelsChanged();
}
function levelsChanged() { buildLines(); renderOneClick(); for (const c of charts) c.draw(); }
function clearLevels() { for (const f of ["entry", "sl", "tp"]) $(f).value = ""; $("kind").value = "market"; levelsChanged(); }
function buildLines() {
  for (const c of charts) {
    const L = [], dg = digits(c.sym);
    if (ST) {
      for (const a of ST.accounts) {
        const short = a.name.split(" ")[0];
        for (const p of a.positions) {
          if (p.symbol !== c.sym) continue;
          const first = L.length, pt = `${a.name}: ${p.side > 0 ? "buy" : "sell"} ${p.lots} ${c.sym} at ${p.entry.toFixed(dg)}`;
          const mod = (o) => () => send(Object.assign({ cmd: "modify", account: a.id, id: p.id }, o));
          const closeP = (fraction) => () => send({ cmd: "close", account: a.id, id: p.id, fraction });
          L.push({ price: p.entry, color: C.blue, label: `${short} ${p.side > 0 ? "L" : "S"} ${p.lots}`,
            spawn: { account: a.id, id: p.id, side: p.side, entry: p.entry }, title: pt, kill: closeP(1), killLabel: "Close position",
            menu: [["Close position", closeP(1)], ["Close half", closeP(0.5)], ["Stop to breakeven", () => send({ cmd: "be", account: a.id, id: p.id })]] });
          if (p.sl != null) L.push({ price: p.sl, color: C.dn, label: `${short} SL`, fit: true,
            set: (v) => send({ cmd: "modify", account: a.id, id: p.id, sl: v }), title: pt, kill: mod({ sl: null }),
            killLabel: "Remove stop loss", menu: [["Remove stop loss", mod({ sl: null })]] });
          if (p.tp != null) L.push({ price: p.tp, color: C.up, label: `${short} TP`,
            set: (v) => send({ cmd: "modify", account: a.id, id: p.id, tp: v }), title: pt, kill: mod({ tp: null }),
            killLabel: "Remove take profit", menu: [["Remove take profit", mod({ tp: null })]] });
          if (p.parent != null) for (let i = first; i < L.length; i++) L[i].copy = true;   // copied position: the master line wins
        }
        for (const o of a.orders) {
          if (o.symbol !== c.sym || o.price == null) continue;
          const ot = `${a.name}: ${o.side > 0 ? "buy" : "sell"} ${o.kind} ${o.lots || ""} ${c.sym} at ${o.price.toFixed(dg)}`;
          const del = () => send({ cmd: "cancel", account: a.id, id: o.id });
          const mod = (x) => () => send(Object.assign({ cmd: "modify", account: a.id, id: o.id }, x));
          L.push({ price: o.price, color: C.acc, label: `${short} ${o.side > 0 ? "buy" : "sell"} ${o.kind}`, dash: [5, 3],
            set: (v) => send({ cmd: "modify", account: a.id, id: o.id, price: v }), title: ot, kill: del, killLabel: "Delete order",
            menu: [["Delete order", del]] });
          if (o.sl != null) L.push({ price: o.sl, color: C.dn, label: `${short} SL`, dash: [5, 3],
            set: (v) => send({ cmd: "modify", account: a.id, id: o.id, sl: v }), title: ot, kill: mod({ sl: null }),
            killLabel: "Remove stop loss", menu: [["Remove stop loss", mod({ sl: null })]] });
          if (o.tp != null) L.push({ price: o.tp, color: C.up, label: `${short} TP`, dash: [5, 3],
            set: (v) => send({ cmd: "modify", account: a.id, id: o.id, tp: v }), title: ot, kill: mod({ tp: null }),
            killLabel: "Remove take profit", menu: [["Remove take profit", mod({ tp: null })]] });
        }
      }
    }
    if (c === ACTIVE) {
      const t = levels();
      const tl = (f, color, label) => { if (t[f] == null) return;
        const clear = () => { $(f).value = ""; levelsChanged(); };
        L.push({ price: t[f], color, label, dash: [2, 2], fit: true, set: (v) => { $(f).value = (+v).toFixed(dg); levelsChanged(); },
          title: "Planned level " + label, kill: clear, killLabel: "Clear this level", menu: [["Clear this level", clear]] }); };
      tl("entry", C.acc, "entry?"); tl("sl", C.dn, "SL?"); tl("tp", C.up, "TP?");
    }
    if (c.drag) { const d = c.drag, same = L.find((x) => x.label === d.label && x.color === d.color);
      if (same) { same.price = d.price; c.drag = same; } else if (d.ghost) L.push(d); }
    c.lines = L;
  }
}
// ------------------------------------------------------------------ chart context menu (right-click on chart or price axis)
function closeCtx() { $("ctx").classList.remove("show"); }
function openCtx(chart, e) {
  if (!ST || !chart.plot) return;
  const r = chart.cv.getBoundingClientRect(), a = chart.plot, y = Math.max(a.t, Math.min(a.t + a.h, e.clientY - r.top));
  const sym = chart.sym, dg = digits(sym), q = ST.quotes[sym], ln = chart.lineAt(y, 7), px = chart.snap(y), at = px.toFixed(dg);
  const box = $("ctx"); box.innerHTML = "";
  const item = (label, fn, c) => box.append(el("button", { text: label, className: c || "", onclick: () => { closeCtx(); fn(); } }));
  const hd = (t) => box.append(el("div", { className: "hd", text: t }));
  if (ln) { hd(ln.title); for (const [label, fn] of ln.menu) item(label, fn); box.append(el("hr")); }
  const who = ST.accounts.filter((x) => sel.has(x.id)).map((x) => x.name.split(" ")[0]).join(" + ") || "no account selected";
  hd(`${sym}  ·  ${ocMode === "risk" ? "risk " + $("ocsize").value + " %" : (+$("ocsize").value).toFixed(2) + " lots"}  ·  ${who}`);
  const go = (side, kind) => () => order(side, { kind, entry: kind === "market" ? null : px });
  if (q) {
    if (px > q[1]) { item(`Buy Stop  ${at}`, go(1, "stop"), "up"); item(`Sell Limit  ${at}`, go(-1, "limit"), "dn"); }
    else if (px < q[0]) { item(`Buy Limit  ${at}`, go(1, "limit"), "up"); item(`Sell Stop  ${at}`, go(-1, "stop"), "dn"); }
    item(`Buy at market  ${q[1].toFixed(dg)}`, go(1, "market"), "up"); item(`Sell at market  ${q[0].toFixed(dg)}`, go(-1, "market"), "dn");
  }
  const pend = ST.accounts.flatMap((x) => x.orders.filter((o) => o.symbol === sym && o.price != null).map((o) => ({ account: x.id, id: o.id })));
  if (pend.length) { box.append(el("hr"));
    item(`Delete all pending orders on ${sym} (${pend.length})`, () => { for (const o of pend) send({ cmd: "cancel", account: o.account, id: o.id }); }); }
  box.append(el("hr")); chartCtxItems(chart, y, e.clientX - r.left, item, hd, box); item("Experts", () => openAttach(chart));
  box.classList.add("show");
  const b = box.getBoundingClientRect();
  box.style.left = Math.max(4, Math.min(e.clientX, innerWidth - b.width - 6)) + "px";
  box.style.top = Math.max(4, Math.min(e.clientY, innerHeight - b.height - 6)) + "px";
}
window.addEventListener("mousedown", (e) => { if (!e.target.closest("#ctx")) closeCtx(); }, true);
window.addEventListener("wheel", closeCtx, { passive: true }); window.addEventListener("blur", closeCtx);

for (const b of document.querySelectorAll("[data-pick]")) b.onclick = () => { pickField = b.dataset.pick; };
for (const f of ["kind", "entry", "sl", "tp", "sldist", "tpdist", "ocsize"]) $(f).addEventListener("input", levelsChanged);
function syncSizes(except) { for (const c of charts) if (c !== except) c.sizeEl.value = $("ocsize").value; }
$("ocsize").addEventListener("input", () => syncSizes());
$("clearlv").onclick = clearLevels;
$("ocmode").onclick = () => {
  ocMode = ocMode === "lots" ? "risk" : "lots";
  $("ocmode").textContent = ocMode === "lots" ? "lots" : "risk %";
  const a = ST && ST.accounts.find((x) => sel.has(x.id));
  $("ocsize").value = ocMode === "lots" ? "1.00" : (a ? a.risk_pct : 0.25);
  $("ocsize").step = ocMode === "lots" ? "0.01" : "0.05"; syncSizes(); levelsChanged();
};
// a click or a double click into a field marks the whole value, so typing replaces it
const selectAll = (e) => { const t = e.target;
  if (t.tagName === "INPUT" && ["number", "text"].includes(t.type) && t.closest("#app"))
    setTimeout(() => { try { t.select(); } catch (x) { /* not selectable */ } }, 0); };
document.addEventListener("focusin", selectAll); document.addEventListener("dblclick", selectAll);

// ------------------------------------------------------------------ depth of market ladder
const DOMV = { cv: $("dom"), center: {}, stepOf: {}, hover: null, geo: null, info: "" };
const LADDER_STEP = { DAX: 1, FTSE: 1, DOW: 1, NQ: 1, XAUUSD: 0.1 };
// Row height of the ladder follows the chart time frame, as in an order flow ladder: a typical candle of the
// active chart spans about ten rows. Recomputed only when a candle finishes, so the grid does not jump.
const NICE_TICKS = [1, 2, 4, 5, 8, 10, 20, 40, 50, 80, 100, 200, 400];
DOMV.mode = localStorage.getItem("tr_dommode") || "tf"; DOMV.ticks = {}; DOMV.key = {}; DOMV.sent = {};
function domTicks(sym, base) {
  if (DOMV.mode === "tick") return 1;
  const b = ACTIVE.bars, done = b.slice(Math.max(0, b.length - 13), b.length - 1);
  const key = [ACTIVE.tf, base, done.length ? done[done.length - 1][0] : 0].join(":");
  if (DOMV.key[sym] !== key) {
    DOMV.key[sym] = key;
    if (done.length >= 3) {
      const target = Math.max(1, done.reduce((s, x) => s + x[2] - x[3], 0) / done.length / base / 10);
      DOMV.ticks[sym] = NICE_TICKS.reduce((best, t) => Math.abs(t - target) < Math.abs(best - target) ? t : best, 1);
    } else DOMV.ticks[sym] = DOMV.ticks[sym] || 1;
  }
  return DOMV.ticks[sym];
}
const fmtVol = (v) => v >= 100000 ? Math.round(v / 1000) + "k" : String(v);
function drawDom() {
  const cv = DOMV.cv; if (!ST || !ACTIVE || !cv.offsetParent) return;
  const r = cv.getBoundingClientRect(), d = window.devicePixelRatio || 1, g = cv.getContext("2d");
  if (cv.width !== Math.round(r.width * d) || cv.height !== Math.round(r.height * d)) {
    cv.width = Math.round(r.width * d); cv.height = Math.round(r.height * d); }
  g.setTransform(d, 0, 0, d, 0, 0);
  const W = r.width, H = r.height, sym = ACTIVE.sym, q = ST.quotes[sym], dg = digits(sym);
  g.fillStyle = C.bg; g.fillRect(0, 0, W, H);
  if (!q) return;
  const book = ST.dom && ST.dom[sym], base = book ? book.tick : LADDER_STEP[sym] || 1;
  const ticks = domTicks(sym, base), step = +(base * ticks).toFixed(4);
  if (DOMV.sent[sym] !== ticks) { DOMV.sent[sym] = ticks; send({ cmd: "dom_step", symbol: sym, ticks }); }
  const tfName = (TFS.find(([s]) => s === ACTIVE.tf) || [0, ""])[1];
  const head = `${sym} ${DOMV.mode === "tick" ? "tick" : tfName} · row ${step}`;
  if ($("domsym").textContent !== head) $("domsym").textContent = head;
  const rowH = 16, n = Math.floor(H / rowH), mid = (q[0] + q[1]) / 2, idx = (p) => Math.round(p / step);
  let c = DOMV.center[sym];
  if (c == null || DOMV.stepOf[sym] !== step || Math.abs(idx(mid) - c) > n * 0.3) c = DOMV.center[sym] = idx(mid);
  DOMV.stepOf[sym] = step;
  const top = c + Math.floor(n / 2), wOwn = 50, wPx = 76, xL = wOwn, xP = (W - wPx) / 2, xR = W - wOwn;
  DOMV.geo = { rowH, top, step, W, n, sym };
  const bidSz = new Map(), askSz = new Map(), own = new Map(), bought = new Map(), sold = new Map();
  let maxSz = 1, maxVol = 1;
  if (book) for (const [p, b, s] of book.vap || []) { const i = idx(p);
    bought.set(i, (bought.get(i) || 0) + b); sold.set(i, (sold.get(i) || 0) + s); }
  if (book) {
    for (const [p, s] of book.bids) bidSz.set(idx(p), (bidSz.get(idx(p)) || 0) + s);
    for (const [p, s] of book.asks) askSz.set(idx(p), (askSz.get(idx(p)) || 0) + s);
    for (const v of bidSz.values()) maxSz = Math.max(maxSz, v);
    for (const v of askSz.values()) maxSz = Math.max(maxSz, v);
  }
  const mark = (i, side, text, color) => { const k = i + ":" + side;
    own.set(k, { text: own.has(k) ? own.get(k).text + "+" : text, color }); };
  for (const a of ST.accounts) {
    for (const o of a.orders) if (o.symbol === sym && o.price != null)
      mark(idx(o.price), o.side, `${o.kind === "limit" ? "L" : "S"} ${o.lots}`, C.acc);
    for (const p of a.positions) if (p.symbol === sym) {
      mark(idx(p.entry), p.side, `${p.lots}`, C.blue);
      if (p.sl != null) mark(idx(p.sl), p.side, "SL", C.dn);
      if (p.tp != null) mark(idx(p.tp), p.side, "TP", C.up);
    }
  }
  const coarse = step > (q[1] - q[0]);      // rows wider than the spread: bid and ask sit in their nearest row
  const iBid = coarse ? idx(q[0]) : Math.floor(q[0] / step + 1e-9), iAsk = coarse ? idx(q[1]) : Math.ceil(q[1] / step - 1e-9);
  for (let k = 0; k < n; k++) maxVol = Math.max(maxVol, bought.get(top - k) || 0, sold.get(top - k) || 0);
  const pd = Math.max(dg, step < 1 ? 2 : 0);
  g.font = "11px Consolas, monospace"; g.textBaseline = "middle";
  for (let k = 0; k < n; k++) {
    const i = top - k, y = k * rowH, yc = y + rowH / 2;
    if (i > iBid && i < iAsk) { g.fillStyle = "#12161c"; g.fillRect(xL, y, xR - xL, rowH); }
    if (DOMV.hover && DOMV.hover.k === k) { g.fillStyle = "#1f2731"; g.fillRect(0, y, W, rowH); }
    const b = bidSz.get(i), s = askSz.get(i);
    if (b) { const w = (xP - xL - 4) * b / maxSz; g.fillStyle = "rgba(47,163,124,.28)"; g.fillRect(xP - w, y + 2, w, rowH - 4);
      g.fillStyle = C.text; g.textAlign = "right"; g.fillText(b, xP - 5, yc); }
    if (s) { const w = (xR - xP - wPx - 4) * s / maxSz; g.fillStyle = "rgba(217,83,79,.28)"; g.fillRect(xP + wPx, y + 2, w, rowH - 4);
      g.fillStyle = C.text; g.textAlign = "left"; g.fillText(s, xP + wPx + 5, yc); }
    g.textAlign = "center";
    g.fillStyle = i === iBid && i === iAsk ? C.text : i === iBid ? C.up : i === iAsk ? C.dn : (i > iBid && i < iAsk) ? "#4b5562" : C.dim;
    if (i === iBid || i === iAsk) g.font = "bold 11px Consolas, monospace";
    g.fillText((i * step).toFixed(pd), xP + wPx / 2, yc);
    g.font = "11px Consolas, monospace";
    const ob = own.get(i + ":1"), os = own.get(i + ":-1"), vs = sold.get(i), vb = bought.get(i);
    if (vs) { const w = (xL - 3) * vs / maxVol; g.fillStyle = "rgba(217,83,79,.16)"; g.fillRect(xL - 1 - w, y + 2, w, rowH - 4);
      if (!ob) { g.fillStyle = "#b9837f"; g.textAlign = "right"; g.fillText(fmtVol(vs), xL - 4, yc); } }
    if (vb) { const w = (W - xR - 3) * vb / maxVol; g.fillStyle = "rgba(47,163,124,.16)"; g.fillRect(xR + 1, y + 2, w, rowH - 4);
      if (!os) { g.fillStyle = "#7fb3a2"; g.textAlign = "left"; g.fillText(fmtVol(vb), xR + 4, yc); } }
    if (ob) { g.fillStyle = ob.color; g.textAlign = "left"; g.fillText(ob.text, 3, yc); }
    if (os) { g.fillStyle = os.color; g.textAlign = "right"; g.fillText(os.text, W - 3, yc); }
  }
  g.strokeStyle = "#1a2029"; g.beginPath(); g.moveTo(xL + 0.5, 0); g.lineTo(xL + 0.5, H);
  g.moveTo(xR + 0.5, 0); g.lineTo(xR + 0.5, H); g.stroke();
  const h = DOMV.hover;
  if (h && h.k < n) {
    const i = top - h.k, side = h.x < W / 2 ? 1 : -1, px = i * step;
    const kind = side > 0 ? (px < q[1] ? "limit" : "stop") : (px > q[0] ? "limit" : "stop");
    g.fillStyle = side > 0 ? C.up : C.dn; g.textAlign = side > 0 ? "left" : "right";
    if (!own.get(i + ":" + side)) g.fillText(`${side > 0 ? "buy" : "sell"} ${kind}`, side > 0 ? 3 : W - 3, h.k * rowH + rowH / 2);
  }
  const rowTxt = DOMV.mode === "tick" ? "Tick rows." : `Rows of ${step} follow the ${tfName} chart (a typical candle is about 10 rows).`;
  const info = book ? `${rowTxt} Future ${book.source}, pinned to the CFD price (future minus CFD ${book.basis}). ` + (book.shallow
      ? "This book file only holds the best 10 levels: rebuild it for full rows and volume."
      : "Inner columns: resting orders. Outer columns: volume sold (left) and bought (right) at that price today.")
    + ` Last minute: ${book.buy_1m} bought, ${book.sell_1m} sold.`
    : `${rowTxt} No order book data for ${sym} at this time: plain price ladder for order entry. Book data exists for: ${
      (META.symbols[sym].dom_days || []).join(", ") || "no day yet"}.`;
  if (info !== DOMV.info) { DOMV.info = info; $("dominfo").textContent = info; $("dominfo").title = info; }
}
function domRow(e) { const r = DOMV.cv.getBoundingClientRect(), g = DOMV.geo; if (!g) return null;
  const k = Math.floor((e.clientY - r.top) / g.rowH); return k >= 0 && k < g.n ? { k, x: e.clientX - r.left, i: g.top - k } : null; }
DOMV.cv.addEventListener("mousemove", (e) => { DOMV.hover = domRow(e); drawDom(); });
DOMV.cv.addEventListener("mouseleave", () => { DOMV.hover = null; drawDom(); });
function domModeLabel() { $("dommode").textContent = DOMV.mode === "tick" ? "Tick" : "Chart TF"; }
$("dommode").onclick = () => { DOMV.mode = DOMV.mode === "tick" ? "tf" : "tick"; localStorage.setItem("tr_dommode", DOMV.mode);
  DOMV.key = {}; domModeLabel(); drawDom(); };
domModeLabel();
DOMV.cv.addEventListener("mousedown", (e) => {
  const h = domRow(e), g = DOMV.geo; if (!h || e.button !== 0 || !ST) return;
  const q = ST.quotes[g.sym], px = +(h.i * g.step).toFixed(2), side = h.x < g.W / 2 ? 1 : -1;
  order(side, { kind: side > 0 ? (px < q[1] ? "limit" : "stop") : (px > q[0] ? "limit" : "stop"), entry: px });
});
DOMV.cv.addEventListener("contextmenu", (e) => {
  e.preventDefault(); const h = domRow(e), g = DOMV.geo; if (!h || !ST) return;
  for (const a of ST.accounts) for (const o of a.orders)
    if (o.symbol === g.sym && o.price != null && Math.round(o.price / g.step) === h.i) send({ cmd: "cancel", account: a.id, id: o.id });
});

// ------------------------------------------------------------------ accounts (built once, then only the numbers change)
let acctKey = "";
function acctValues(a) {
  const day = a.equity - a.day_start, g = a.guardian, p = a.prop;
  const v = { sum: [`${money(a.equity, 0)}   ${day >= 0 ? "+" : ""}${(day / a.initial * 100).toFixed(2)} %`, "sum num " + cls(day)], bal: [money(a.balance)], eq: [money(a.equity)], day: [`${money(day)} (${(day / a.initial * 100).toFixed(2)} %)`, cls(day)],
    tot: [`${((a.equity / a.initial - 1) * 100).toFixed(2)} %`, cls(a.equity - a.initial)] };
  if (g) { v.mult = [a.multiplier.toFixed(2)]; v.gstop = [money(Math.max(g.hard_stop, g.trail_stop), 0)]; }
  if (p) { v.dlim = [money(p.daily_limit, 0)]; v.tlim = [money(p.total_limit, 0)]; }
  return v;
}
const ACCT_LABEL = { bal: "Balance", eq: "Equity", day: "Day", tot: "Total", mult: "Risk multiplier", gstop: "Guardian stop",
  dlim: "FTMO day limit", tlim: "FTMO max loss" };
function renderAccounts() {
  const key = JSON.stringify(ST.accounts.map((a) => [a.id, a.name, sel.has(a.id), a.failed, a.blocked, a.target_hit, !!a.guardian, !!a.prop, a.copy_to]));
  if (key !== acctKey) {
    acctKey = key;
    $("accts").innerHTML = ST.accounts.map((a) => {
      const status = a.failed ? `<span class="dn">failed</span>` : a.blocked ? `<span class="warn">locked</span>`
        : a.target_hit ? `<span class="up">target</span>` : `<span class="dim">${a.kind}, ${a.currency}</span>`;
      const names = a.copy_to.map((id) => (ST.accounts.find((x) => x.id === id) || {}).name || id);
      const on = sel.has(a.id);
      return `<div class="acct ${on ? "sel" : ""} ${a.failed ? "bad" : ""}" data-card="${a.id}" title="click: trade only this account. Tick the box to trade several at once.">
        <div class="top"><label><input type="checkbox" data-acc="${a.id}" ${on ? "checked" : ""}> ${a.name}</label>
          <span>${status} <button data-flat="${a.id}" title="close everything on this account">Flat</button></span></div>
        <div data-v="${a.id}:sum"></div>
        <div class="copyl"><span class="gchip ${a.guardian ? "" : "off"}" title="${a.guardian ? "Guardian is attached to this account" : "attach it from Navigator, Tools, Guardian"}">${a.guardian ? "Guardian on" : "no Guardian"}</span>
          ${ST.accounts.length > 1 ? `<label>copies to <select data-copy="${a.id}"><option value="">nothing</option>${ST.accounts.filter((b) => b.id !== a.id).map((b) =>
            `<option value="${b.id}" ${a.copy_to.includes(b.id) ? "selected" : ""}>${b.name}</option>`).join("")}</select></label>` : ""}</div>
        ${on ? `${names.length ? "" : ""}
        <div class="kv num">${Object.keys(acctValues(a)).filter((k) => k !== "sum").map((k) => `<div><span class="dim">${ACCT_LABEL[k]}</span><span data-v="${a.id}:${k}"></span></div>`).join("")}</div>` : ""}
        ${a.blocked ? `<div class="warn">${a.blocked}</div>` : ""}</div>`;
    }).join("");
  }
  for (const a of ST.accounts) for (const [k, [text, c]] of Object.entries(acctValues(a))) {
    const e = document.querySelector(`[data-v="${a.id}:${k}"]`);
    if (e && e.textContent !== text) e.textContent = text;
    if (e && c !== undefined && e.className !== c) e.className = c;
  }
}
$("accts").addEventListener("change", (e) => {
  const cp = e.target.closest("[data-copy]"); if (cp) { send({ cmd: "set_copy", account: cp.dataset.copy, to: cp.value ? [cp.value] : [] }); return; }
  const c = e.target.closest("[data-acc]"); if (!c) return;
  c.checked ? sel.add(c.dataset.acc) : sel.delete(c.dataset.acc); renderAccounts(); renderOneClick(); });
$("accts").addEventListener("click", (e) => {
  const b = e.target.closest("[data-flat]"); if (b) { send({ cmd: "close_all", account: b.dataset.flat }); return; }
  if (e.target.closest("label")) return;                       // the tick box keeps its own meaning: several accounts at once
  const card = e.target.closest("[data-card]"); if (!card) return;
  sel.clear(); sel.add(card.dataset.card); renderAccounts(); renderOneClick();
});
$("aa_kind").onchange = () => { const k = $("aa_kind").value; $("aa_rules").checked = k === "prop";
  $("aa_broker").value = k === "prop" ? "ftmo" : "pepperstone"; $("aa_bal").value = k === "prop" ? 100000 : 20000; };
$("aa_go").onclick = () => {
  const k = $("aa_kind").value;
  send({ cmd: "add_account", account: { kind: k, name: $("aa_name").value || { prop: "Prop", hand: "Hand", algo: "Algo" }[k] + " " + (ST.accounts.length + 1),
    broker: $("aa_broker").value, balance: +$("aa_bal").value, prop_rules: $("aa_rules").checked } });
  $("aa_name").value = ""; $("addacct").open = false;
};
// windows that fold away, as in MT5 (View > Navigator / Toolbox)
let HAS_DOM = true;                // without a choice of the user the ladder shows only on days with order book data
function applyPanels() {
  const p = JSON.parse(localStorage.getItem("tr_panels") || "{}"), nodom = p.nodom === undefined ? !HAS_DOM : !!p.nodom;
  document.body.classList.toggle("nonav", !!p.nonav); document.body.classList.toggle("noside", !!p.noside);
  document.body.classList.toggle("nodom", nodom); $("domtoggle").classList.toggle("on", !nodom);
  $("navtoggle").classList.toggle("on", !p.nonav); $("sidetoggle").classList.toggle("on", !p.noside);
  resizeAll();
}
function togglePanel(k, force) {
  const p = JSON.parse(localStorage.getItem("tr_panels") || "{}"); p[k] = force === undefined ? !p[k] : force;
  localStorage.setItem("tr_panels", JSON.stringify(p)); applyPanels();
}
$("navtoggle").onclick = () => togglePanel("nonav"); $("sidetoggle").onclick = () => togglePanel("noside");
$("domtoggle").onclick = () => togglePanel("nodom", !document.body.classList.contains("nodom"));
// a Python expert dropped from the file manager: save it into the Experts folder, then offer to attach it
async function installExpertFile(file, chart) {
  const say = (text, bad) => { addLog({ kind: bad ? "error" : "", text }); $("naverr").textContent = bad ? text : ""; };
  if (!/\.py$/i.test(file.name)) { say(`${file.name}: an expert is a Python file (.py). MT5 files (.ex5, .mq5) cannot run here.`, true); return; }
  const body = { name: file.name, text: await file.text() };
  let j;
  try { j = await api("/api/experts/install", body); }
  catch (e) {
    if (!/already exists/.test(e.message)) { say(e.message, true); return; }
    if (!confirm(`${file.name} already exists in the Experts folder. Replace it?`)) return;
    try { j = await api("/api/experts/install", Object.assign(body, { overwrite: true })); } catch (e2) { say(e2.message, true); return; }
  }
  META.strategies = j.strategies; META.plugin_errors = j.plugin_errors; buildNavigator();
  if (!j.installed.length) { say(`${j.file} saved, but no expert was loaded from it. ` + (j.plugin_errors.join("; ") || "It needs a class derived from Expert."), true); return; }
  say(`${j.file} installed in the Experts folder`);
  if (chart) { setActive(chart); openAttach(chart, { type: j.installed[0] }); }
}
$("navcol").addEventListener("dragover", (e) => { e.preventDefault(); $("navcol").classList.add("dropping"); });
$("navcol").addEventListener("dragleave", () => $("navcol").classList.remove("dropping"));
$("navcol").addEventListener("drop", (e) => { e.preventDefault(); $("navcol").classList.remove("dropping");
  for (const f of e.dataTransfer.files) installExpertFile(f, null); });

// ------------------------------------------------------------------ terminal: trade tab (rows are kept, only cell texts change)
const term = { tab: "trade" };
let tradeKey = "", editing = null, histN = -1;
const setCell = (td, text, c) => { if (td.textContent !== text) td.textContent = text; if (c !== undefined && td.className !== c) td.className = c; };
function renderTrade() {
  const rows = [];
  for (const a of ST.accounts) {
    for (const p of a.positions) rows.push({ k: `p:${a.id}:${p.id}`, a, p });
    rows.push({ k: `b:${a.id}`, a, bal: true });
    for (const o of a.orders) rows.push({ k: `o:${a.id}:${o.id}`, a, o });
  }
  const key = rows.map((r) => r.k).join("|"), tb = $("pos");
  if (key !== tradeKey) {
    tradeKey = key; editing = null;
    tb.innerHTML = `<tr><th></th><th>Symbol</th><th>Ticket</th><th>Time</th><th>Type</th><th>Volume</th><th>Price</th>
      <th>S / L</th><th>T / P</th><th>Price</th><th>Profit</th><th>R</th><th>Account</th><th>Setup</th><th></th></tr>` +
      rows.map((r) => r.bal ? `<tr data-k="${r.k}" class="balrow"><td></td><td colspan="14"></td></tr>`
        : `<tr data-k="${r.k}" class="${r.o ? "pend" : ""}"><td class="ico"></td>${"<td></td>".repeat(4)}<td class="edit" data-f="lots" title="${r.o
        ? "double-click to change the volume" : "double-click and enter a smaller volume to close the rest"}"></td>${r.o
        ? `<td class="edit" data-f="price" title="double-click to change the order price"></td>` : "<td></td>"}<td class="edit" data-f="sl" title="double-click to change"></td><td class="edit" data-f="tp" title="double-click to change"></td>${"<td></td>".repeat(5)}<td class="acts">${r.p
        ? `<button data-act="be" title="move the stop to the entry price">BE</button><button data-act="half" title="close half of the position">½</button><button data-act="close" class="xx" title="close the position at market">✕</button>`
        : `<button data-act="cancel" class="xx" title="delete this pending order">✕</button>`}</td></tr>`).join("");
  }
  for (const r of rows) {
    const tr = tb.querySelector(`[data-k="${r.k}"]`); if (!tr) continue;
    const td = tr.children;
    if (r.bal) {
      const a = r.a, fl = a.equity - a.balance, g = a.guardian ? "   Guardian on" : "";
      setCell(td[1], `${a.name}    Balance: ${money(a.balance)} ${a.currency}    Equity: ${money(a.equity)}    Floating: ${fl > 0 ? "+" : ""}${money(fl)}${g}${a.blocked ? "    " + a.blocked : ""}`);
      continue;
    }
    const x = r.p || r.o, dg = digits(x.symbol), q = ST.quotes[x.symbol];
    const px = (v) => v == null ? "–" : v.toFixed(dg);
    setCell(td[0], r.p ? (x.side > 0 ? "▲" : "▼") : (x.side > 0 ? "△" : "▽"), "ico " + (x.side > 0 ? "up" : "dn"));
    setCell(td[1], x.symbol); setCell(td[2], String(x.id)); setCell(td[12], r.a.name.split(" ")[0]);
    if (editing !== r.k + ":lots") setCell(td[5], String(x.lots));
    if (editing !== r.k + ":sl") setCell(td[7], px(x.sl));
    if (editing !== r.k + ":tp") setCell(td[8], px(x.tp));
    setCell(td[13], x.tag || (x.source !== "hand" ? x.source.replace("algo:", "") : ""));
    if (r.p) {
      const pl = x.profit - x.commission, R = x.risk_money ? pl / x.risk_money : null;
      setCell(td[3], fmtTS.format(x.open_ms)); setCell(td[4], x.side > 0 ? "buy" : "sell", x.side > 0 ? "up" : "dn");
      setCell(td[6], px(x.entry)); setCell(td[9], q ? px(x.side > 0 ? q[0] : q[1]) : "");
      setCell(td[10], money(pl), cls(pl)); setCell(td[11], R == null ? "–" : R.toFixed(2) + (x.nominal ? "*" : ""), cls(R));
    } else {
      setCell(td[3], ""); setCell(td[4], `${x.side > 0 ? "buy" : "sell"} ${x.kind}`);
      if (editing !== r.k + ":price") setCell(td[6], x.price == null ? "market" : px(x.price)); setCell(td[9], q ? px(x.side > 0 ? q[1] : q[0]) : "");
      setCell(td[10], "placed", "dim"); setCell(td[11], "");
    }
  }
  if ($("termsum").textContent) $("termsum").textContent = "";
}
$("pos").addEventListener("click", (e) => {
  const b = e.target.closest("[data-act]"); if (!b) return;
  const [, account, id] = b.closest("tr").dataset.k.split(":"), act = b.dataset.act;
  if (act === "close") send({ cmd: "close", account, id: +id, fraction: 1 });
  else if (act === "half") send({ cmd: "close", account, id: +id, fraction: 0.5 });
  else if (act === "be") send({ cmd: "be", account, id: +id });
  else if (act === "cancel") send({ cmd: "cancel", account, id: +id });
});
$("pos").addEventListener("dblclick", (e) => {
  const td = e.target.closest("td.edit"); if (!td || td.querySelector("input")) return;
  const k = td.closest("tr").dataset.k, [, account, id] = k.split(":"), f = td.dataset.f;
  editing = k + ":" + f;
  const isPos = k.startsWith("p"), old = +td.textContent;
  const inp = el("input", { type: "number", step: f === "lots" ? "0.01" : "0.1", value: td.textContent === "–" ? "" : td.textContent });
  td.textContent = ""; td.append(inp); inp.focus();
  const done = (ok) => { if (editing !== k + ":" + f) return; editing = null; td.textContent = "";
    if (ok && inp.value !== "" && f === "lots" && isPos) {       // a position can only shrink: close the difference
      const v = +inp.value;
      if (v > 0 && v < old) send({ cmd: "close", account, id: +id, fraction: (old - v) / old });
      else if (v > old) { $("ocinfo").textContent = "A position cannot be enlarged. Open a second one instead."; $("ocinfo").className = "num warn"; }
      tradeKey = "";
    } else if (ok && inp.value !== "") send({ cmd: "modify", account, id: +id, [f]: +inp.value }); else tradeKey = ""; };
  inp.onkeydown = (ev) => { ev.stopPropagation(); if (ev.key === "Enter") done(true); else if (ev.key === "Escape") done(false); };
  inp.onblur = () => done(false);
});
async function renderHistory() {
  if (term.tab !== "history" || !ST || histN === ST.closed) return;
  histN = ST.closed;
  const r = await api("/api/report/" + SID);
  const rows = r.accounts.flatMap((a) => a.trades.map((t) => Object.assign({ acc: a.name.split(" ")[0] }, t)))
    .sort((x, y) => y.close_ms - x.close_ms).slice(0, 300);
  $("hist").innerHTML = rows.length ? `<tr><th>Account</th><th>Symbol</th><th>Opened</th><th>Closed</th><th>Type</th><th>Volume</th><th>Price</th><th>Exit</th>
    <th>Profit</th><th>R</th><th>Source</th><th>Setup</th><th>Reason</th></tr>` + rows.map((t) => `<tr><td>${t.acc}</td><td>${t.symbol}</td>
    <td>${fmtTS.format(t.open_ms)}</td><td>${fmtTS.format(t.close_ms)}</td><td class="${t.side > 0 ? "up" : "dn"}">${t.side > 0 ? "buy" : "sell"}</td><td>${t.lots}</td>
    <td>${t.entry.toFixed(digits(t.symbol))}</td><td>${t.exit.toFixed(digits(t.symbol))}</td><td class="${cls(t.pnl)}">${money(t.pnl)}</td>
    <td class="${cls(t.R)}">${num(t.R)}${t.risk_nominal ? "*" : ""}</td><td>${t.source}</td><td>${t.tag || ""}</td><td>${t.reason}</td></tr>`).join("")
    : `<tr><td class="dim" style="text-align:left">No closed trades in this session yet.</td></tr>`;
}
for (const b of document.querySelectorAll("[data-tab]")) b.onclick = () => {
  term.tab = b.dataset.tab; $("term").classList.remove("small"); $("termtoggle").textContent = "▾"; termHeight();
  for (const x of document.querySelectorAll("[data-tab]")) x.classList.toggle("on", x === b);
  for (const p of document.querySelectorAll("[data-pane]")) p.hidden = p.dataset.pane !== term.tab;
  histN = -1; renderHistory(); resizeAll(); if (term.tab === "cal") renderNews();
};
const termHeight = () => { const h = +localStorage.getItem("tr_termh");
  $("term").style.height = $("term").classList.contains("small") || !h ? "" : Math.max(70, Math.min(innerHeight - 220, h)) + "px"; };
$("termtoggle").onclick = () => { $("term").classList.toggle("small");
  $("termtoggle").textContent = $("term").classList.contains("small") ? "▴" : "▾"; termHeight(); resizeAll(); };
// the terminal can be pulled up or down at its top edge, like the Toolbox in MT5
$("termgrip").addEventListener("mousedown", (e) => {
  e.preventDefault(); $("term").classList.remove("small"); $("termtoggle").textContent = "▾";
  const y0 = e.clientY, h0 = $("term").getBoundingClientRect().height; document.body.classList.add("gripping");
  const move = (ev) => { localStorage.setItem("tr_termh", String(Math.round(h0 + y0 - ev.clientY))); termHeight(); resizeAll(); };
  const up = () => { document.body.classList.remove("gripping"); window.removeEventListener("mousemove", move); window.removeEventListener("mouseup", up); };
  window.addEventListener("mousemove", move); window.addEventListener("mouseup", up);
});
termHeight();

// ------------------------------------------------------------------ market watch, navigator, toolbar
let mwKey = "";
function renderMarketWatch() {
  const tb = $("mw"), key = SESSION_SYMS.join("|") + "|" + (ACTIVE ? ACTIVE.sym : "");
  if (key !== mwKey) { mwKey = key;
    tb.innerHTML = "<tr><th>Symbol</th><th>Bid</th><th>Ask</th><th>!</th></tr>" + SESSION_SYMS.map((s) =>
      `<tr data-mw="${s}" class="${ACTIVE && ACTIVE.sym === s ? "cur" : ""}" title="click: show in the active chart"><td>${s}</td><td></td><td></td><td></td></tr>`).join("");
    const more = Object.entries(META.symbols).filter(([k, v]) => v.days && !SESSION_SYMS.includes(k));
    $("mwadd").innerHTML = `<option value="">${more.length ? "+ Add market" : "all markets shown"}</option>` + more.map(([k]) => `<option value="${k}">${k}</option>`).join("");
    $("mwadd").hidden = !more.length;
    if (!$("aa_broker").options.length) $("aa_broker").innerHTML = Object.entries(META.brokers).map(([k, b]) => `<option value="${k}" ${k === "ftmo" ? "selected" : ""}>${b.label}</option>`).join(""); }
  for (const s of SESSION_SYMS) { const q = ST.quotes[s], tr = tb.querySelector(`[data-mw="${s}"]`); if (!q || !tr) continue;
    const dg = digits(s); setCell(tr.children[1], q[0].toFixed(dg)); setCell(tr.children[2], q[1].toFixed(dg));
    setCell(tr.children[3], (q[1] - q[0]).toFixed(dg)); }
}
$("mwadd").onchange = () => { const v = $("mwadd").value; if (v) send({ cmd: "add_symbol", symbol: v }); $("mwadd").value = ""; };
$("mw").addEventListener("click", (e) => { const tr = e.target.closest("[data-mw]"); if (!tr || !ACTIVE || ACTIVE.sym === tr.dataset.mw) return;
  ACTIVE.symSel.value = tr.dataset.mw; ACTIVE.symSel.onchange({ target: ACTIVE.symSel }); });
function buildNavigator() {
  const box = $("navtree"); box.innerHTML = "";
  const leaf = (text, data, title) => el("div", { className: "leaf", draggable: true, text, title: title + " Double-click or drag onto a chart.",
    ondragstart: (e) => e.dataTransfer.setData("text/plain", JSON.stringify(data)), ondblclick: () => openAttach(ACTIVE, data) });
  const group = (label, kids, open = true) => el("details", { open }, [el("summary", { text: label })].concat(kids));
  const folders = [...new Set(META.strategies.map((s) => s.folder))].sort((a, b) => (a === "Built-in") - (b === "Built-in") || a.localeCompare(b));
  box.append(group("Expert Advisors", folders.map((f) => { const kids = META.strategies.filter((s) => s.folder === f).map((s) =>
    leaf(s.file ? s.file.split("/").pop().replace(".py", "") : s.title, { type: s.name }, s.title + "."));
    return f ? [group(f, kids)] : kids; }).flat()));
  box.append(group("MT5 tester runs", META.tester_trades.map((p) => leaf(p.split(/[\\/]/).pop().replace(".trades.csv", ""),
    { type: "trade_list", params: { path: p } }, "Ticket-exact trades of an MT5 tester run.")), false));
  $("naverr").textContent = META.plugin_errors.length ? "Not loaded: " + META.plugin_errors.join("; ") : "";
}
$("navrefresh").onclick = async () => { const j = await api("/api/plugins/reload", {}); META.strategies = j.strategies; META.plugin_errors = j.plugin_errors;
  buildNavigator(); addLog({ text: `Experts folder read again: ${j.strategies.length} experts` }); };
$("navfolder").onclick = () => api("/api/open_folder", {}).catch((e) => addLog({ kind: "error", text: e.message }));
$("algobtn").onclick = () => ST && send({ cmd: "algo", on: !ST.algo });
$("neworder").onclick = () => { togglePanel("noside", false); $("ticket").open = true; $("ticket").scrollIntoView({ block: "nearest" }); $("entry").focus(); };

// ------------------------------------------------------------------ economic calendar (terminal tab, chart marks, next release)
const NEWS = { events: [], shown: [], cov: null, at: 0, next: Infinity, busy: false, chip: "",
  f: Object.assign({ imp: 2, ccy: "session" }, JSON.parse(localStorage.getItem("tr_news") || "{}")) };
const SYM_CCY = { DAX: "EUR", FTSE: "GBP", DOW: "USD", NQ: "USD", XAUUSD: "USD" };
const IMP_NAME = ["", "low", "medium", "high"];
const NEWS_KEY = /^(Nonfarm Payrolls|CPI|Core CPI|GDP)|Interest Rate Decision/;   // headline of a batch released together
const newsVal = (v) => v == null ? "" : String(+v.toFixed(3));
const newsLine = (e) => `${fmtT.format(e.ms)} ${e.ccy} ${e.name}` + (e.released && e.actual != null ? `: ${newsVal(e.actual)}` : "") +
  (e.forecast != null ? ` (forecast ${newsVal(e.forecast)})` : "");
function newsFilter() {
  const want = new Set(["USD", ...SESSION_SYMS.map((x) => SYM_CCY[x] || "USD")]);
  NEWS.shown = NEWS.events.filter((e) => e.imp >= NEWS.f.imp && (NEWS.f.ccy === "all" || want.has(e.ccy)));
}
async function loadNews() {
  if (NEWS.busy || !SID) return;
  NEWS.busy = true;
  try {
    const sid = SID, old = NEWS.at, j = await api("/api/news?sid=" + sid);
    if (sid !== SID) return;
    NEWS.events = j.events; NEWS.cov = j.coverage; NEWS.at = j.now;
    NEWS.next = j.events.reduce((m, e) => !e.released && e.ms < m ? e.ms : m, j.now + 6 * 3600000);
    newsFilter();
    if (old) for (const e of NEWS.shown.filter((x) => x.released && x.ms > old && x.imp >= 2).slice(-8))
      addLog({ t: e.ms, kind: "news", text: `News  ${e.ccy} ${e.name}` + (e.actual != null ? `: actual ${newsVal(e.actual)}` : "") +
        (e.forecast != null ? `, forecast ${newsVal(e.forecast)}` : "") + (e.previous != null ? `, previous ${newsVal(e.previous)}` : "") });
    renderNews();
  } catch (e) { NEWS.next = (ST ? ST.now : 0) + 60000; } finally { NEWS.busy = false; }
}
function renderNews() {
  const day = new Intl.DateTimeFormat("de-DE", { timeZone: "UTC", day: "2-digit", month: "2-digit", year: "numeric" });
  const c = NEWS.cov, now = ST ? ST.now : 0;
  $("newscov").textContent = !c || !c.count ? "No calendar file found." : c.full && now >= c.full[0] && now <= c.full[1] + 86400000
    ? `Full calendar ${day.format(c.full[0])} to ${day.format(c.full[1])}. Values appear at their release time.`
    : c.full && now > c.full[1] ? `No calendar data after ${day.format(c.full[1])}.`
    : "Before " + (c.full ? day.format(c.full[0]) : "the export") + " only the big releases are listed, most without values.";
  const nextMs = (NEWS.shown.find((e) => !e.released) || {}).ms;
  $("cal").innerHTML = NEWS.shown.length ? `<tr><th class="l">Time</th><th class="l">Cur</th><th class="l">Event</th><th class="l">Impact</th>
    <th>Actual</th><th>Forecast</th><th>Previous</th><th></th></tr>` + NEWS.shown.map((e) => `<tr class="${e.released ? "past" : e.ms === nextMs ? "next" : ""}">
    <td class="l num">${ST && ST.blind ? "" : fmtCal.format(e.ms) + " "}${fmtT.format(e.ms)}</td><td class="l">${e.ccy}</td><td class="l ev">${e.name}</td>
    <td class="l i${e.imp}">${IMP_NAME[e.imp] || ""}</td><td class="num">${e.released && e.actual != null ? `<b>${newsVal(e.actual)}</b>` : ""}</td>
    <td class="num">${newsVal(e.forecast)}</td><td class="num">${newsVal(e.previous)}</td>
    <td>${e.released ? "" : `<button data-newsjump="${e.ms}" title="move the clock to one minute before this release">Jump</button>`}</td></tr>`).join("")
    : `<tr><td class="dim l">No releases in this window for the chosen filter.</td></tr>`;
  if (term.tab === "cal") { const r = $("cal").querySelector("tr.next"); if (r) r.scrollIntoView({ block: "center" }); }
  if (ST) renderNewsChip();
  for (const ch of charts) ch.draw();
}
function renderNewsChip() {
  const now = ST.now, up = NEWS.shown.filter((e) => e.ms > now), e = up[0];
  let text = "", c = "num";
  if (e) { const same = up.filter((x) => x.ms === e.ms), top = same.reduce((m, x) => x.imp + NEWS_KEY.test(x.name) > m.imp + NEWS_KEY.test(m.name) ? x : m, e), s = Math.max(0, Math.floor((e.ms - now) / 1000));
    const hh = Math.floor(s / 3600), mm = String(Math.floor(s % 3600 / 60)).padStart(2, "0"), ss = String(s % 60).padStart(2, "0");
    text = `${fmtT.format(e.ms)} ${top.ccy} ${top.name}${same.length > 1 ? " +" + (same.length - 1) : ""}  in ${hh ? hh + ":" : ""}${mm}:${ss}`;
    c += top.imp >= 3 ? " hi" : " mid"; }
  if (NEWS.chip !== text) { NEWS.chip = text; $("newschip").textContent = text; }
  if ($("newschip").className !== c) $("newschip").className = c;
}
$("newsimp").value = String(NEWS.f.imp); $("newsccy").value = NEWS.f.ccy;
const newsFilterChanged = () => { NEWS.f = { imp: +$("newsimp").value, ccy: $("newsccy").value };
  localStorage.setItem("tr_news", JSON.stringify(NEWS.f)); newsFilter(); renderNews(); };
$("newsimp").onchange = newsFilterChanged; $("newsccy").onchange = newsFilterChanged;
$("cal").addEventListener("click", (e) => { const b = e.target.closest("[data-newsjump]"); if (!b || !ST) return;
  const ms = +b.dataset.newsjump - 60000; if (ms > ST.now) send({ cmd: "jump", ms }); });
$("newschip").onclick = () => document.querySelector('[data-tab="cal"]').click();

// ------------------------------------------------------------------ experts, journal, frames
function renderExperts() {
  const name = (id) => (ST.accounts.find((a) => a.id === id) || {}).name || id;
  $("experts").innerHTML = ST.experts.length ? ST.experts.map((e) => `<div style="display:flex; gap:14px; align-items:center; padding:2px 0">
    <span><b style="color:var(--text)">${e.source.replace("algo:", "")}</b> on ${e.accounts.map(name).join(", ")}
    <span class="dim">${e.symbols.join(" ")}</span></span>
    <button data-prop="${e.index}">Inputs</button><button data-det="${e.index}" title="remove the expert, its positions stay open">Remove</button>
    ${e.failed ? `<span class="dn">stopped by an error</span>` : ""}</div>`).join("")
    : "No expert attached. Double-click an expert in the Navigator, or drag it onto a chart.";
  for (const c of charts) {
    c.chips.innerHTML = ST.experts.filter((e) => !e.symbols.length || e.symbols.includes(c.sym)).map((e) =>
      `<span class="chip ${e.failed ? "bad" : ""}"><button data-prop="${e.index}" title="${e.failed ? "stopped by an error, see the Experts tab. " : ""}on ${
        e.accounts.map(name).join(", ")}: click for its inputs">${e.source.replace("algo:", "")}</button><button data-det="${e.index}" title="remove this expert">✕</button></span>`).join(" ");
  }
}
document.addEventListener("click", (e) => { const b = e.target.closest("[data-det]"); if (b) return send({ cmd: "detach", index: +b.dataset.det });
  const p = e.target.closest("[data-prop]"); if (p) openAttach(ACTIVE, null, +p.dataset.prop); });
let expLines = [];
function addLog(e) {
  const color = { reject: "warn", guardian: "warn", breach: "dn", target: "up", error: "dn" }[e.kind] || "";
  const who = e.account && ST ? (ST.accounts.find((a) => a.id === e.account) || {}).name || e.account : "";
  const line = `<div class="${color}"><span class="dim">${e.t ? fmtTS.format(e.t) : ""}</span> ${
    who ? `<span class="dim">${who.split(" ")[0]}</span> ` : ""}${e.text}</div>`;
  if (e.kind === "expert") { expLines.unshift(line); expLines = expLines.slice(0, 300); $("explog").innerHTML = expLines.join(""); }
  else { logLines.unshift(line); logLines = logLines.slice(0, 300); $("log").innerHTML = logLines.join(""); }
  if (["reject", "error", "breach"].includes(e.kind)) { $("ocinfo").textContent = e.text; $("ocinfo").className = "num warn";
    setTimeout(() => { $("ocinfo").className = "num"; }, 2500); }
}
let expKey = "", holdInfo = 0, PLAYED = false, TRADES_N = -1;
const BARSTATS = { at: 0, key: "", busy: false, data: null };
function onFrame(f) {
  const first = !ST; ST = f;
  if (first) {                      // default routing: hand-traded accounts, but not the ones a copier already feeds
    setTz(f.tz);
    const fed = new Set(f.accounts.flatMap((a) => a.copy_to));
    for (const a of f.accounts) if (a.kind !== "algo" && !fed.has(a.id)) sel.add(a.id);
    if (!sel.size && f.accounts.length) sel.add(f.accounts[0].id);
    buildBar(); initPanes(); buildNavigator(); mwKey = ""; $("speed").value = String(f.speed);
    HAS_DOM = Object.keys(f.dom || {}).length > 0; applyPanels();
  }
  if (f.symbols && f.symbols.join() !== SESSION_SYMS.join()) symbolsChanged(f.symbols);
  if (f.closed !== TRADES_N) loadTrades(f.closed);
  if (first || f.reload || f.now >= NEWS.next || f.now < NEWS.at) loadNews();
  renderNewsChip();
  $("clock").textContent = (f.blind ? "" : fmtD.format(f.now) + "  ") + fmtTS.format(f.now) + (f.ended ? "  END" : "");
  if (f.playing) PLAYED = true;
  const pl = f.playing ? "❚❚\u00a0 Pause" : PLAYED ? "▶\u00a0 Resume" : "▶\u00a0 Play";
  if ($("play").textContent !== pl) $("play").textContent = pl; $("play").classList.toggle("running", f.playing);
  if (f.reload && !first) for (const c of charts) c.load();
  else if (f.ticks) for (const c of charts) { const k = f.ticks[c.sym];
    if (k) { const [t, b, a] = k; for (let i = 0; i < t.length; i++) c.tick(t[i], b[i], a[i]); } }
  for (const c of charts) { const q = f.quotes[c.sym]; if (!q) continue; c.bid = q[0]; c.ask = q[1];
    const dg = digits(c.sym), b = ocPriceHtml(q[0], dg), a = ocPriceHtml(q[1], dg);
    if (c.bidHtml !== b) { c.bidHtml = b; c.bidEl.innerHTML = b; } if (c.askHtml !== a) { c.askHtml = a; c.askEl.innerHTML = a; } }
  renderMarketWatch();
  $("algobtn").classList.toggle("algo-on", !!f.algo); $("algobtn").classList.toggle("algo-off", !f.algo);
  const warned = f.events.some((e) => ["reject", "error", "breach"].includes(e.kind));
  for (const e of f.events) addLog(e);
  if (warned) holdInfo = Date.now() + 2500;
  renderAccounts();
  const ek = JSON.stringify(f.experts); if (ek !== expKey) { expKey = ek; renderExperts(); }
  renderTrade(); renderHistory();
  if (Date.now() > holdInfo) renderOneClick();
  buildLines(); for (const c of charts) c.draw(); drawDom(); loadBarStats();
}
function symbolsChanged(list) {
  SESSION_SYMS = list.slice(); mwKey = "";
  for (const c of charts) { c.symSel.innerHTML = ""; for (const x of SESSION_SYMS) c.symSel.append(el("option", { value: x, text: x, selected: x === c.sym })); }
  if (typeof newsFilter === "function") { newsFilter(); renderNews(); }
}
async function loadTrades(n) {
  TRADES_N = n; if (!n) { TRADES = []; return; }
  try { const r = await api("/api/report/" + SID); TRADES = r.accounts.flatMap((a) => a.trades).filter((t) => t.source !== "copy"); } catch (e) { /* next frame */ }
}
// volume and delta per bar, as the bar lines of an order flow window (only where order book data exists)
async function loadBarStats() {
  const sym = ACTIVE && ACTIVE.sym, has = sym && ST.dom && ST.dom[sym];
  if (!has) { if (BARSTATS.data !== null || $("dombars").innerHTML) { BARSTATS.data = null; $("dombars").innerHTML = ""; } return; }
  const key = sym + ":" + ACTIVE.tf, last = ACTIVE.bars.length ? ACTIVE.bars[ACTIVE.bars.length - 1][0] : 0;
  if (BARSTATS.busy || (key === BARSTATS.key && Date.now() - BARSTATS.at < 1500 && last === BARSTATS.last)) return;
  BARSTATS.busy = true; BARSTATS.key = key; BARSTATS.at = Date.now(); BARSTATS.last = last;
  try {
    const j = await api(`/api/barstats?sid=${SID}&symbol=${sym}&tf=${ACTIVE.tf}`); BARSTATS.data = j.bars;
    const dg = digits(sym), rows = (j.bars || []).slice(-14).reverse();
    $("dombars").innerHTML = rows.length ? `<table><tr><th>Bar</th><th>Close</th><th>Move</th><th>Delta</th><th>Vol</th><th>POC</th><th></th></tr>` +
      rows.map(([t, c, mv, v, d, poc]) => `<tr><td>${fmtT.format(t)}</td><td>${c.toFixed(dg)}</td><td class="${cls(mv)}">${sgn(mv, dg)}</td>
        <td class="${cls(d)}">${d > 0 ? "+" : ""}${d}</td><td>${fmtVol(v)}</td><td>${poc.toFixed(dg)}</td>
        <td class="bang" title="bar closed against its delta">${mv && d && Math.sign(mv) !== Math.sign(d) ? "!" : ""}</td></tr>`).join("") + "</table>" : "";
  } catch (e) { /* retried with the next frame */ } finally { BARSTATS.busy = false; }
}
function buildBar() {
  $("tfs").innerHTML = TFS.map(([s, l]) => `<button data-tf="${s}">${l}</button>`).join("");
  for (const b of document.querySelectorAll("[data-tf]")) b.onclick = () => {
    if (ACTIVE) ACTIVE.setTf(+b.dataset.tf); };
}
$("play").onclick = () => send({ cmd: ST && ST.playing ? "pause" : "play" });
$("speed").onchange = () => send({ cmd: "speed", v: +$("speed").value });
for (const b of document.querySelectorAll("[data-step]")) b.onclick = () => send({ cmd: "step", ms: +b.dataset.step });
$("jump").onclick = () => $("jumpt").value && send({ cmd: "jump", time: $("jumpt").value });
$("nextday").onclick = () => send({ cmd: "next_day" });
$("homebtn").onclick = () => { send({ cmd: "pause" }); send({ cmd: "save" }); setTimeout(openHome, 150); };
const openHelp = () => $("help").classList.add("show");
$("helpbtn").onclick = openHelp; $("helphome").onclick = openHelp; $("helpclose").onclick = () => $("help").classList.remove("show");
window.addEventListener("keydown", (e) => {
  if (e.key === "F1") { e.preventDefault(); openHelp(); return; }
  if ($("help").classList.contains("show")) { if (e.key === "Escape") $("help").classList.remove("show"); return; }
  if (e.key === "Escape") closeCtx();
  if ($("journal").classList.contains("show")) { if (e.key === "Escape") $("journal").classList.remove("show"); return; }
  if ($("home").classList.contains("show")) {
    if (e.key === "Enter" && !["BUTTON", "SELECT", "SUMMARY"].includes(e.target.tagName)) $("s_start").click();
    return;
  }
  if (["INPUT", "SELECT", "TEXTAREA"].includes(e.target.tagName) || !ST) return;
  if (e.key === "Escape") { setTool("cursor"); for (const x of charts) { x.selObj = null; x.draw(); } return; }
  if (e.key === "Delete" || e.key === "Backspace") { const c2 = charts.find((x) => x.selObj); if (c2) { e.preventDefault(); c2.deleteObj(c2.selObj); } return; }
  const k = e.key.toLowerCase(), c = charts.find((x) => x.mouse);
  if (k === " ") { e.preventDefault(); $("play").click(); }
  else if (k === "arrowright") send({ cmd: "step", ms: e.shiftKey ? 60000 : 1000 });
  else if (c && { s: "sl", t: "tp", e: "entry" }[k]) {
    setActive(c);
    const f = { s: "sl", t: "tp", e: "entry" }[k]; $(f).value = roundTo(c.price(c.mouse.y), c.sym);
    if (f === "entry" && $("kind").value === "market") {
      $("kind").value = "stop"; $("ticket").open = true;
      addLog({ text: `pending entry at ${$(f).value}: choose Stop or Limit in the ticket, then BUY or SELL` });
    }
    levelsChanged();
  } else if (k === "x") clearLevels();
});

// ------------------------------------------------------------------ home
let P = null, OV = null, JH = null, saveTimer = null;
const EVD = { key: "", days: [], kinds: [] };
async function loadEventDays() {
  const key = [P.event, P.symbols.join(","), P.tz, P.lead].join("|");
  if (key === EVD.key) return; EVD.key = key;
  try {
    const j = await api(`/api/event_days?kind=${encodeURIComponent(P.event || "FOMC")}&symbols=${P.symbols.join(",")}&tz=${encodeURIComponent(P.tz)}&lead=${P.lead}`);
    if (key !== EVD.key) return;
    EVD.kinds = j.kinds; EVD.days = P.event ? j.days : [];
  } catch (e) { EVD.days = []; }
  renderEvent();
}
function renderEvent() {
  const ev = P.event || "";
  $("s_event").innerHTML = `<option value="">any day</option>` + EVD.kinds.map((k) => `<option ${k === ev ? "selected" : ""}>${k}</option>`).join("");
  $("s_evday").hidden = $("s_leadl").hidden = !ev; $("s_lead").value = P.lead;
  $("s_evday").innerHTML = `<option value="">random ${ev} day</option>` + (P.blind ? "" : EVD.days.map((d, i) =>
    `<option value="${i}">${new Intl.DateTimeFormat("de-DE", { weekday: "short", day: "2-digit", month: "2-digit", year: "numeric" }).format(new Date(d.date + "T12:00:00Z"))}  ${d.event}</option>`).join(""));
  $("s_evnote").textContent = ev ? `${EVD.days.length} days with ticks for ${P.symbols.join(" + ") || "no market"}` : "";
  $("s_date").disabled = P.blind || !!ev; $("s_time").disabled = !!ev;
}
$("s_event").onchange = () => { P.event = $("s_event").value; saveProfile(); loadEventDays(); renderEvent(); };
$("s_lead").onchange = () => { P.lead = Math.max(0, +$("s_lead").value || 0); saveProfile(); loadEventDays(); };
const ADD = {
  prop: { name: "Prop (FTMO)", kind: "prop", broker: "ftmo", balance: 100000, risk_pct: 0.25, guardian: false, prop_rules: true, copy_to: [] },
  hand: { name: "Hand (Pepperstone)", kind: "hand", broker: "pepperstone", balance: 20000, risk_pct: 0.25, guardian: false, prop_rules: false, copy_to: [] },
  algo: { name: "Algo", kind: "algo", broker: "pepperstone", balance: 20000, risk_pct: 0.25, guardian: false, prop_rules: false, copy_to: [] },
};
function saveProfile() {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => api("/api/profile", P).catch(() => {}), 400);
}
function renderHomeAccounts() {
  const box = $("s_accts"); box.innerHTML = "";
  if (!P.accounts.length) box.append(el("div", { className: "note", text: "No account yet. Add one below." }));
  P.accounts.forEach((a, i) => {
    const upd = (k, conv) => (e) => { a[k] = conv ? conv(e.target) : e.target.value; saveProfile(); if (k === "name" || k === "kind" || k === "broker") renderHome(); };
    const cur = META.brokers[a.broker].currency;
    const row = el("div", { className: "rowline acctrow" }, [
      el("input", { type: "text", value: a.name, onchange: upd("name") }),
      el("select", { onchange: upd("kind") }, ["hand", "prop", "algo"].map((k) => el("option", { value: k, text: { hand: "traded by hand", prop: "prop account", algo: "algo only" }[k], selected: a.kind === k }))),
      el("select", { onchange: upd("broker") }, Object.entries(META.brokers).map(([k, b]) => el("option", { value: k, text: b.label, selected: a.broker === k }))),
      el("label", {}, [el("input", { type: "number", value: a.balance, step: 1000, onchange: upd("balance", (t) => +t.value) }), cur]),
      el("label", { title: "FTMO limits: 5 % per day, 10 % total, 10 % target" }, [el("input", { type: "checkbox", checked: a.prop_rules, onchange: upd("prop_rules", (t) => t.checked) }), "FTMO rules"]),
      P.accounts.length > 1 ? el("label", {}, ["copies to ", el("select", { onchange: (e) => { a.copy_to = e.target.value === "" ? [] : [+e.target.value]; saveProfile(); } },
        [el("option", { value: "", text: "nothing" })].concat(P.accounts.map((b, j) => j === i ? null : el("option", { value: j, text: b.name, selected: a.copy_to[0] === j }))))]) : el("span"),
      el("button", { className: "x", text: "✕", title: "remove this account", onclick: () => {
        P.accounts.splice(i, 1);
        for (const b of P.accounts) b.copy_to = b.copy_to.filter((j) => j !== i).map((j) => j > i ? j - 1 : j);
        P.start_experts = P.start_experts.filter((x) => x.account !== i).map((x) => Object.assign(x, { account: x.account > i ? x.account - 1 : x.account }));
        saveProfile(); renderHome(); } }),
    ]);
    box.append(row);
  });
}
function miniTable(title, groups) {
  const keys = Object.keys(groups || {}); if (!keys.length) return "";
  return `<div><h2 style="font-size:14px; margin:18px 0 4px">${title}</h2><table class="num"><tr><th></th><th>n</th><th>Win %</th>
    <th>Sum R</th><th>Avg R</th><th>t</th><th>Direction R</th></tr>` + keys.slice(0, 8).map((k) => { const s = groups[k];
    return `<tr class="${s.reliable ? "" : "weak"}"><td>${k}</td><td>${s.n}</td><td>${s.win_rate == null ? "–" : (s.win_rate * 100).toFixed(0)}</td>
      <td class="${cls(s.sum_R)}">${sgn(s.sum_R)}</td><td class="${cls(s.avg_R)}">${sgn(s.avg_R, 3)}</td><td>${num(s.t_R)}</td>
      <td class="${cls(s.direction_edge_R)}">${sgn(s.direction_edge_R, 3)}</td></tr>`; }).join("") + "</table></div>";
}
function drawCurve() {
  const cv = $("curve"); if (!OV || !$("home").classList.contains("show")) return;
  const r = cv.getBoundingClientRect(), d = window.devicePixelRatio || 1, g = cv.getContext("2d");
  cv.width = r.width * d; cv.height = r.height * d; g.setTransform(d, 0, 0, d, 0, 0);
  const ys = [0].concat(OV.curve_R), W = r.width, H = r.height;
  if (ys.length < 2) { cv.style.display = "none"; return; } cv.style.display = "block";
  const lo = Math.min(...ys), hi = Math.max(...ys), span = hi - lo || 1;
  const X = (i) => 4 + i / (ys.length - 1) * (W - 60), Y = (v) => 8 + (hi - v) / span * (H - 16);
  g.strokeStyle = "#2a323d"; g.beginPath(); g.moveTo(0, Y(0) + 0.5); g.lineTo(W - 52, Y(0) + 0.5); g.stroke();
  g.strokeStyle = ys[ys.length - 1] >= 0 ? C.up : C.dn; g.lineWidth = 1.6; g.beginPath();
  ys.forEach((v, i) => i ? g.lineTo(X(i), Y(v)) : g.moveTo(X(i), Y(v))); g.stroke();
  g.font = "11px Consolas, monospace"; g.fillStyle = C.dim; g.textBaseline = "middle";
  g.fillText("0 R", W - 48, Y(0)); g.fillStyle = C.text; g.fillText(sgn(ys[ys.length - 1]) + " R", W - 48, Y(ys[ys.length - 1]) - (Math.abs(Y(ys[ys.length - 1]) - Y(0)) < 12 ? 13 : 0));
}
function renderRecord() {
  const s = OV.summary, who = P.name ? P.name + ", your" : "Your";
  $("rec_title").textContent = P.name ? `Record of ${P.name}` : "Record";
  if (!s.n) {
    $("rec_sub").textContent = "No closed trades yet. Every trade you close in a session shows up here.";
    $("record").innerHTML = ""; $("curve").style.display = "none"; $("curve_note").textContent = ""; $("rec_tables").innerHTML = ""; return;
  }
  $("rec_sub").innerHTML = `${OV.sessions_with_trades} of ${OV.sessions} sessions with trades. Copies made by the copier are not counted twice.` +
    (s.reliable ? "" : ` <span class="warn">Fewer than 30 trades: read these numbers as a first impression, not as a result.</span>`);
  const big = (v, label, c = "") => `<div><b class="${c}">${v}</b><span>${label}</span></div>`;
  $("record").innerHTML = big(s.n, "trades") + big(sgn(s.sum_R), "sum R", cls(s.sum_R)) +
    big(sgn(s.avg_R, 3), `avg R ${s.se_R == null ? "" : "± " + s.se_R.toFixed(3)}`, cls(s.avg_R)) +
    big(num(s.t_R), "t (2 = significant)") + big(s.win_rate == null ? "–" : (s.win_rate * 100).toFixed(0) + " %", "win rate") +
    big(sgn(s.direction_edge_R, 3), `direction R vs coin flip${s.direction_edge_t == null ? "" : ", t " + s.direction_edge_t.toFixed(2)}`, cls(s.direction_edge_R)) +
    big(sgn(-(s.cost_R || 0), 3), "costs per trade in R");
  const line = (name, x) => x.n ? `${name}: ${x.n} trades, ${sgn(x.sum_R)} R, avg ${sgn(x.avg_R, 3)} R, t ${num(x.t_R)}` : `${name}: no trades`;
  $("curve_note").textContent = `Cumulative R in the order the trades were closed.   ${line("By hand", OV.hand)}.   ${line("Experts", OV.algo)}.`;
  $("rec_tables").innerHTML = miniTable("By setup", OV.by_tag) + miniTable("By market", OV.by_symbol) +
    miniTable("By account type", OV.by_account_kind) + miniTable("By source", OV.by_source);
  drawCurve();
}
function renderHome() {
  $("p_name").value = P.name || "";
  $("p_tz").innerHTML = [...new Set([P.tz, Intl.DateTimeFormat().resolvedOptions().timeZone, ...ZONES])].map((z) =>
    `<option ${z === P.tz ? "selected" : ""}>${z}</option>`).join("");
  $("s_syms").innerHTML = Object.entries(META.symbols).map(([k, v]) => `<label class="${!v.days ? "off" : P.symbols.includes(k) ? "on" : ""}"
    title="${v.days ? `${v.first} to ${v.last}, ${v.days} days` : "no tick data yet"}"><input type="checkbox" value="${k}" ${v.days ? "" : "disabled"}
    ${P.symbols.includes(k) && v.days ? "checked" : ""}>${k} <span class="dim num">${v.days ? v.days + " d" : "no data"}</span></label>`).join("");
  for (const c of document.querySelectorAll("#s_syms input")) c.onchange = () => {
    P.symbols = [...document.querySelectorAll("#s_syms input:checked")].map((x) => x.value); saveProfile(); renderHome(); };
  $("s_time").value = P.time; $("s_blind").checked = P.blind; $("s_date").disabled = P.blind;
  if (P.lead == null) P.lead = 30; if (P.event == null) P.event = "";
  $("nodata").hidden = Object.values(META.symbols).some((v) => v.days);
  renderHomeAccounts(); renderRecord(); renderEvent(); loadEventDays();
  $("s_sum").innerHTML = (P.accounts.length ? "Trades on " + P.accounts.map((a) => {
    const to = a.copy_to.map((j) => (P.accounts[j] || {}).name).filter(Boolean);
    return `<b style="color:var(--text)">${a.name}</b>${to.length ? " (copies to " + to.join(", ") + ")" : ""}`; }).join(", ")
    : `<span class="warn">No account yet</span>`) + `. <button class="link" id="s_edit">change</button>`;
  $("s_edit").onclick = () => $("s_acctbox").scrollIntoView({ behavior: "smooth", block: "center" });
  const ex = $("s_exp"); ex.innerHTML = "";
  for (const [k, x] of P.start_experts.entries()) if (P.accounts[x.account]) ex.append(el("span", { className: "expchip" }, [
    `${x.type} on ${P.accounts[x.account].name}`, el("button", { text: "✕", title: "do not attach it at the start", onclick: () => { P.start_experts.splice(k, 1); saveProfile(); renderHome(); } })]));
  const free = P.accounts.map((a, i) => i).filter((i) => !P.start_experts.some((x) => x.type === "Guardian" && x.account === i));
  if (free.length) ex.append(el("select", { onchange: (e) => { if (e.target.value === "") return; P.start_experts.push({ type: "Guardian", account: +e.target.value });
    saveProfile(); renderHome(); } }, [el("option", { value: "", text: "+ Guardian on …" })].concat(free.map((i) => el("option", { value: i, text: P.accounts[i].name })))));
  ex.append(el("div", { className: "note", text: "Experts sit on charts and can be attached or removed while the session runs (Navigator)." }));
  $("s_count").textContent = META.saved.length ? META.saved.length + " saved" : "";
  const last = META.saved[0];
  $("s_last").innerHTML = last ? `<button data-res="${last.id}">Continue last session</button><span class="dim">${last.blind ? "blind day" :
    new Intl.DateTimeFormat("de-DE", { timeZone: last.tz, day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" }).format(last.now)}, ${last.symbols.join(" ")}</span>` : "";
  const dayFmt = (x) => new Intl.DateTimeFormat("de-DE", { timeZone: x.tz, day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" }).format(x.now);
  $("s_saved").innerHTML = META.saved.length ? "<tr><th>Replay day</th><th>Markets</th><th>Trades</th><th>Sum R</th><th>Result</th><th></th></tr>" +
    META.saved.map((x) => `<tr title="session ${x.id}"><td>${x.blind ? "hidden" : dayFmt(x)}</td>
      <td>${x.symbols.join(" ")}</td><td class="num">${x.trades}</td><td class="num ${cls(x.sum_R)}">${sgn(x.sum_R)}</td>
      <td>${Object.entries(x.pnl).map(([n, v]) => `${n.split(" ")[0]} <span class="num ${cls(v)}">${money(v, 0)}</span>`).join(" &nbsp; ")}</td>
      <td><button data-res="${x.id}">Resume</button> <button data-del="${x.id}" class="xx" title="remove: move to state/trash">✕</button></td></tr>`).join("")
    : `<tr><td class="dim">No sessions yet. Start one on the left.</td></tr>`;
  const jrow = (label, sub, src) => `<div><span>${label} <span class="dim">${sub}</span></span><button class="link" data-jsrc="${src}">Analyze</button></div>`;
  $("j_home").innerHTML = JH.files.map((f) => jrow(f, "imported file", "file:" + f)).join("") +
    JH.replay.map((a) => jrow(a.name, `replay, ${a.trades} trade${a.trades === 1 ? "" : "s"}`, "replay:" + a.name)).join("") ||
    `<div class="dim">Nothing to analyze yet. Import a trade history or trade a session.</div>`;
  for (const b of document.querySelectorAll("[data-jsrc]")) b.onclick = () => openJournal(b.dataset.jsrc);
  for (const b of document.querySelectorAll("[data-res]")) b.onclick = async () => {
    try { const j = await api("/api/resume/" + b.dataset.res, {}); connect(j.id, j.symbols); } catch (e) { $("s_err").textContent = e.message; } };
  for (const b of document.querySelectorAll("[data-del]")) b.onclick = async () => {
    if (!confirm(`Remove session ${b.dataset.del} from the list? Its trades leave your record. The file is moved to state/trash.`)) return;
    await api("/api/session/" + b.dataset.del, null, "DELETE"); openHome(); };
  const g = META.guardian, pr = META.prop_rules;
  $("s_model").innerHTML = Object.values(META.brokers).map((b) => `<b>${b.label}</b>: spread = the wider of the recorded spread and a floor (${
    Object.entries(b.min_spread).map(([k, v]) => `${k} ${v}`).join(", ")}). Stop entries and stop losses fill at the first price through the level
    plus ${Object.entries(b.slip_stop).map(([k, v]) => `${k} ${v}`).join(", ")}. Market orders fill ${b.latency_ms.hand} ms after the click while the
    clock runs, immediately while it is paused.`).join("<br>") +
    `<br><b>Guardian</b> (expert, defaults): day stop ${g.max_daily_loss_pct} %, equity trail ${g.equity_trail_base_pct} % + ${g.risk_per_trade_pct} %
    per position, per-trade close at ${g.risk_per_trade_pct} %, overall stop ${g.overall_stop_pct} %, risk multiplier 1.0 down to ${(g.min_risk_pct / g.risk_per_trade_pct).toFixed(2)}.
    <b>FTMO rules</b>: ${pr.max_daily_loss_pct} % per day, ${pr.max_total_loss_pct} % total, target ${pr.profit_target_pct} %.
    <br>A trade without a stop is measured against the risk percent of its account (1 R = that amount).
    <br>Limit orders fill when the price reaches them; your size never waits in a queue and never moves the book.
    <br>Ticks are Dukascopy, not your broker feed. All numbers above are assumptions, editable in config/profiles.json.`;
}
async function openHome() {
  [META, OV, JH] = await Promise.all([api("/api/meta"), api("/api/overview"), api("/api/journal/sources")]);
  if (!P) { P = META.profile; P.symbols = P.symbols.filter((s) => META.symbols[s] && META.symbols[s].days);
    if (!Array.isArray(P.start_experts)) {               // the old Guardian tick box becomes an expert attached at the start
      P.start_experts = P.accounts.map((a, i) => a.guardian ? { type: "Guardian", account: i } : null).filter(Boolean);
      for (const a of P.accounts) a.guardian = false; saveProfile(); } }
  setTz(P.tz); $("home").classList.add("show"); renderHome(); $("s_start").focus();
}
$("p_name").onchange = (e) => { P.name = e.target.value.trim(); saveProfile(); renderRecord(); };
$("p_tz").onchange = (e) => { P.tz = e.target.value; setTz(P.tz); saveProfile(); renderHome(); };
$("s_time").onchange = (e) => { P.time = e.target.value; saveProfile(); };
$("s_blind").onchange = (e) => { P.blind = e.target.checked; saveProfile(); renderEvent(); };
for (const b of document.querySelectorAll("[data-add]")) b.onclick = () => {
  const a = JSON.parse(JSON.stringify(ADD[b.dataset.add]));
  const n = P.accounts.filter((x) => x.name.startsWith(a.name)).length; if (n) a.name += " " + (n + 1);
  P.accounts.push(a); saveProfile(); renderHome(); };
$("s_start").onclick = async () => {
  $("s_err").textContent = "";
  if (!P.symbols.length) { $("s_err").textContent = "pick at least one market"; return; }
  if (!P.accounts.length) { $("s_err").textContent = "add at least one account"; return; }
  let evDay = null;
  if (P.event) {
    if (!EVD.days.length) { $("s_err").textContent = `no ${P.event} day with ticks for these markets`; return; }
    evDay = $("s_evday").value === "" ? EVD.days[Math.floor(Math.random() * EVD.days.length)] : EVD.days[+$("s_evday").value];
  }
  const body = { symbols: P.symbols, date: evDay ? evDay.date : P.blind ? "" : $("s_date").value, time: evDay ? evDay.start : $("s_time").value, blind: P.blind, tz: P.tz,
    accounts: P.accounts.map((a) => Object.assign({}, a, { guardian: false })),
    experts: P.start_experts.filter((x) => P.accounts[x.account]).map((x) => ({ type: x.type, accounts: [x.account], params: {} })) };
  try { const j = await api("/api/session", body); connect(j.id, P.symbols); }
  catch (err) { $("s_err").textContent = err.message; }
};
function connect(sid, symbols) {
  if (WS) { WS.onclose = null; WS.close(); }
  for (const c of charts.splice(0)) c.root.remove();
  applyPanels();
  ACTIVE = null; SID = sid; ST = null; SESSION_SYMS = symbols.slice(); PLAYED = false; TRADES = []; TRADES_N = -1;
  BARSTATS.key = ""; $("dombars").innerHTML = ""; sel.clear(); logLines = []; $("log").innerHTML = "";
  acctKey = tradeKey = expKey = ""; histN = -1; DOMV.center = {}; DOMV.info = ""; DOMV.sent = {}; DOMV.key = {}; expLines = []; $("explog").innerHTML = "";
  for (const f of ["entry", "sl", "tp"]) $(f).value = "";
  NEWS.events = []; NEWS.shown = []; NEWS.at = 0; NEWS.next = Infinity; $("cal").innerHTML = "";
  $("home").classList.remove("show"); $("csvlink").href = `/api/export/${sid}.csv`;
  WS = new WebSocket(`ws://${location.host}/ws/${sid}`);
  WS.onmessage = (m) => onFrame(JSON.parse(m.data));
  WS.onclose = () => addLog({ kind: "error", text: "connection closed" });
}

// ------------------------------------------------------------------ expert inputs dialog (like the Inputs tab in MT5)
let AT = null;     // { chart, type, account, accounts, given, params, replace }
const stratDef = (name) => META.strategies.find((s) => s.name === name) || META.strategies[0];
function attachDefaults() {
  const def = stratDef(AT.type); AT.type = def.name;
  const p = Object.assign({}, def.params, AT.given || {});
  if (!def.mt5 && def.params.symbol && !(AT.given && AT.given.symbol)) p.symbol = AT.chart.sym;   // low-level experts take the chart's market
  AT.params = p;
}
async function renderAttach() {
  const def = stratDef(AT.type), box = $("attachbody");
  const presets = await api("/api/presets?expert=" + encodeURIComponent(def.name));
  box.innerHTML = "";
  $("attach").querySelector("h2").textContent = `${AT.replace != null ? "Inputs:" : "Attach:"} ${def.title}  ·  ${AT.chart.sym}, ${
    (TFS.find(([s]) => s === AT.chart.tf) || [0, ""])[1]}`;
  const folders = [...new Set(META.strategies.map((s) => s.folder))];
  const typeSel = el("select", { disabled: AT.replace != null, onchange: (e) => { AT.type = e.target.value; AT.given = null; attachDefaults(); renderAttach(); } },
    folders.map((f) => el("optgroup", { label: f || "Experts" }, META.strategies.filter((s) => s.folder === f).map((s) =>
      el("option", { value: s.name, text: s.title, selected: s.name === AT.type })))));
  const accSel = el("select", { onchange: (e) => { AT.account = e.target.value; } },
    ST.accounts.map((a) => el("option", { value: a.id, text: a.name, selected: a.id === AT.account }))
      .concat(ST.accounts.length > 1 && AT.replace == null ? [el("option", { value: "*", text: "all accounts", selected: AT.account === "*" })] : []));
  box.append(el("div", { className: "rowline" }, [el("label", {}, ["Expert ", typeSel]), el("label", {}, ["Account ", accSel])]));
  const tb = el("table", { className: "inputs" }, [el("tr", {}, [el("th", { text: "Variable" }), el("th", { text: "Value" })])]);
  for (const [k, dv] of Object.entries(def.params)) {
    let input;
    if (k === "path" && META.tester_trades.length) input = el("select", { onchange: (e) => { AT.params.path = e.target.value; } },
      [el("option", { value: "", text: "choose a tester run" })].concat(META.tester_trades.map((p) =>
        el("option", { value: p, text: p.split(/[\\/]/).pop().replace(".trades.csv", ""), selected: p === AT.params.path }))));
    else if (typeof dv === "boolean") input = el("input", { type: "checkbox", checked: AT.params[k] !== false && AT.params[k] !== "false",
      onchange: (e) => { AT.params[k] = e.target.checked; } });
    else input = el("input", { type: "text", value: AT.params[k] ?? "", placeholder: k === "risk_pct" ? "account setting" : "",
      onchange: (e) => { AT.params[k] = e.target.value; } });
    tb.append(el("tr", {}, [el("td", { text: k }), el("td", {}, [input])]));
  }
  if (!Object.keys(def.params).length) tb.append(el("tr", {}, [el("td", { text: "This expert has no inputs.", className: "dim" }), el("td")]));
  box.append(tb);
  const nameInp = el("input", { type: "text", placeholder: "name", style: "width:140px" });
  box.append(el("div", { className: "rowline" }, [
    el("label", {}, ["Load ", el("select", { onchange: (e) => { if (e.target.value) { AT.given = presets[e.target.value]; attachDefaults(); renderAttach(); } } },
      [el("option", { value: "", text: Object.keys(presets).length ? "saved inputs" : "nothing saved yet" })].concat(
        Object.keys(presets).map((n) => el("option", { value: n, text: n }))))]),
    el("label", {}, ["Save as ", nameInp]),
    el("button", { text: "Save", onclick: async () => { if (!nameInp.value.trim()) return;
      await api("/api/presets", { expert: def.name, name: nameInp.value, params: AT.params }); AT.given = AT.params; renderAttach(); } }),
    el("button", { text: "Reset", title: "back to the default inputs", onclick: () => { AT.given = null; attachDefaults(); renderAttach(); } })]));
  box.append(el("div", { className: "note", style: "margin-top:10px; white-space:pre-line", text: def.doc }));
  $("attachnote").textContent = def.file ? `File: Experts/${def.file}` : "Built-in expert.";
}
function openAttach(chart, item, replaceIndex) {
  if (!ST) return;
  chart = chart || ACTIVE;
  const algoAcc = ST.accounts.find((a) => a.kind === "algo") || ST.accounts[0];
  if (replaceIndex != null) {
    const e = ST.experts.find((x) => x.index === replaceIndex); if (!e) return;
    AT = { chart: charts.find((x) => e.symbols.includes(x.sym)) || chart, type: e.type, account: e.accounts[0], accounts: e.accounts,
      given: e.params, replace: replaceIndex };
  } else AT = { chart, type: item ? item.type : META.strategies[0].name, account: algoAcc.id, given: item ? item.params : null, replace: null };
  attachDefaults(); $("attacherr").textContent = ""; $("attachgo").textContent = AT.replace != null ? "OK" : "Attach";
  $("attach").classList.add("show"); renderAttach();
}
$("attachbtn").onclick = () => openAttach(ACTIVE);
$("attachclose").onclick = () => $("attach").classList.remove("show");
$("attachgo").onclick = () => {
  const def = stratDef(AT.type), params = Object.assign({}, AT.params);
  if (def.name === "trade_list" && !params.path) { $("attacherr").textContent = "choose a tester run or type a path"; return; }
  if (def.mt5 && AT.replace == null) { params._symbol = AT.chart.sym; params._period = AT.chart.tf; }
  let accounts = AT.account === "*" ? ST.accounts.map((a) => a.id) : [AT.account];
  if (AT.replace != null) { if (AT.account === AT.accounts[0]) accounts = AT.accounts; send({ cmd: "detach", index: AT.replace }); }
  send({ cmd: "attach", type: def.name, accounts, params });
  $("attach").classList.remove("show");
};

// ------------------------------------------------------------------ session evaluation
function statTable(title, groups) {
  const keys = Object.keys(groups); if (!keys.length) return "";
  let h = `<h4>${title}</h4><div class="scroll"><table class="num"><tr><th></th><th>n</th><th>Win %</th><th>Sum R</th><th>Avg R</th>
    <th>SE</th><th>t</th><th>t (days)</th><th>PF</th><th>P/L</th><th>Cost R</th><th>Coin flip R</th><th>Direction R</th><th>t</th></tr>`;
  for (const k of keys) { const s = groups[k];
    h += `<tr class="${s.reliable ? "" : "weak"}"><td>${k}${s.reliable ? "" : " (n < 30)"}</td><td>${s.n}</td>
      <td>${s.win_rate == null ? "–" : (s.win_rate * 100).toFixed(0)}</td><td class="${cls(s.sum_R)}">${num(s.sum_R)}</td>
      <td class="${cls(s.avg_R)}">${num(s.avg_R, 3)}</td><td>${num(s.se_R, 3)}</td><td>${num(s.t_R)}</td><td>${num(s.t_R_day)}</td>
      <td>${num(s.profit_factor)}</td><td class="${cls(s.pnl)}">${money(s.pnl)}</td><td>${num(s.cost_R, 3)}</td>
      <td>${num(s.coin_flip_R, 3)}</td><td class="${cls(s.direction_edge_R)}">${num(s.direction_edge_R, 3)}</td>
      <td>${num(s.direction_edge_t)}</td></tr>`; }
  return h + "</table></div>";
}
async function openStats() {
  const r = await api("/api/report/" + SID); let h = "";
  for (const a of r.accounts) {
    const s = a.summary, tile = (v, l, c = "") => `<div class="tile"><b class="num ${c}">${v}</b><span>${l}</span></div>`;
    h += `<h2 style="margin-top:22px">${a.name} <span class="dim" style="font-size:13px">${a.kind}, ${a.currency}</span></h2><div class="tiles">` +
      tile(money(a.balance), "balance") + tile(a.return_pct.toFixed(2) + " %", "return", cls(a.return_pct)) +
      tile(s.n, "trades") + tile(num(s.sum_R), "sum R", cls(s.sum_R)) + tile(num(s.avg_R, 3), "avg R", cls(s.avg_R)) +
      tile(num(s.t_R), "t per trade") + tile(num(s.t_R_day), `t per day (${s.days} d)`) +
      tile(a.drawdown.equity_dd_pct.toFixed(2) + " %", "max equity DD") +
      tile(a.worst_daily_dd_pct.toFixed(2) + " %", a.prop_limits ? `worst day vs ${a.prop_limits.max_daily_loss_pct} % limit` : "worst day") +
      tile(a.guardian_triggers, "Guardian locks") + tile(a.guardian_closes, "Guardian closes") +
      tile(money(s.spread_cost + s.slip_cost + s.commission), "costs paid") +
      tile(s.top5_sum_R == null ? "–" : `${num(s.top5_sum_R)} / ${num(s.rest_sum_R)}`, "top 5 R / rest") +
      (a.failed ? tile("FAILED", a.fail_reason, "dn") : a.target_hit ? tile("PASSED", "target reached", "up") : "") + "</div>";
    h += statTable("By source (hand, expert, copy)", a.by_source) + statTable("By setup", a.by_tag) +
      statTable("By market", a.by_symbol) + statTable("By side", a.by_side) + statTable("By exit", a.by_reason);
    if (a.days.length) h += `<h4>Days</h4><div class="scroll"><table class="num"><tr><th>Day</th><th>Start</th><th>End</th><th>Result</th><th>%</th><th>Lock</th></tr>` +
      a.days.map((d) => `<tr><td>${r.blind ? "hidden" : d.day}</td><td>${money(d.start)}</td><td>${money(d.end)}</td>
        <td class="${cls(d.end - d.start)}">${money(d.end - d.start)}</td><td>${((d.end - d.start) / a.initial * 100).toFixed(2)}</td>
        <td class="warn">${d.locked}</td></tr>`).join("") + "</table></div>";
    if (a.trades.length) h += `<h4>Trades (latest 150)</h4><div class="scroll"><table class="num"><tr><th>Time</th><th>Sym</th><th>Side</th><th>Lots</th>
      <th>Entry</th><th>Exit</th><th>P/L</th><th>R</th><th>Mirror R</th><th>MFE R</th><th>MAE R</th><th>Source</th><th>Setup</th><th>Exit</th></tr>` +
      a.trades.slice(-150).reverse().map((t) => `<tr><td>${(r.blind ? "" : fmtD.format(t.open_ms) + " ") + fmtT.format(t.open_ms)}</td><td>${t.symbol}</td>
        <td>${t.side > 0 ? "long" : "short"}</td><td>${t.lots}</td><td>${t.entry.toFixed(1)}</td><td>${t.exit.toFixed(1)}</td>
        <td class="${cls(t.pnl)}">${money(t.pnl)}</td><td class="${cls(t.R)}">${num(t.R)}${t.risk_nominal ? "*" : ""}</td><td>${num(t.mirror_R)}</td>
        <td>${num(t.mfe_R)}</td><td>${num(t.mae_R)}</td><td>${t.source}</td><td>${t.tag}</td><td>${t.reason}</td></tr>`).join("") + "</table></div>";
  }
  h += `<h4>Read this first</h4><div class="note">Coin flip R = (your trade + its mirror) / 2: what a random direction earns with your
    timing, stop and holding time. Direction R = (your trade − mirror) / 2: what your choice of direction added. Grey rows have
    fewer than 30 trades. R with * = trade without a stop, measured against the account's risk percent; no mirror for those.<br>${r.caveats.join("<br>")}</div>`;
  $("statsbody").innerHTML = h; $("stats").classList.add("show");
}
$("statsbtn").onclick = () => SID && openStats();
$("statsclose").onclick = () => $("stats").classList.remove("show");

// ------------------------------------------------------------------ trade journal analyzer
let JSRC = "";
const jDate = new Intl.DateTimeFormat("de-DE", { timeZone: "UTC", day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" });
const inSession = () => SID && !$("home").classList.contains("show");
async function openJournal(source) {
  $("journal").classList.add("show"); $("jerr").textContent = "";
  const j = await api("/api/journal/sources" + (inSession() ? "?sid=" + SID : ""));
  const n = (a) => `${a.name} (${a.trades} trade${a.trades === 1 ? "" : "s"})`;
  const groups = [["This session", j.session.map((a) => ["session:" + a.id, n(a)])],
    ["Replay, all saved sessions", j.replay.map((a) => ["replay:" + a.name, n(a)])],
    ["Imported files", j.files.map((f) => ["file:" + f, f])]].filter((g) => g[1].length);
  const all = groups.flatMap((g) => g[1].map((o) => o[0]));
  JSRC = all.includes(source) ? source : all.includes(JSRC) ? JSRC : all[0] || "";
  const box = $("jsrc"); box.innerHTML = "";
  for (const [label, opts] of groups) box.append(el("optgroup", { label }, opts.map(([v, t]) => el("option", { value: v, text: t, selected: v === JSRC }))));
  renderJournal();
}
function jGroupTable(title, groups, unit) {
  const keys = Object.keys(groups); if (!keys.length) return "";
  return `<div><h4>${title}</h4><table class="num"><tr><th></th><th>Trades</th><th>Net P/L</th><th>Avg</th><th>Win %</th><th>t</th></tr>` +
    keys.map((k) => { const g = groups[k]; return `<tr class="${g.reliable ? "" : "weak"}"><td>${k}${unit || ""}</td><td>${g.n}</td>
      <td class="${cls(g.net)}">${money(g.net)}</td><td class="${cls(g.avg)}">${money(g.avg)}</td><td>${g.win_rate.toFixed(0)}</td><td>${num(g.t)}</td></tr>`; }).join("") + "</table></div>";
}
function jDraw(cv, ys, bars, base) {
  const r = cv.getBoundingClientRect(), d = window.devicePixelRatio || 1, g = cv.getContext("2d");
  cv.width = r.width * d; cv.height = r.height * d; g.setTransform(d, 0, 0, d, 0, 0);
  const W = r.width, H = r.height, padR = 74, lo = Math.min(base, ...ys), hi = Math.max(base, ...ys), span = hi - lo || 1;
  const Y = (v) => 8 + (hi - v) / span * (H - 16);
  g.font = "11px Consolas, monospace"; g.textBaseline = "middle";
  g.strokeStyle = "#2a323d"; g.beginPath(); g.moveTo(0, Math.round(Y(base)) + 0.5); g.lineTo(W - padR, Math.round(Y(base)) + 0.5); g.stroke();
  if (bars) {
    const bw = (W - padR) / ys.length;
    ys.forEach((v, i) => { g.fillStyle = v > 0 ? C.up : C.dn; const y0 = Y(base), y1 = Y(v);
      g.fillRect(i * bw, Math.min(y0, y1), Math.max(1, bw - 1), Math.max(1, Math.abs(y1 - y0))); });
  } else {
    const X = (i) => i / Math.max(1, ys.length - 1) * (W - padR - 4) + 2;
    g.strokeStyle = ys[ys.length - 1] >= base ? C.up : C.dn; g.lineWidth = 1.5; g.beginPath();
    ys.forEach((v, i) => i ? g.lineTo(X(i), Y(v)) : g.moveTo(X(i), Y(v))); g.stroke(); g.lineWidth = 1;
  }
  g.fillStyle = C.dim; g.fillText(money(hi, 0), W - padR + 6, 8); g.fillText(money(lo, 0), W - padR + 6, H - 8);
  if (Y(base) > 22 && Y(base) < H - 22) g.fillText(money(base, 0), W - padR + 6, Y(base));
}
async function renderJournal() {
  const src = JSRC = $("jsrc").value, body = $("jbody"), isFile = src.startsWith("file:");
  $("jremove").hidden = !isFile; $("jbal").disabled = !isFile; $("jerr").textContent = "";
  if (!src) { body.innerHTML = `<div class="note" style="margin-top:14px">Nothing to analyze yet. Import the trade history export of
    your broker (CSV), or close a trade in a session.</div>`; $("jbal").value = ""; return; }
  if (isFile) $("jbal").value = localStorage.getItem("tr_jbal_" + src) || "10000";
  let s;
  try { s = await api(`/api/journal/analyze?source=${encodeURIComponent(src)}${isFile ? "&balance=" + (+$("jbal").value || 10000) : ""}${inSession() ? "&sid=" + SID : ""}`); }
  catch (e) { body.innerHTML = ""; $("jerr").textContent = e.message; return; }
  if (src !== $("jsrc").value) return;
  if (!isFile) $("jbal").value = s.initial ?? "";
  if (!s.n) { body.innerHTML = `<div class="note" style="margin-top:14px">No closed trades in this source yet.</div>`; return; }
  const tile = (v, l, c = "") => `<div class="tile"><b class="num ${c}">${v}</b><span>${l}</span></div>`;
  const hidden = s.trades.some((t) => t.blind);
  let h = `<div class="note" style="margin:10px 0 2px">${hidden ? "Contains blind days, dates hidden." : jDate.format(s.start_ms) + " to " + jDate.format(s.end_ms)}
    ${s.reliable ? "" : ` &nbsp;<span class="warn">Fewer than ${s.min_n} trades: a first impression, not a result.</span>`}
    ${s.info && s.info.skipped ? ` &nbsp;<span class="warn">${s.info.skipped} rows of the file could not be read.</span>` : ""}</div><div class="tiles">` +
    tile(s.n, "trades") + tile(s.win_rate.toFixed(1) + " %", "win rate") +
    tile(s.profit_factor == null ? "–" : s.profit_factor.toFixed(2), "profit factor", s.profit_factor == null ? "" : cls(s.profit_factor - 1)) +
    tile(money(s.net_profit), "net profit", cls(s.net_profit)) +
    tile(`${money(s.max_drawdown)} (${s.max_drawdown_pct.toFixed(1)} %)`, "max drawdown", "dn") +
    tile(`${money(s.avg_win)} / ${money(s.avg_loss)}`, "avg win / loss") +
    tile(`${money(s.largest_win)} / ${money(s.largest_loss)}`, "largest win / loss") +
    tile(s.max_win_streak, "best streak (wins)") + tile(s.max_lose_streak, "worst streak (losses)") +
    tile(`${money(s.avg_trade)}${s.se_trade == null ? "" : " ± " + money(s.se_trade)}`, "avg trade ± SE", cls(s.avg_trade)) +
    tile(num(s.t_trade), "t (2 = significant)") +
    tile(s.avg_duration_min >= 90 ? (s.avg_duration_min / 60).toFixed(1) + " h" : s.avg_duration_min.toFixed(0) + " min", "avg holding time") + "</div>";
  h += `<div class="jcharts"><div><span>Equity curve (balance after each trade)</span><canvas id="jeq"></canvas></div>
    <div><span>Profit / loss per trade</span><canvas id="jpl"></canvas></div></div>`;
  h += `<div class="split">` + jGroupTable("By weekday (close)", s.by_weekday) + jGroupTable("By symbol", s.by_symbol) +
    jGroupTable("By side", s.by_side) + jGroupTable("By hour of entry", s.by_hour, " h") + "</div>";
  h += `<h4>Trades (latest ${s.trades.length})</h4><div class="scroll" style="max-height:320px; overflow:auto"><table class="num"><tr><th>Closed</th><th>Symbol</th>
    <th>Side</th><th>Volume</th><th>Open</th><th>Close</th><th>Net P/L</th><th>Comment</th></tr>` +
    s.trades.slice().reverse().map((t) => `<tr><td>${t.blind ? "hidden" : jDate.format(t.close_ms)}</td><td>${t.symbol}</td><td>${t.side > 0 ? "buy" : "sell"}</td>
      <td>${t.volume}</td><td>${t.open_price}</td><td>${t.close_price}</td><td class="${cls(t.net)}">${money(t.net)}</td><td>${t.comment || ""}</td></tr>`).join("") + "</table></div>";
  h += `<h4>Read this first</h4><div class="note">Money statistics depend on the position size of each trade; for an edge compare in R (Stats and the
    record on the home page). t = average trade divided by its standard error, |t| of 2 or more is the convention; grey rows have fewer than ${s.min_n} trades.
    A trade that closes at exactly zero counts as not won. Times are shown as written in the file; replay trades are in broker server time.
    ${src.startsWith("replay:") ? "Sessions are lined up in the order they were traded, each session starts again at the start balance." : ""}</div>`;
  body.innerHTML = h;
  jDraw($("jeq"), s.equity, false, s.initial); jDraw($("jpl"), s.pnl, true, 0);
}
async function importJournal(file) {
  $("jerr").textContent = "";
  try {
    const buf = await file.arrayBuffer(); let text;
    try { text = new TextDecoder("utf-8", { fatal: true }).decode(buf); } catch (x) { text = new TextDecoder("windows-1252").decode(buf); }
    const j = await api("/api/journal/import", { name: file.name, text });
    await openJournal("file:" + j.name);
    if ($("home").classList.contains("show")) { JH = await api("/api/journal/sources"); renderHome(); }
  } catch (e) { $("journal").classList.add("show"); $("jerr").textContent = e.message; }
}
$("jsrc").onchange = renderJournal;
$("jbal").onchange = () => { if (JSRC.startsWith("file:")) localStorage.setItem("tr_jbal_" + JSRC, $("jbal").value); renderJournal(); };
$("jimport").onclick = () => $("jfile").click();
$("jfile").onchange = (e) => { if (e.target.files[0]) importJournal(e.target.files[0]); e.target.value = ""; };
$("jremove").onclick = async () => {
  const name = JSRC.slice(5); if (!confirm(`Remove ${name} from the journal list? The file is moved to state/trash.`)) return;
  await api("/api/journal/file/" + encodeURIComponent(name), null, "DELETE"); JSRC = "";
  await openJournal(); if ($("home").classList.contains("show")) { JH = await api("/api/journal/sources"); renderHome(); }
};
$("jclose").onclick = () => $("journal").classList.remove("show");
$("journalbtn").onclick = () => openJournal();
$("j_open").onclick = () => openJournal();
$("j_import").onclick = () => $("jfile").click();
$("journal").addEventListener("dragover", (e) => e.preventDefault());
$("journal").addEventListener("drop", (e) => { e.preventDefault(); if (e.dataTransfer.files.length) importJournal(e.dataTransfer.files[0]); });

openHome();
