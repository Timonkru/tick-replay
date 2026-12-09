"use strict";
// Chart windows in the look of an MT5 chart: light chart, one-click panel in the corner, trade arrows,
// standard indicators (main window and sub windows) and objects (lines, rectangle, Fibonacci, text).
// Loaded after app.js; shares its globals ($, el, C, ST, ACTIVE, ...).

const THEMES = {
  light: { bg: "#f7f4ec", grid: "#e2dccd", axis: "#1d1d1d", dim: "#6d6a62", upBody: "#ffffff", upLine: "#111111",
    dnBody: "#111111", dnLine: "#111111", bid: "#8c8c8c", ask: "#d23c3c", cross: "#8a867c", crossBox: "#2b2b2b",
    crossText: "#ffffff", pos: "#1565c0", sl: "#d32f2f", tp: "#2e7d32", pend: "#b26a00", ghost: "#8a867c",
    buy: "#1565c0", sell: "#d32f2f", day: "#cfc7b4", news: "#c2410c", newsLo: "#9a958a", label: "#ffffff",
    obj: "#1565c0", sep: "#cfc7b4", ind: ["#1565c0", "#c2185b", "#2e7d32", "#ef6c00", "#6a1b9a", "#00838f"] },
  dark: { bg: "#0e1116", grid: "#1a2029", axis: "#aab4c0", dim: "#7d8794", upBody: "#2fa37c", upLine: "#2fa37c",
    dnBody: "#d9534f", dnLine: "#d9534f", bid: "#aab4c0", ask: "#56606d", cross: "#3d4856", crossBox: "#2b3644",
    crossText: "#d5dbe3", pos: "#5b9bd5", sl: "#d9534f", tp: "#2fa37c", pend: "#d8a84a", ghost: "#7d8794",
    buy: "#5b9bd5", sell: "#e0615c", day: "#2c3644", news: "#e0803a", newsLo: "#7d8794", label: "#0b0d11",
    obj: "#5b9bd5", sep: "#252c36", ind: ["#5b9bd5", "#e07bb0", "#2fa37c", "#e0a040", "#b08de0", "#4fc3c3"] },
};
let THEME = localStorage.getItem("tr_theme") || "light";
const TH = () => THEMES[THEME] || THEMES.light;
let SHIFT = Math.max(0.02, Math.min(0.6, +localStorage.getItem("tr_shift") || 0.18));   // MT5 "chart shift", share of the width
function setTheme(t) { THEME = t; localStorage.setItem("tr_theme", t); document.body.classList.toggle("lightcharts", t === "light"); for (const c of charts) c.draw(); }
document.body.classList.toggle("lightcharts", THEME === "light");
const lineRole = (c) => c === C.blue ? "pos" : c === C.dn ? "sl" : c === C.up ? "tp" : c === C.acc ? "pend" : c === C.dim ? "ghost" : null;
const lineColor = (c) => TH()[lineRole(c)] || c;

// MT5 shows the last two digits of a quote large
function ocPriceHtml(v, dg) {
  const s = v.toFixed(dg); let n = 0, k = s.length;
  while (k > 0 && n < 2) { k--; if (s[k] !== ".") n++; }
  return `<small>${s.slice(0, k)}</small>${s.slice(k)}`;
}

// ------------------------------------------------------------------ indicators
const IND_DEFS = {
  ma: { name: "Moving Average", win: "main", params: { period: 20, method: "EMA" } },
  bb: { name: "Bollinger Bands", win: "main", params: { period: 20, deviation: 2 } },
  sar: { name: "Parabolic SAR", win: "main", params: { step: 0.02, maximum: 0.2 } },
  channel: { name: "Price Channel", win: "main", params: { period: 20 } },
  rsi: { name: "RSI", win: "sub", params: { period: 14 }, levels: [30, 70], range: [0, 100] },
  stoch: { name: "Stochastic", win: "sub", params: { k: 5, d: 3, slowing: 3 }, levels: [20, 80], range: [0, 100] },
  macd: { name: "MACD", win: "sub", params: { fast: 12, slow: 26, signal: 9 }, zero: true },
  atr: { name: "ATR", win: "sub", params: { period: 14 } },
};
const MA_METHODS = ["SMA", "EMA", "SMMA", "LWMA"];
let IND = {}; try { IND = JSON.parse(localStorage.getItem("tr_ind") || "{}"); } catch (e) { IND = {}; }
const saveInd = () => localStorage.setItem("tr_ind", JSON.stringify(IND));
const indOf = (sym) => IND[sym] || (IND[sym] = []);

function sma(a, n) { const o = new Array(a.length).fill(null); let s = 0, k = 0;
  for (let i = 0; i < a.length; i++) { if (a[i] == null) { s = 0; k = 0; continue; } s += a[i]; k++; if (k > n) { s -= a[i - n]; k = n; } if (k === n) o[i] = s / n; } return o; }
function ema(a, n, alpha) { const o = new Array(a.length).fill(null), w = alpha || 2 / (n + 1); let prev = null, s = 0, k = 0;
  for (let i = 0; i < a.length; i++) { const v = a[i]; if (v == null) continue;
    if (prev == null) { s += v; k++; if (k === n) { prev = s / n; o[i] = prev; } } else { prev = prev + w * (v - prev); o[i] = prev; } } return o; }
function lwma(a, n) { const o = new Array(a.length).fill(null), den = n * (n + 1) / 2;
  for (let i = n - 1; i < a.length; i++) { let s = 0, ok = true; for (let j = 0; j < n; j++) { const v = a[i - j]; if (v == null) { ok = false; break; } s += v * (n - j); } if (ok) o[i] = s / den; } return o; }
const maOf = (a, n, m) => m === "SMA" ? sma(a, n) : m === "SMMA" ? ema(a, n, 1 / n) : m === "LWMA" ? lwma(a, n) : ema(a, n);
function rolling(a, n, f) { const o = new Array(a.length).fill(null); for (let i = n - 1; i < a.length; i++) o[i] = f(a.slice(i - n + 1, i + 1)); return o; }

function computeInd(ind, bars) {
  const p = ind.params, C_ = bars.map((b) => b[4]), H_ = bars.map((b) => b[2]), L_ = bars.map((b) => b[3]);
  switch (ind.type) {
    case "ma": return { lines: [maOf(C_, +p.period, p.method)] };
    case "bb": { const n = +p.period, mid = sma(C_, n), sd = rolling(C_, n, (w) => { const m = w.reduce((s, v) => s + v, 0) / n;
      return Math.sqrt(w.reduce((s, v) => s + (v - m) ** 2, 0) / n); });
      return { lines: [mid, mid.map((m, i) => m == null ? null : m + p.deviation * sd[i]), mid.map((m, i) => m == null ? null : m - p.deviation * sd[i])] }; }
    case "channel": return { lines: [rolling(H_, +p.period, (w) => Math.max(...w)), rolling(L_, +p.period, (w) => Math.min(...w))] };
    case "sar": { const o = new Array(bars.length).fill(null); if (bars.length < 3) return { dots: o };
      let up = C_[1] >= C_[0], af = +p.step, ep = up ? H_[0] : L_[0], sar = up ? L_[0] : H_[0];
      for (let i = 1; i < bars.length; i++) {
        sar = sar + af * (ep - sar);
        if (up) { sar = Math.min(sar, L_[i - 1], i > 1 ? L_[i - 2] : L_[i - 1]);
          if (L_[i] < sar) { up = false; sar = ep; ep = L_[i]; af = +p.step; } else if (H_[i] > ep) { ep = H_[i]; af = Math.min(+p.maximum, af + +p.step); } }
        else { sar = Math.max(sar, H_[i - 1], i > 1 ? H_[i - 2] : H_[i - 1]);
          if (H_[i] > sar) { up = true; sar = ep; ep = H_[i]; af = +p.step; } else if (L_[i] < ep) { ep = L_[i]; af = Math.min(+p.maximum, af + +p.step); } }
        o[i] = sar;
      } return { dots: o }; }
    case "rsi": { const n = +p.period, o = new Array(bars.length).fill(null); let g = 0, l = 0;
      for (let i = 1; i < bars.length; i++) { const d = C_[i] - C_[i - 1], up = Math.max(d, 0), dn = Math.max(-d, 0);
        if (i <= n) { g += up / n; l += dn / n; if (i === n) o[i] = l === 0 ? 100 : 100 - 100 / (1 + g / l); }
        else { g = (g * (n - 1) + up) / n; l = (l * (n - 1) + dn) / n; o[i] = l === 0 ? 100 : 100 - 100 / (1 + g / l); } }
      return { lines: [o] }; }
    case "stoch": { const k = +p.k, sl = +p.slowing, num = new Array(bars.length).fill(null), den = new Array(bars.length).fill(null);
      for (let i = k - 1; i < bars.length; i++) { const hh = Math.max(...H_.slice(i - k + 1, i + 1)), ll = Math.min(...L_.slice(i - k + 1, i + 1));
        num[i] = C_[i] - ll; den[i] = hh - ll; }
      const sn = rolling(num, sl, (w) => w.some((v) => v == null) ? null : w.reduce((s, v) => s + v, 0)),
        sd = rolling(den, sl, (w) => w.some((v) => v == null) ? null : w.reduce((s, v) => s + v, 0));
      const K = sn.map((v, i) => v == null || !sd[i] ? (v == null ? null : 50) : 100 * v / sd[i]);
      return { lines: [K, sma(K, +p.d)] }; }
    case "macd": { const f = ema(C_, +p.fast), s = ema(C_, +p.slow), m = f.map((v, i) => v == null || s[i] == null ? null : v - s[i]);
      return { hist: m, lines: [sma(m, +p.signal)] }; }
    case "atr": { const tr = bars.map((b, i) => i ? Math.max(b[2] - b[3], Math.abs(b[2] - C_[i - 1]), Math.abs(b[3] - C_[i - 1])) : b[2] - b[3]);
      return { lines: [sma(tr, +p.period)] }; }
  }
  return {};
}
const indLabel = (ind) => {
  const p = ind.params, d = IND_DEFS[ind.type];
  return ind.type === "ma" ? `${p.method}(${p.period})` : ind.type === "bb" ? `Bands(${p.period}, ${p.deviation})`
    : ind.type === "sar" ? `SAR(${p.step}, ${p.maximum})` : ind.type === "stoch" ? `Stoch(${p.k}, ${p.d}, ${p.slowing})`
    : ind.type === "macd" ? `MACD(${p.fast}, ${p.slow}, ${p.signal})` : `${d.name}(${p.period})`;
};

// ------------------------------------------------------------------ objects (drawing tools)
const OBJ_DEFS = {
  ruler: { name: "Lot size", pts: 2 }, hline: { name: "Horizontal Line", pts: 1 }, vline: { name: "Vertical Line", pts: 1 }, trend: { name: "Trend Line", pts: 2 },
  rect: { name: "Rectangle", pts: 2 }, fib: { name: "Fibonacci Retracement", pts: 2 }, fibext: { name: "Fibonacci Extension", pts: 3 },
  text: { name: "Text", pts: 1 },
};
const FIB_LEVELS = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1, 1.618];
const FIBEXT_LEVELS = [0, 0.618, 1, 1.272, 1.618, 2, 2.618];
let OBJS = {}; try { OBJS = JSON.parse(localStorage.getItem("tr_objs") || "{}"); } catch (e) { OBJS = {}; }
const saveObjs = () => localStorage.setItem("tr_objs", JSON.stringify(OBJS));
const objsOf = (sym) => OBJS[sym] || (OBJS[sym] = []);
let TOOL = "cursor";
function setTool(t) {
  TOOL = t;
  for (const b of document.querySelectorAll("[data-tool]")) b.classList.toggle("on", b.dataset.tool === t);
  for (const c of charts) { c.mk = null; c.draw(); }
}
const distSeg = (px, py, x1, y1, x2, y2) => { const dx = x2 - x1, dy = y2 - y1, L = dx * dx + dy * dy;
  const u = L ? Math.max(0, Math.min(1, ((px - x1) * dx + (py - y1) * dy) / L)) : 0;
  return Math.hypot(px - (x1 + u * dx), py - (y1 + u * dy)); };

// ------------------------------------------------------------------ the chart window
const charts = [];
let ACTIVE = null, pickField = null;
const TF_CYCLE = [60, 300, 900, 3600];
let TRADES = [];                     // closed trades of this session (arrows on the chart)

class Chart {
  constructor(sym, tf) {
    this.sym = sym; this.tf = tf; this.bars = []; this.barW = 7; this.offset = 0; this.bid = null; this.ask = null;
    this.mouse = null; this.drag = null; this.pan = null; this.lines = []; this.yMin = 0; this.yMax = 1; this.plot = null;
    this.newsHit = []; this.selObj = null; this.mk = null; this.odrag = null; this.geo = null;
    this.manual = null; this.axDrag = null; this.ruler = null;           // fixed price scale, axis drag, lot size ruler
    this.titleEl = el("b", { className: "ptitle" });
    this.symSel = el("select", { title: "market of this chart", onchange: (e) => { this.sym = e.target.value; this.bars = [];
      this.offset = 0; this.selObj = null; this.load(); savePanes(); expKey = ""; this.caption(); if (this === ACTIVE) activeChanged(true); } },
      SESSION_SYMS.map((s) => el("option", { value: s, text: s, selected: s === sym })));
    this.chips = el("span", { className: "sp" });
    this.cv = el("canvas");
    this.bidEl = el("span", { className: "px", text: "–" }); this.askEl = el("span", { className: "px", text: "–" });
    this.sizeEl = el("input", { type: "number", step: "0.01", value: $("ocsize").value, title: "volume: lots, or risk percent in risk mode",
      oninput: (e) => { $("ocsize").value = e.target.value; syncSizes(this); levelsChanged(); } });
    const bump = (d) => () => { const st = ocMode === "lots" ? 0.1 : 0.05, v = Math.max(st, Math.round(((+this.sizeEl.value || 0) + d * st) / st) * st);
      this.sizeEl.value = v.toFixed(2); this.sizeEl.oninput({ target: this.sizeEl }); };
    this.oc = el("div", { className: "oc" }, [
      el("button", { className: "sell", title: "sell at market", onclick: () => { setActive(this); order(-1); } }, [el("span", { className: "lbl", text: "SELL" }), this.bidEl]),
      el("div", { className: "vol" }, [el("button", { text: "▾", title: "less", onclick: bump(-1) }), this.sizeEl, el("button", { text: "▴", title: "more", onclick: bump(1) })]),
      el("button", { className: "buy", title: "buy at market", onclick: () => { setActive(this); order(1); } }, [el("span", { className: "lbl", text: "BUY" }), this.askEl])]);
    this.root = el("div", { className: "pane" }, [
      el("div", { className: "phead" }, [this.titleEl, this.symSel, this.chips,
        el("button", { text: "Experts", title: "attach an expert (EA) to this chart", onclick: () => openAttach(this) })]),
      el("div", { className: "pbody" }, [this.cv, this.oc])]);
    this.caption();
    this.root.addEventListener("dragover", (e) => e.preventDefault());
    this.root.addEventListener("drop", (e) => { e.preventDefault();
      if (e.dataTransfer.files.length) { installExpertFile(e.dataTransfer.files[0], this); return; }
      const d = e.dataTransfer.getData("text/plain"); if (!d) return;
      try { const it = JSON.parse(d); if (it.type) { setActive(this); openAttach(this, it); } } catch (x) { /* not an expert */ } });
    this.ctx = this.cv.getContext("2d");
    this.root.addEventListener("mousedown", () => setActive(this), true);
    const cv = this.cv;
    cv.addEventListener("mousemove", (e) => {
      const r = cv.getBoundingClientRect(); this.mouse = { x: e.clientX - r.left, y: e.clientY - r.top };
      if (this.shiftDrag) { SHIFT = Math.max(0.02, Math.min(0.6, (this.plot.w - this.mouse.x) / this.plot.w)); for (const x of charts) x.draw(); }
      else if (this.axDrag) { const d = this.axDrag;
        if (d.kind === "y") this.manual = { mid: d.mid, span: Math.max(d.span * 0.02, d.span * Math.exp((this.mouse.y - d.y) / 140)) };
        else this.barW = Math.max(1.5, Math.min(60, d.barW * Math.exp((this.mouse.x - d.x) / 160))); }
      else if (this.ruler && this.ruler.live) this.ruler.b = this.snap(this.mouse.y);
      else if (this.drag) { this.drag.price = this.price(this.mouse.y); if (this.drag.ghost) this.ghostLook(this.drag); }
      else if (this.odrag) this.moveObj();
      else if (this.mk) this.mk.pts[this.mk.pts.length - 1] = this.pt();
      else if (this.pan) { this.offset = Math.max(0, Math.min(this.bars.length - 5, this.pan.o + (this.mouse.x - this.pan.x) / this.barW));
        if (this.manual && this.pan.mid != null) this.manual.mid = this.pan.mid + (this.mouse.y - this.pan.y) * this.manual.span / this.plot.h; }
      const k = !this.drag && TOOL === "cursor" && this.killAt(this.mouse.x, this.mouse.y);
      const ho = !k && TOOL === "cursor" && !this.drag && this.hitObj(this.mouse.x, this.mouse.y);
      const ax = this.axisAt(this.mouse.x, this.mouse.y), sh = this.shiftAt(this.mouse.x, this.mouse.y);
      cv.style.cursor = this.shiftDrag || (sh && TOOL === "cursor") ? "ew-resize" : this.axDrag ? (this.axDrag.kind === "y" ? "ns-resize" : "ew-resize") : TOOL === "cursor" && ax ? (ax === "y" ? "ns-resize" : "ew-resize")
        : TOOL !== "cursor" ? "crosshair" : k ? "pointer" : this.drag || this.near(this.mouse.y, true) ? "ns-resize"
        : this.odrag || ho ? "move" : "crosshair";
      const tip = k ? k.killLabel : ""; if (cv.title !== tip) cv.title = tip;
      this.draw();
    });
    cv.addEventListener("mousedown", (e) => {
      if (e.button !== 0 || !this.mouse || !this.plot) return;
      if (pickField) { $(pickField).value = roundTo(this.price(this.mouse.y), this.sym); pickField = null; levelsChanged(); return; }
      if (TOOL === "ruler") { const p = this.snap(Math.max(this.plot.t, Math.min(this.plot.t + this.plot.h, this.mouse.y)));
        this.ruler = { a: p, b: p, x: this.mouse.x, live: true }; return; }
      if (this.mk || TOOL !== "cursor") { this.objDown(); return; }
      if (this.shiftAt(this.mouse.x, this.mouse.y)) { this.shiftDrag = true; return; }      // the chart shift marker
      const ax = this.axisAt(this.mouse.x, this.mouse.y);      // drag the price axis = scale prices, the time axis = bar width
      if (ax) { this.axDrag = ax === "y" ? { kind: "y", y: this.mouse.y, mid: (this.yMax + this.yMin) / 2, span: this.yMax - this.yMin }
        : { kind: "x", x: this.mouse.x, barW: this.barW }; return; }
      if (this.ruler) { this.ruler = null; this.draw(); }
      const k = this.killAt(this.mouse.x, this.mouse.y);
      if (k) { k.kill(); return; }                // the small x at the right end of a line
      let ln = this.near(this.mouse.y, true);
      if (ln && !ln.set) {            // the line of an open position: pull a new stop or target out of it
        const s = ln.spawn;
        ln = { price: ln.price, ghost: s, dash: [2, 2], color: C.dim, label: "SL / TP",
          set: (v) => { const f = this.ghostField(s, v); if (f) send({ cmd: "modify", account: s.account, id: s.id, [f]: v }); } };
        this.lines.push(ln);
      }
      if (ln) { this.drag = ln; return; }
      const ho = this.hitObj(this.mouse.x, this.mouse.y);
      if (ho) { this.selObj = ho.obj.id; this.odrag = { obj: ho.obj, idx: ho.idx, x: this.mouse.x, p: this.price(this.mouse.y),
        orig: JSON.parse(JSON.stringify(ho.obj.pts)) }; this.draw(); return; }
      this.selObj = null;
      this.pan = { x: this.mouse.x, o: this.offset, y: this.mouse.y, mid: this.manual ? this.manual.mid : null };
    });
    cv.addEventListener("mouseleave", () => { this.mouse = null; this.draw(); });
    cv.addEventListener("dblclick", (e) => {
      const r0 = cv.getBoundingClientRect(); this.mouse = { x: e.clientX - r0.left, y: e.clientY - r0.top };
      if (this.axisAt(this.mouse.x, this.mouse.y) === "y") { this.manual = null; this.draw(); return; }      // back to automatic scale
      if (TOOL === "cursor" && !this.hitObj(this.mouse.x, this.mouse.y)) { this.offset = 0; this.draw(); } });
    cv.addEventListener("contextmenu", (e) => { e.preventDefault(); if (this.mk) { this.mk = null; setTool("cursor"); return; } setActive(this); openCtx(this, e); });
    cv.addEventListener("wheel", (e) => {
      e.preventDefault(); this.barW = Math.max(2, Math.min(40, this.barW * (e.deltaY < 0 ? 1.15 : 0.87))); this.draw();
    }, { passive: false });
  }
  get digits() { return digits(this.sym); }
  shiftAt(x, y) { const a = this.plot; return !!a && this.padR != null && Math.abs(x - (a.w - this.padR)) <= 6 && y >= a.t - 2 && y <= a.t + 12; }
  axisAt(x, y) { const a = this.plot; if (!a) return null;
    if (x > a.w + 2 && y >= a.t && y <= a.t + a.h) return "y";
    if (y > this.h - 20 && x < a.w) return "x"; return null; }
  rulerUp() {                                         // the measured distance becomes the stop distance of the one-click order
    const r = this.ruler; if (!r || !r.live) return; r.live = false;
    const dist = Math.abs(r.a - r.b); setTool("cursor");
    if (dist < 10 ** -this.digits) { this.ruler = null; return; }
    $("sldist").value = dist.toFixed(this.digits);
    const L = rulerLots(this.sym, dist);
    if (ocMode === "lots" && L.length && L[0].lots > 0) { $("ocsize").value = L[0].lots.toFixed(2); syncSizes(); }
    levelsChanged();
    addLog({ text: `Lot size for a stop of ${dist.toFixed(this.digits)}: ` + L.map((x) => `${x.name} ${x.lots.toFixed(2)} lots (${x.risk} %)`).join(", ") });
  }
  caption() { const t = `${this.sym},${(TFS.find(([s]) => s === this.tf) || [0, ""])[1]}`; if (this.titleEl.textContent !== t) this.titleEl.textContent = t; }
  setTf(tf) { this.tf = tf; this.caption(); this.load(); savePanes(); markTf(); }
  resize() {
    const r = this.cv.parentElement.getBoundingClientRect(), d = window.devicePixelRatio || 1;
    this.cv.width = r.width * d; this.cv.height = r.height * d;
    this.ctx.setTransform(d, 0, 0, d, 0, 0); this.w = r.width; this.h = r.height; this.draw();
  }
  async load() {
    if (!SID) return;
    const sym = this.sym, tf = this.tf;
    const j = await api(`/api/bars?sid=${SID}&symbol=${sym}&tf=${tf}&n=1500`);
    if (sym !== this.sym || tf !== this.tf) return;
    this.bars = j.bars;
    const q = ST && ST.quotes[sym]; if (q) { this.bid = q[0]; this.ask = q[1]; }
    this.draw(); if (this === ACTIVE) { drawDom(); BARSTATS.at = 0; }
  }
  tick(t, bid, ask) {
    const b0 = Math.floor(t / (this.tf * 1000)) * this.tf * 1000, last = this.bars[this.bars.length - 1];
    if (last && last[0] === b0) { if (bid > last[2]) last[2] = bid; if (bid < last[3]) last[3] = bid; last[4] = bid; }
    else if (!last || b0 > last[0]) this.bars.push([b0, bid, bid, bid, bid]);
    this.bid = bid; this.ask = ask;
  }
  y(p) { const a = this.plot; return a.t + (this.yMax - p) / (this.yMax - this.yMin) * a.h; }
  price(y) { const a = this.plot; return this.yMax - (y - a.t) / a.h * (this.yMax - this.yMin); }
  // bar index <-> time, extrapolated beyond the loaded bars (objects can sit in the future)
  ti(t) { const b = this.bars, n = b.length, tf = this.tf * 1000; if (!n) return 0;
    if (t < b[0][0]) return Math.floor((t - b[0][0]) / tf);
    if (t >= b[n - 1][0]) return n - 1 + Math.floor((t - b[n - 1][0]) / tf);
    let lo = 0, hi = n - 1; while (lo < hi) { const m = (lo + hi + 1) >> 1; if (b[m][0] <= t) lo = m; else hi = m - 1; } return lo; }
  it(i) { const b = this.bars, n = b.length, tf = this.tf * 1000; if (!n) return 0;
    return i < 0 ? b[0][0] + i * tf : i >= n ? b[n - 1][0] + (i - n + 1) * tf : b[i][0]; }
  tx(t) { const g = this.geo; return g ? g.x0 + (this.ti(t) - g.start) * this.barW : 0; }
  xt(x) { const g = this.geo; return g ? this.it(Math.round((x - g.x0) / this.barW) + g.start) : 0; }
  pt() { const a = this.plot, y = Math.max(a.t, Math.min(a.t + a.h, this.mouse.y));
    return { t: this.xt(Math.min(this.mouse.x, a.w - 1)), p: roundTo(this.price(y), this.sym) }; }

  // --- objects
  objDown() {
    const pt = this.pt();
    if (this.mk) {                                   // click-by-click creation
      this.mk.pts[this.mk.pts.length - 1] = pt;
      if (this.mk.pts.length < OBJ_DEFS[this.mk.type].pts) this.mk.pts.push({ ...pt }); else this.finishObj();
      return;
    }
    const type = TOOL, need = OBJ_DEFS[type].pts;
    const o = { id: Date.now().toString(36) + Math.random().toString(36).slice(2, 5), type, pts: [pt], color: TH().obj };
    if (need === 1) {
      if (type === "text") { const t = prompt("Text"); if (!t) { setTool("cursor"); return; } o.text = t; }
      this.mk = o; this.finishObj(); return;
    }
    o.pts.push({ ...pt }); this.mk = o; this.mkDown = { ...this.mouse };
  }
  objUp() {                                          // dragging out the second point finishes a two-point object
    if (!this.mk || !this.mkDown || !this.mouse) return;
    const moved = Math.hypot(this.mouse.x - this.mkDown.x, this.mouse.y - this.mkDown.y) > 4; this.mkDown = null;
    if (!moved) return;
    if (this.mk.pts.length < OBJ_DEFS[this.mk.type].pts) this.mk.pts.push({ ...this.mk.pts[this.mk.pts.length - 1] }); else this.finishObj();
  }
  finishObj() { const o = this.mk; this.mk = null; objsOf(this.sym).push(o); saveObjs(); this.selObj = o.id; setTool("cursor"); }
  moveObj() {
    const d = this.odrag, o = d.obj;
    if (d.idx >= 0) { o.pts[d.idx] = this.pt(); return; }
    const di = Math.round((this.mouse.x - d.x) / this.barW), dp = this.price(this.mouse.y) - d.p;
    o.pts = d.orig.map((q) => ({ t: this.it(this.ti(q.t) + di), p: roundTo(q.p + dp, this.sym) }));
  }
  deleteObj(id) { const L = objsOf(this.sym), i = L.findIndex((o) => o.id === id); if (i >= 0) { L.splice(i, 1); saveObjs(); } this.selObj = null; for (const c of charts) c.draw(); }
  objGeo(o) {                                        // screen geometry used for drawing and for hit tests
    const P = o.pts.map((q) => ({ x: this.tx(q.t), y: this.y(q.p) })), a = this.plot, out = { P, segs: [], levels: [] };
    if (o.type === "hline") out.segs.push([0, P[0].y, a.w, P[0].y]);
    else if (o.type === "vline") out.segs.push([P[0].x, a.t, P[0].x, a.t + a.h]);
    else if (o.type === "trend") out.segs.push([P[0].x, P[0].y, P[1].x, P[1].y]);
    else if (o.type === "rect") { const [x1, x2] = [Math.min(P[0].x, P[1].x), Math.max(P[0].x, P[1].x)], [y1, y2] = [Math.min(P[0].y, P[1].y), Math.max(P[0].y, P[1].y)];
      out.box = [x1, y1, x2, y2]; out.segs.push([x1, y1, x2, y1], [x2, y1, x2, y2], [x2, y2, x1, y2], [x1, y2, x1, y1]); }
    else if (o.type === "fib" && P.length > 1) { const x1 = Math.min(P[0].x, P[1].x), x2 = Math.max(Math.max(P[0].x, P[1].x), x1 + 120);
      for (const l of FIB_LEVELS) { const p = o.pts[1].p + (o.pts[0].p - o.pts[1].p) * l; out.levels.push([l, p]); const y = this.y(p); out.segs.push([x1, y, x2, y]); }
      out.diag = [P[0].x, P[0].y, P[1].x, P[1].y]; }
    else if (o.type === "fibext" && P.length > 1) {
      out.diag = P.length > 2 ? [[P[0].x, P[0].y, P[1].x, P[1].y], [P[1].x, P[1].y, P[2].x, P[2].y]] : [[P[0].x, P[0].y, P[1].x, P[1].y]];
      if (P.length > 2) { const x1 = P[2].x, x2 = Math.max(P[1].x, P[2].x) + 140;
        for (const l of FIBEXT_LEVELS) { const p = o.pts[2].p + (o.pts[1].p - o.pts[0].p) * l; out.levels.push([l, p]); const y = this.y(p); out.segs.push([x1, y, x2, y]); } } }
    else if (o.type === "text") out.text = [P[0].x, P[0].y];
    return out;
  }
  hitObj(x, y) {
    if (!this.plot || !this.geo) return null;
    const L = objsOf(this.sym);
    for (let k = L.length - 1; k >= 0; k--) {
      const o = L[k], G = this.objGeo(o);
      if (o.id === this.selObj || o.type !== "hline") for (let i = 0; i < G.P.length; i++) if (Math.hypot(G.P[i].x - x, G.P[i].y - y) < 7) return { obj: o, idx: i };
      if (G.segs.some(([x1, y1, x2, y2]) => distSeg(x, y, x1, y1, x2, y2) < 5)) return { obj: o, idx: -1 };
      const diags = G.diag ? (Array.isArray(G.diag[0]) ? G.diag : [G.diag]) : [];
      if (diags.some(([x1, y1, x2, y2]) => distSeg(x, y, x1, y1, x2, y2) < 5)) return { obj: o, idx: -1 };
      if (G.box && x > G.box[0] && x < G.box[2] && y > G.box[1] && y < G.box[3]) return { obj: o, idx: -1 };
      if (G.text) { this.ctx.font = "12px Segoe UI, sans-serif"; const w = this.ctx.measureText(o.text).width;
        if (x >= G.text[0] - 2 && x <= G.text[0] + w + 2 && y >= G.text[1] - 14 && y <= G.text[1] + 2) return { obj: o, idx: -1 }; }
    }
    return null;
  }
  drawObj(g, o, sel) {
    const G = this.objGeo(o), T = TH(), col = o.color || T.obj, dg = this.digits;
    g.strokeStyle = col; g.fillStyle = col; g.lineWidth = sel ? 1.6 : 1;
    if (G.box) { g.globalAlpha = 0.12; g.fillRect(G.box[0], G.box[1], G.box[2] - G.box[0], G.box[3] - G.box[1]); g.globalAlpha = 1; }
    const diags = G.diag ? (Array.isArray(G.diag[0]) ? G.diag : [G.diag]) : [];
    g.setLineDash([4, 4]); for (const [x1, y1, x2, y2] of diags) { g.beginPath(); g.moveTo(x1, y1); g.lineTo(x2, y2); g.stroke(); } g.setLineDash([]);
    for (const [x1, y1, x2, y2] of G.segs) { g.beginPath(); g.moveTo(Math.round(x1) + 0.5, Math.round(y1) + 0.5); g.lineTo(Math.round(x2) + 0.5, Math.round(y2) + 0.5); g.stroke(); }
    g.font = "11px Consolas, monospace"; g.textAlign = "left"; g.textBaseline = "bottom";
    for (const [l, p] of G.levels) { const x = G.segs[0][0]; g.fillText(`${(l * 100).toFixed(1)}  ${p.toFixed(dg)}`, x + 2, this.y(p) - 1); }
    if (o.type === "hline") g.fillText(o.pts[0].p.toFixed(dg), 4, G.P[0].y - 1);
    if (G.text) { g.font = "12px Segoe UI, sans-serif"; g.fillText(o.text, G.text[0], G.text[1]); }
    g.textBaseline = "middle"; g.lineWidth = 1;
    if (sel) for (const q of G.P) { g.fillStyle = T.bg; g.fillRect(q.x - 3.5, q.y - 3.5, 7, 7); g.strokeStyle = col; g.strokeRect(q.x - 3.5, q.y - 3.5, 7, 7); }
  }

  draw() {
    const g = this.ctx, W = this.w, H = this.h, T = TH(); if (!W) return;
    g.font = "11px Consolas, monospace"; g.textBaseline = "middle";
    const axW = Math.max(58, Math.ceil(g.measureText((this.yMax || 0).toFixed(this.digits) + "00").width) + 12), axH = 20;
    const ocH = (this.oc.offsetHeight || 46) + 10;                    // the one-click panel sits above the candles
    const inds = indOf(this.sym), subs = inds.filter((i) => IND_DEFS[i.type] && IND_DEFS[i.type].win === "sub");
    const room = H - ocH - axH - 8;                                       // sub windows take at most 45 % of the height
    const subH = subs.length ? Math.max(34, Math.min(110, Math.floor(room * Math.min(0.22, 0.45 / subs.length)))) : 0;
    const a = this.plot = { l: 0, t: ocH, w: W - axW, h: Math.max(40, H - axH - 8 - ocH - subH * subs.length) };
    g.fillStyle = T.bg; g.fillRect(0, 0, W, H);
    const padR = this.padR = Math.round(a.w * SHIFT);                  // chart shift: free room right of the last candle
    const nVis = Math.max(5, Math.floor((a.w - padR) / this.barW));
    const end = Math.max(1, this.bars.length - Math.round(this.offset)), start = Math.max(0, end - nVis);
    const vis = this.bars.slice(start, end);
    if (!vis.length) { this.geo = null; g.fillStyle = T.dim; g.fillText("waiting for ticks", 20, a.t + 20); return; }
    let lo = Infinity, hi = -Infinity;
    for (const b of vis) { if (b[3] < lo) lo = b[3]; if (b[2] > hi) hi = b[2]; }
    for (const ln of this.lines) if (ln.fit) { lo = Math.min(lo, ln.price); hi = Math.max(hi, ln.price); }
    const pad = (hi - lo || 1) * 0.07; this.yMin = lo - pad; this.yMax = hi + pad;
    if (this.manual) { this.yMin = this.manual.mid - this.manual.span / 2; this.yMax = this.manual.mid + this.manual.span / 2; }
    const x0 = a.w - padR - (vis.length - 0.5) * this.barW;
    this.geo = { x0, start, end };
    g.lineWidth = 1;
    const span = this.yMax - this.yMin, raw = span / Math.max(3, Math.floor(a.h / 55));
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw);
    g.strokeStyle = T.grid; g.fillStyle = T.axis; g.textAlign = "left"; g.setLineDash([1, 3]);
    for (let p = Math.ceil(this.yMin / step) * step; p < this.yMax; p += step) {
      const y = Math.round(this.y(p)) + 0.5;
      g.beginPath(); g.moveTo(0, y); g.lineTo(a.w, y); g.stroke();
      g.fillText(p.toFixed(this.digits), a.w + 6, y);
    }
    g.setLineDash([]);
    const every = Math.max(1, Math.round(95 / this.barW)); g.textAlign = "center";
    let prevDay = null; const yAx = H - axH / 2 - 2;
    vis.forEach((b, i) => {
      const x = x0 + i * this.barW, day = fmtDay.format(b[0]);
      if (prevDay && day !== prevDay) { g.strokeStyle = T.day; g.setLineDash([4, 3]); g.beginPath(); g.moveTo(x + 0.5, a.t);
        g.lineTo(x + 0.5, a.t + a.h); g.stroke(); g.setLineDash([]); }
      prevDay = day;
      if ((start + i) % every === 0) { g.fillStyle = T.axis; g.fillText((this.tf < 60 ? fmtTS : fmtT).format(b[0]), x, yAx); }
    });
    g.strokeStyle = T.sep; g.beginPath(); g.moveTo(a.w + 0.5, 0); g.lineTo(a.w + 0.5, H - axH); g.moveTo(0, H - axH + 0.5); g.lineTo(W, H - axH + 0.5); g.stroke();
    // economic calendar: a mark in the time axis, for high impact also a dotted line behind the candles
    this.newsHit = [];
    if (typeof NEWS !== "undefined" && NEWS.shown.length) {
      const t0 = vis[0][0], at = new Map();
      for (const ev of NEWS.shown) {
        if (ev.imp < 2 || ev.ms < t0) continue;
        if (ev.ms > vis[vis.length - 1][0] + this.tf * 1000 && this.offset >= 1) continue;
        const x = Math.round(this.tx(ev.ms)); if (x > a.w - 3 || x < 0) continue;
        const hit = at.get(x) || { x, imp: 0, evs: [] }; hit.imp = Math.max(hit.imp, ev.imp); hit.evs.push(ev); at.set(x, hit);
      }
      for (const hit of at.values()) {
        const col = hit.imp >= 3 ? T.news : T.newsLo, yb = a.t + a.h;
        if (hit.imp >= 3) { g.strokeStyle = col; g.globalAlpha = 0.55; g.setLineDash([1, 4]); g.beginPath(); g.moveTo(hit.x + 0.5, a.t);
          g.lineTo(hit.x + 0.5, yb); g.stroke(); g.setLineDash([]); g.globalAlpha = 1; }
        g.fillStyle = col; g.beginPath(); g.moveTo(hit.x + 0.5, H - axH + 1); g.lineTo(hit.x + 4.5, H - axH + 7); g.lineTo(hit.x - 3.5, H - axH + 7); g.fill();
        this.newsHit.push(hit);
      }
    }
    // candles, MT5 colors: white body up, black body down
    const bw = Math.max(1, Math.floor(this.barW * 0.7));
    g.save(); g.beginPath(); g.rect(0, a.t, a.w, a.h); g.clip();
    vis.forEach((b, i) => {
      const x = Math.round(x0 + i * this.barW), up = b[4] >= b[1];
      g.strokeStyle = up ? T.upLine : T.dnLine;
      g.beginPath(); g.moveTo(x + 0.5, this.y(b[2])); g.lineTo(x + 0.5, this.y(b[3])); g.stroke();
      const yo = this.y(b[1]), yc = this.y(b[4]), top = Math.round(Math.min(yo, yc)), h = Math.max(1, Math.round(Math.abs(yc - yo)));
      g.fillStyle = up ? T.upBody : T.dnBody; g.fillRect(x - Math.floor(bw / 2), top, bw, h);
      if (bw > 2) g.strokeRect(x - Math.floor(bw / 2) + 0.5, top + 0.5, bw - 1, Math.max(0, h - 1));
    });
    // indicators of the main window
    const vals = (arr) => arr.slice(start, end);
    inds.forEach((ind, k) => {
      const d = IND_DEFS[ind.type]; if (!d || d.win !== "main") return;
      const r = computeInd(ind, this.bars), col = ind.color || T.ind[k % T.ind.length];
      g.strokeStyle = g.fillStyle = col;
      for (const L of r.lines || []) { const v = vals(L); g.beginPath(); let on = false;
        v.forEach((y, i) => { if (y == null) { on = false; return; } const X = x0 + i * this.barW, Y = this.y(y); if (on) g.lineTo(X, Y); else { g.moveTo(X, Y); on = true; } }); g.stroke(); }
      if (r.dots) vals(r.dots).forEach((y, i) => { if (y != null) g.fillRect(x0 + i * this.barW - 1.5, this.y(y) - 1.5, 3, 3); });
    });
    // trade arrows like MT5: entry and exit deal, dotted line between them
    const arrow = (x, y, up, col) => { g.fillStyle = col; g.beginPath();
      if (up) { g.moveTo(x, y); g.lineTo(x - 4.5, y + 7); g.lineTo(x + 4.5, y + 7); } else { g.moveTo(x, y); g.lineTo(x - 4.5, y - 7); g.lineTo(x + 4.5, y - 7); } g.fill(); };
    const sideCol = (s) => s > 0 ? T.buy : T.sell;
    for (const t of TRADES) {
      if (t.symbol !== this.sym) continue;
      const x1 = this.tx(t.open_ms) - 5, x2 = this.tx(t.close_ms) - 5, y1 = this.y(t.entry), y2 = this.y(t.exit);
      if (x2 < 0 || x1 > a.w) continue;
      g.strokeStyle = sideCol(t.side); g.setLineDash([2, 3]); g.beginPath(); g.moveTo(x1, y1); g.lineTo(x2, y2); g.stroke(); g.setLineDash([]);
      arrow(x1, y1, t.side > 0, sideCol(t.side)); arrow(x2, y2, t.side < 0, sideCol(-t.side));
    }
    if (ST) for (const ac of ST.accounts) for (const p of ac.positions) if (p.symbol === this.sym && p.source !== "copy") {
      const x = this.tx(p.open_ms) - 5; if (x >= 0 && x <= a.w) arrow(x, this.y(p.entry), p.side > 0, sideCol(p.side)); }
    // objects
    for (const o of objsOf(this.sym)) this.drawObj(g, o, o.id === this.selObj);
    if (this.mk) this.drawObj(g, this.mk, true);
    g.restore();
    // price lines: thin line across, label as text at the left, price in the axis, delete box at the right
    const tag = (price, color, label, dash, kill) => {
      const y = Math.round(this.y(price)) + 0.5; if (y < a.t - 2 || y > a.t + a.h + 2) return;
      g.strokeStyle = color; g.setLineDash(dash || []); g.beginPath(); g.moveTo(0, y); g.lineTo(a.w, y); g.stroke();
      g.setLineDash([]); g.fillStyle = color; g.fillRect(a.w + 1, y - 8, axW - 1, 16);
      g.fillStyle = T.label; g.textAlign = "left"; g.fillText(price.toFixed(this.digits), a.w + 5, y);
      if (label) { g.fillStyle = color; g.textBaseline = "bottom"; g.fillText(label, 6, y - 1); g.textBaseline = "middle"; }
      if (kill) {
        const bx = a.w - 15; g.fillStyle = T.bg; g.fillRect(bx, y - 7.5, 14, 15);
        g.strokeStyle = color; g.strokeRect(bx + 0.5, y - 6, 12, 12);
        g.beginPath(); g.moveTo(bx + 3.5, y - 3); g.lineTo(bx + 9.5, y + 3); g.moveTo(bx + 9.5, y - 3); g.lineTo(bx + 3.5, y + 3); g.stroke();
      }
    };
    if (this.offset < 1 && this.bid != null) {
      tag(this.ask, T.ask, "", [2, 3]);
      tag(this.bid, T.bid, "");
    }
    for (const ln of this.lines) tag(ln.price, lineColor(ln.color), ln.label, ln.dash, ln.kill);
    // chart shift marker (grey triangle at the top, as in MT5): drag it to change the room right of the candles
    { const sx = Math.round(a.w - padR) + 0.5; g.fillStyle = T.dim; g.beginPath(); g.moveTo(sx - 5, a.t); g.lineTo(sx + 5, a.t); g.lineTo(sx, a.t + 8); g.fill(); }
    // lot size ruler: thin line from entry to stop, the result as plain text beside it
    if (this.ruler) {
      const r = this.ruler, ya = this.y(r.a), yb = this.y(r.b), x = Math.round(r.x) + 0.5, dist = Math.abs(r.a - r.b);
      g.strokeStyle = T.pos; g.lineWidth = 1; g.beginPath(); g.moveTo(x - 6, ya); g.lineTo(x + 6, ya); g.moveTo(x, ya); g.lineTo(x, yb);
      g.moveTo(x - 6, yb); g.lineTo(x + 6, yb); g.stroke();
      if (dist > 0) { const L = rulerLots(this.sym, dist), tx = x + 10 + 260 > a.w ? x - 270 : x + 10;
        g.fillStyle = T.pos; g.textAlign = "left"; g.textBaseline = "middle";
        g.fillText(`stop ${dist.toFixed(this.digits)}`, tx, yb - 8);
        L.forEach((v, i) => g.fillText(`${v.name} ${v.lots.toFixed(2)} lots  (${v.risk} %, ${money(v.money, 0)} ${v.ccy})`, tx, yb + 6 + i * 13)); }
    }
    // info text right of the one-click panel (spread, risk), as in the LotSizeCalculator
    g.textAlign = "left"; g.fillStyle = T.dim;
    const ocW = this.oc.offsetWidth || 260;
    if (this === ACTIVE && OCTEXT) g.fillText(OCTEXT, ocW + 18, 16);
    const il = inds.filter((i) => IND_DEFS[i.type] && IND_DEFS[i.type].win === "main").map(indLabel).join("   ");
    if (il) g.fillText(il, ocW + 18, 32);
    // sub windows
    let yTop = a.t + a.h;
    subs.forEach((ind) => {
      const d = IND_DEFS[ind.type], r = computeInd(ind, this.bars), t0 = yTop + 4, h = subH - 8;
      g.strokeStyle = T.sep; g.beginPath(); g.moveTo(0, yTop + 0.5); g.lineTo(W, yTop + 0.5); g.stroke();
      const all = [...(r.lines || []).flatMap(vals), ...(r.hist ? vals(r.hist) : [])].filter((v) => v != null);
      let mn = d.range ? d.range[0] : Math.min(...all), mx = d.range ? d.range[1] : Math.max(...all);
      if (!all.length) { mn = 0; mx = 1; } if (d.zero) { mn = Math.min(mn, 0); mx = Math.max(mx, 0); } if (mx === mn) mx = mn + 1;
      const Y = (v) => t0 + (mx - v) / (mx - mn) * h, col = ind.color || T.ind[0];
      g.fillStyle = T.axis; g.textAlign = "left";
      const fmt = (v) => Math.abs(mx - mn) >= 20 ? v.toFixed(0) : Math.abs(mx - mn) >= 1 ? v.toFixed(2) : v.toFixed(Math.max(2, this.digits + 1));
      g.fillText(fmt(mx), a.w + 5, t0 + 5); g.fillText(fmt(mn), a.w + 5, t0 + h - 5);
      for (const lv of d.levels || []) { const y = Math.round(Y(lv)) + 0.5; g.strokeStyle = T.grid; g.setLineDash([3, 3]); g.beginPath(); g.moveTo(0, y); g.lineTo(a.w, y); g.stroke(); g.setLineDash([]);
        g.fillText(String(lv), a.w + 5, y); }
      if (r.hist) { const v = vals(r.hist), z = Y(0); g.fillStyle = T.dim; v.forEach((x, i) => { if (x == null) return; const yy = Y(x);
        g.fillRect(x0 + i * this.barW - Math.max(1, bw / 2), Math.min(yy, z), Math.max(1, bw), Math.max(1, Math.abs(z - yy))); }); }
      (r.lines || []).forEach((L, li) => { const v = vals(L); g.strokeStyle = li ? T.sell : col; g.setLineDash(li && ind.type !== "macd" ? [3, 2] : []); g.beginPath(); let on = false;
        v.forEach((y, i) => { if (y == null) { on = false; return; } const X = x0 + i * this.barW; if (on) g.lineTo(X, Y(y)); else { g.moveTo(X, Y(y)); on = true; } }); g.stroke(); g.setLineDash([]); });
      const last = (r.lines && r.lines[0]) ? vals(r.lines[0]).filter((v) => v != null).pop() : null;
      g.fillStyle = T.dim; g.fillText(`${indLabel(ind)}${last != null ? "  " + fmt(last) : ""}`, 6, t0 + 6);
      yTop += subH;
    });
    // crosshair, OHLC or news of the bar under the cursor
    const m = this.mouse;
    if (m && m.x < a.w && m.y > 0 && m.y < H - axH) {
      g.strokeStyle = T.cross; g.setLineDash([3, 3]); g.beginPath(); g.moveTo(0, m.y + 0.5); g.lineTo(a.w, m.y + 0.5);
      g.moveTo(m.x + 0.5, a.t); g.lineTo(m.x + 0.5, H - axH); g.stroke(); g.setLineDash([]);
      if (m.y >= a.t && m.y <= a.t + a.h) { g.fillStyle = T.crossBox; g.fillRect(a.w + 1, m.y - 8, axW - 1, 16); g.fillStyle = T.crossText; g.textAlign = "left";
        g.fillText(this.price(m.y).toFixed(this.digits), a.w + 5, m.y); }
      const i = Math.round((m.x - x0) / this.barW), nh = this.newsHit.find((h) => Math.abs(h.x - m.x) <= 4);
      g.textAlign = "left";
      if (nh) { g.fillStyle = nh.imp >= 3 ? T.news : T.axis;
        g.fillText(nh.evs.slice(0, 3).map(newsLine).join("   |   ") + (nh.evs.length > 3 ? `   +${nh.evs.length - 3}` : ""), 8, a.t + a.h - 8); }
      else if (vis[i]) { const b = vis[i]; g.fillStyle = T.dim;
        g.fillText(`${fmtD.format(b[0])} ${fmtTS.format(b[0])}   O ${b[1].toFixed(this.digits)}  H ${b[2].toFixed(this.digits)}  L ${
          b[3].toFixed(this.digits)}  C ${b[4].toFixed(this.digits)}`, 8, a.t + a.h - 8); }
    }
  }
  ghostField(s, v) {                 // below a long or above a short = stop, the other side = target
    const dg = digits(this.sym), min = 10 ** -dg;
    if (Math.abs(v - s.entry) < min) return null;
    return (v - s.entry) * s.side < 0 ? "sl" : "tp";
  }
  ghostLook(ln) {
    const f = this.ghostField(ln.ghost, ln.price), dist = Math.abs(ln.price - ln.ghost.entry).toFixed(digits(this.sym));
    ln.color = f === "sl" ? C.dn : f === "tp" ? C.up : C.dim; ln.label = f ? `${f.toUpperCase()} ${dist}` : "SL / TP";
  }
  lineAt(y, tol) {                   // any line that belongs to an order, a position or a planned level
    let best = null, d = tol;
    for (const ln of this.lines) if (ln.kill) { const dy = Math.abs(this.y(ln.price) - y) + (ln.copy ? 3 : 0); if (dy < d) { d = dy; best = ln; } }
    return best;
  }
  killAt(x, y) { const a = this.plot; return a && x >= a.w - 17 && x <= a.w ? this.lineAt(y, 8) : null; }
  snap(y) {                          // price under the cursor, rounded to a step of about one pixel
    const a = this.plot, pp = (this.yMax - this.yMin) / a.h, min = 10 ** -this.digits;
    const mag = Math.pow(10, Math.floor(Math.log10(pp)));
    const step = Math.max(min, [5, 2, 1].map((m) => m * mag).find((v) => v <= pp) || min);
    return roundTo(Math.round(this.price(y) / step) * step, this.sym);
  }
  near(y, withPositions) {
    let best = null, d = 6;
    for (const ln of this.lines) if (ln.set || (withPositions && ln.spawn)) { const dy = Math.abs(this.y(ln.price) - y) + (ln.set ? 0 : 0.5) + (ln.copy ? 3 : 0); if (dy < d) { d = dy; best = ln; } }
    return best;
  }
}
window.addEventListener("mouseup", () => {
  for (const c of charts) {
    if (c.drag) { const ln = c.drag; c.drag = null; ln.set(roundTo(ln.price, c.sym)); }
    if (c.odrag) { c.odrag = null; saveObjs(); for (const x of charts) if (x !== c) x.draw(); }
    if (c.mk) c.objUp();
    if (c.axDrag) c.axDrag = null;
    if (c.shiftDrag) { c.shiftDrag = false; localStorage.setItem("tr_shift", SHIFT.toFixed(3)); }
    if (c.ruler && c.ruler.live) c.rulerUp();
    c.pan = null;
  }
});

// right-click menu entries of the chart (objects, indicators, colors)
function chartCtxItems(chart, y, x, item, hd, box) {
  const ho = chart.hitObj(x, y);
  if (ho) { hd(OBJ_DEFS[ho.obj.type].name); item("Delete object", () => chart.deleteObj(ho.obj.id)); box.append(el("hr")); }
  const n = objsOf(chart.sym).length;
  if (n) item(`Delete all objects on ${chart.sym} (${n})`, () => { OBJS[chart.sym] = []; saveObjs(); for (const c of charts) c.draw(); });
  if (chart.manual) item("Automatic price scale", () => { chart.manual = null; chart.draw(); });
  item("Indicators…", () => openIndicators());
  item(THEME === "light" ? "Chart colors: dark" : "Chart colors: light (MT5)", () => setTheme(THEME === "light" ? "dark" : "light"));
}

// lots per selected account for a stop distance, the same rule as the one-click panel and the engine
function rulerLots(sym, dist) {
  if (!ST || !META) return [];
  const spec = META.symbols[sym];
  return ST.accounts.filter((a) => sel.has(a.id)).map((a) => {
    const risk = +$("riskpct").value > 0 ? +$("riskpct").value : a.risk_pct;
    const val = spec.contract * META.usd_per[spec.quote] / META.usd_per[a.currency];
    const money_ = a.balance * risk / 100 * a.multiplier;
    return { name: a.name.split(" ")[0], risk: +risk.toFixed(2), money: money_, ccy: a.currency,
      lots: Math.floor(money_ / (dist * val) / 0.01 + 1e-9) * 0.01 };
  });
}

// the risk field of the ruler: remembered, and a stop distance already set gets new lots at once
$("riskpct").value = localStorage.getItem("tr_risk") || "0.25";
$("riskpct").addEventListener("change", () => {
  const v = +$("riskpct").value; if (!(v > 0)) { $("riskpct").value = localStorage.getItem("tr_risk") || "0.25"; return; }
  localStorage.setItem("tr_risk", String(v));
  const d = +$("sldist").value;
  if (ACTIVE && d > 0) { const L = rulerLots(ACTIVE.sym, d); if (L.length && L[0].lots > 0) { $("ocsize").value = L[0].lots.toFixed(2); syncSizes(); } }
  levelsChanged();
});

// ------------------------------------------------------------------ indicators dialog
function openIndicators() {
  if (!ACTIVE) return;
  const sym = ACTIVE.sym, box = $("indbody"); box.innerHTML = "";
  box.append(el("div", { className: "note", text: `Indicators on ${sym} (all charts of this market). Changes apply at once.` }));
  const add = el("div", { className: "adders" }, Object.entries(IND_DEFS).map(([k, d]) => el("button", { text: "+ " + d.name, onclick: () => {
    indOf(sym).push({ type: k, params: { ...d.params } }); saveInd(); openIndicators(); for (const c of charts) c.draw(); } })));
  box.append(el("h4", { text: "Add" }), add, el("h4", { text: "On the chart" }));
  const list = indOf(sym);
  if (!list.length) box.append(el("div", { className: "note", text: "None yet." }));
  list.forEach((ind, i) => {
    const d = IND_DEFS[ind.type]; if (!d) return;
    const row = el("div", { className: "rowline" }, [el("b", { text: d.name, style: "min-width:150px" })]);
    for (const [k, v] of Object.entries(ind.params)) {
      const inp = k === "method" ? el("select", {}, MA_METHODS.map((m) => el("option", { value: m, text: m, selected: m === v })))
        : el("input", { type: "number", step: k === "step" || k === "maximum" ? "0.01" : k === "deviation" ? "0.1" : "1", value: v, style: "width:80px" });
      inp.onchange = () => { ind.params[k] = k === "method" ? inp.value : +inp.value; saveInd(); for (const c of charts) c.draw(); };
      row.append(el("label", {}, [k, inp]));
    }
    const colIn = el("input", { type: "color", value: ind.color || TH().ind[i % TH().ind.length], style: "width:34px; padding:0" });
    colIn.onchange = () => { ind.color = colIn.value; saveInd(); for (const c of charts) c.draw(); };
    row.append(el("label", {}, ["color", colIn]), el("button", { className: "x", text: "✕", title: "remove", onclick: () => {
      list.splice(i, 1); saveInd(); openIndicators(); for (const c of charts) c.draw(); } }));
    box.append(row);
  });
  $("inddlg").classList.add("show");
}
$("indclose").onclick = () => $("inddlg").classList.remove("show");
$("indbtn").onclick = openIndicators;
for (const b of document.querySelectorAll("[data-tool]")) b.onclick = () => setTool(TOOL === b.dataset.tool && b.dataset.tool !== "cursor" ? "cursor" : b.dataset.tool);
setTool("cursor");
