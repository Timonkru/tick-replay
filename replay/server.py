"""
Local web server for the tick replay: REST for setup, bars and reports, one WebSocket per
session for the clock, orders and live frames. Bars and frames never contain data after the
session clock, so the chart cannot leak the future.
"""
from __future__ import annotations

import asyncio
import glob
import json
import os
import random
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from . import data, profiles, stats
from . import algo, dom, journal, news
from .profiles import SYMBOLS
from .session import Session, list_saved

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.abspath(os.path.join(HERE, "..", "static"))
STATE = os.path.abspath(os.path.join(HERE, "..", "state"))
PROFILE_PATH = os.path.join(STATE, "profile.json")
from .paths import TESTER_REPORTS              # noqa: E402
DEFAULT_PROFILE = {
    "name": "", "tz": "Europe/Berlin", "symbols": ["DAX"], "time": "08:55", "blind": False, "event": "", "lead": 30,
    "accounts": [
        {"name": "Hand (Pepperstone)", "kind": "hand", "broker": "pepperstone", "balance": 20000.0, "risk_pct": 0.25,
         "guardian": False, "prop_rules": False, "copy_to": [1]},
        {"name": "Prop (FTMO)", "kind": "prop", "broker": "ftmo", "balance": 100000.0, "risk_pct": 0.25,
         "guardian": False, "prop_rules": True, "copy_to": []},
    ],
    "start_experts": [{"type": "Guardian", "account": 1}],
}
PROFILES = profiles.load()
SESSIONS: dict[str, Session] = {}

app = FastAPI(title="Tick Replay")


@app.middleware("http")
async def no_store(request, call_next):
    resp = await call_next(request)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))


@app.get("/api/meta")
def meta():
    syms = {}
    for k, spec in SYMBOLS.items():
        days = data.available_days(k)
        syms[k] = {"digits": spec.digits, "quote": spec.quote, "contract": spec.contract, "days": len(days),
                   "first": days[0].isoformat() if days else None,
                   "last": days[-1].isoformat() if days else None, "dom_days": dom.days(k)}
    return {"symbols": syms, "templates": PROFILES["templates"], "usd_per": PROFILES["usd_per"],
            "brokers": {k: {f: v[f] for f in ("label", "currency", "spread_mode", "min_spread", "slip_stop",
                                              "latency_ms")} for k, v in PROFILES["brokers"].items()},
            "guardian": PROFILES["guardian"], "prop_rules": PROFILES["prop_rules"],
            "strategies": algo.describe(), "plugin_errors": algo.PLUGIN_ERRORS, "plugin_dir": algo.PLUGIN_DIR,
            "tester_trades": sorted(glob.glob(os.path.join(TESTER_REPORTS, "*.trades.csv"))),
            "saved": list_saved(), "profile": load_profile()}


def load_profile() -> dict:
    prof = json.loads(json.dumps(DEFAULT_PROFILE))
    if os.path.exists(PROFILE_PATH):
        try:
            with open(PROFILE_PATH, encoding="utf-8") as f:
                saved = json.load(f)
            if "start_experts" not in saved and "accounts" in saved:   # older profile: Guardian was a tick box per account
                saved["start_experts"] = [{"type": "Guardian", "account": i}
                                          for i, a in enumerate(saved["accounts"]) if a.get("guardian")]
            prof.update(saved)
        except (OSError, ValueError):
            pass
    return prof


@app.post("/api/profile")
def save_profile(body: dict):
    prof = {k: body[k] for k in DEFAULT_PROFILE if k in body}
    os.makedirs(STATE, exist_ok=True)
    with open(PROFILE_PATH, "w", encoding="utf-8") as f:
        json.dump(prof, f, indent=1)
    return {"ok": True}


@app.get("/api/overview")
def overview():
    return stats.overview()


@app.get("/api/journal/sources")
def journal_sources(sid: str = ""):
    """What the journal analyzer can read: imported CSV files, replay accounts, accounts of the open session."""
    for s in list(SESSIONS.values()):
        s.save()
    live = SESSIONS.get(sid)
    return {"files": journal.list_files(), "replay": journal.replay_accounts(),
            "session": [{"id": a.id, "name": a.name, "trades": len(stats.merge_partials(a.closed))}
                        for a in live.engine.accounts.values()] if live else []}


@app.get("/api/journal/analyze")
def journal_analyze(source: str, balance: float = 0.0, sid: str = ""):
    """source = file:<name> | replay:<account name> | session:<account id> (needs sid)."""
    kind, _, key = source.partition(":")
    info = {}
    try:
        if kind == "file":
            trades, info = journal.read_file(key)
            initial = balance or 10000.0
        elif kind == "replay":
            for s in list(SESSIONS.values()):
                s.save()
            trades, initial = journal.replay_trades(key)
        elif kind == "session":
            trades, initial = journal.session_trades(_get(sid), key)
        else:
            raise ValueError("unknown journal source")
    except (ValueError, KeyError, OSError) as e:
        raise HTTPException(400, str(e))
    out = journal.analyze(trades, balance or initial)
    out.update(source=source, info=info, min_n=stats.MIN_N)
    return out


@app.post("/api/journal/import")
def journal_import(body: dict):
    try:
        return {"name": journal.save_file(body.get("name", ""), str(body.get("text", "")))}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/journal/file/{name}")
def journal_remove(name: str):
    try:
        journal.remove_file(name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"name": name}


def _preset_dir(expert: str) -> str:
    return os.path.join(algo.PRESET_DIR, "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in expert))


@app.get("/api/presets")
def presets(expert: str):
    """Saved input sets of one expert (like .set files in MT5)."""
    folder, out = _preset_dir(expert), {}
    if os.path.isdir(folder):
        for fn in sorted(os.listdir(folder)):
            if fn.endswith(".json"):
                try:
                    with open(os.path.join(folder, fn), encoding="utf-8") as f:
                        out[fn[:-5]] = json.load(f)
                except Exception:
                    continue
    return out


@app.post("/api/presets")
def save_preset(body: dict):
    name = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in str(body.get("name", "")).strip())
    if not name or body.get("expert") not in algo.REGISTRY:
        raise HTTPException(400, "preset needs a name and a known expert")
    folder = _preset_dir(body["expert"])
    os.makedirs(folder, exist_ok=True)
    params = dict(body.get("params", {}))
    defaults = getattr(algo.REGISTRY[body["expert"]], "PARAMS", {})
    for k, v in params.items():                      # the form sends text; store numbers as numbers
        dv = defaults.get(k)
        if isinstance(v, str) and isinstance(dv, (int, float)) and not isinstance(dv, bool):
            try:
                params[k] = int(float(v)) if isinstance(dv, int) else float(v)
            except ValueError:
                pass
    with open(os.path.join(folder, name + ".json"), "w", encoding="utf-8") as f:
        json.dump(params, f, indent=1)
    return {"name": name}


@app.post("/api/open_folder")
def open_folder():
    """Open the Experts folder in the file manager (like File > Open Data Folder in MT5). Windows only."""
    os.makedirs(algo.EXPERT_DIR, exist_ok=True)
    os.startfile(algo.EXPERT_DIR)                # noqa: S606  local desktop tool
    return {"path": algo.EXPERT_DIR}


@app.post("/api/experts/install")
def install_expert(body: dict):
    """Save a dropped Python expert into the Experts folder and read the folder again."""
    raw = os.path.basename(str(body.get("name", "")).replace("\\", "/"))
    if not raw.lower().endswith(".py"):
        raise HTTPException(400, "An expert is a Python file (.py). MT5 files (.ex5, .mq5) cannot run here.")
    name = "".join(ch if ch.isalnum() or ch in " -_." else "_" for ch in raw).lstrip("._")
    text = str(body.get("text", ""))
    if not name or len(text) > 2_000_000:
        raise HTTPException(400, "file name missing or file too large")
    try:
        compile(text, name, "exec")
    except SyntaxError as e:
        raise HTTPException(400, f"{name} is not valid Python: {e.msg} (line {e.lineno})")
    os.makedirs(algo.EXPERT_DIR, exist_ok=True)
    path = os.path.join(algo.EXPERT_DIR, name)
    if os.path.exists(path) and not body.get("overwrite"):
        raise HTTPException(409, f"{name} already exists in the Experts folder")
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    algo.load_plugins()
    desc = algo.describe()
    return {"file": name, "strategies": desc, "plugin_errors": algo.PLUGIN_ERRORS,
            "installed": [d["name"] for d in desc if d["file"].replace("\\", "/") == name]}


@app.post("/api/plugins/reload")
def reload_plugins():
    algo.load_plugins()
    return {"strategies": algo.describe(), "plugin_errors": algo.PLUGIN_ERRORS}


def _pick_day(symbols: list[str], wanted: str | None) -> date:
    sets = [set(data.available_days(s)) for s in symbols]
    common = sorted(d for d in set.intersection(*sets) if d.weekday() < 5) if sets else []
    if not common:
        raise HTTPException(400, "no tick data for this symbol selection yet")
    if wanted:
        d = date.fromisoformat(wanted)
        if d not in common:
            raise HTTPException(400, f"no tick data for all selected symbols on {wanted}")
        return d
    return random.choice(common)


@app.get("/api/event_days")
def event_days(kind: str, symbols: str = "", tz: str = "", lead: int = 30):
    """Days with a given release (FOMC, NFP, ...) on which all chosen markets have ticks, newest first, with the
    start time `lead` minutes before the release in the session time zone."""
    z = _tz(tz)
    syms = [x for x in symbols.split(",") if x in SYMBOLS]
    have = set.intersection(*[set(data.available_days(x)) for x in syms]) if syms else set()
    out = []
    for e in news.event_days(kind):
        utc_day = datetime.fromtimestamp(e["ms"] / 1000, ZoneInfo("UTC")).date()
        if utc_day not in have:
            continue
        ev = datetime.fromtimestamp(e["ms"] / 1000, z)
        st = ev - timedelta(minutes=max(0, int(lead)))
        out.append({"date": st.date().isoformat(), "start": st.strftime("%H:%M"), "event": ev.strftime("%H:%M"),
                    "name": e["name"]})
    return {"kinds": list(news.EVENT_TYPES), "days": out[::-1]}


def _tz(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "Europe/Berlin")
    except Exception:
        raise HTTPException(400, f"unknown time zone {name}")


@app.post("/api/session")
def create(body: dict):
    symbols = [s for s in body.get("symbols", []) if s in SYMBOLS]
    if not symbols:
        raise HTTPException(400, "select at least one market")
    rows = body.get("accounts") or []
    if not rows:
        raise HTTPException(400, "add at least one account")
    tz = _tz(body.get("tz"))
    d = _pick_day(symbols, body.get("date") or None)
    hh, mm = map(int, (body.get("time") or "08:55").split(":"))
    start = datetime(d.year, d.month, d.day, hh, mm, tzinfo=tz)
    accounts = []
    for i, r in enumerate(rows):
        if r.get("broker") not in PROFILES["brokers"]:
            raise HTTPException(400, f"unknown broker for account {i + 1}")
        accounts.append({
            "id": f"a{i + 1}", "name": (r.get("name") or f"Account {i + 1}").strip(),
            "kind": r.get("kind") if r.get("kind") in ("hand", "prop", "algo") else "hand", "broker": r["broker"],
            "balance": float(r.get("balance") or 0) or 10000.0, "risk_pct": float(r.get("risk_pct") or 0.25),
            "guardian": bool(r.get("guardian")), "prop_rules": bool(r.get("prop_rules")),
            "copy_to": [f"a{int(j) + 1}" for j in r.get("copy_to", []) if int(j) != i and 0 <= int(j) < len(rows)],
        })
    strategies = []
    for sc in body.get("experts") or []:
        if sc.get("type") not in algo.REGISTRY:
            raise HTTPException(400, f"unknown expert {sc.get('type')}")
        targets = [f"a{int(j) + 1}" for j in sc.get("accounts", []) if 0 <= int(j) < len(rows)]
        if not targets:
            raise HTTPException(400, "an expert needs at least one account")
        strategies.append({"type": sc["type"], "accounts": targets, "params": sc.get("params", {})})
    sid = time.strftime("%Y%m%d_%H%M%S")
    cfg = {"id": sid, "symbols": symbols, "start_ms": int(start.timestamp() * 1000), "blind": bool(body.get("blind")),
           "tz": str(tz), "accounts": accounts, "strategies": strategies}
    try:
        SESSIONS[sid] = Session(cfg, PROFILES)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(400, f"could not start session: {e}")
    return {"id": sid}


@app.post("/api/resume/{sid}")
def resume(sid: str):
    if sid not in SESSIONS:
        try:
            SESSIONS[sid] = Session.resume(sid, PROFILES)
        except FileNotFoundError:
            raise HTTPException(404, "unknown session")
        except Exception as e:
            raise HTTPException(400, f"could not resume: {e}")
    s = SESSIONS[sid]
    return {"id": sid, "symbols": s.symbols}


@app.delete("/api/session/{sid}")
def delete_session(sid: str):
    """Move a saved session to state/trash (nothing is erased)."""
    live = SESSIONS.pop(sid, None)
    if live is not None:
        live.save = lambda: None          # an open connection must not write the removed session back
    src = os.path.join(STATE, "sessions", sid + ".json")
    if os.path.exists(src):
        os.makedirs(os.path.join(STATE, "trash"), exist_ok=True)
        os.replace(src, os.path.join(STATE, "trash", sid + ".json"))
    return {"id": sid}


def _get(sid: str) -> Session:
    if sid not in SESSIONS:
        raise HTTPException(404, "unknown session")
    return SESSIONS[sid]


@app.get("/api/bars")
def bars(sid: str, symbol: str, tf: int = 60, n: int = 700):
    s = _get(sid)
    if symbol not in s.symbols:
        raise HTTPException(400, "symbol not in session")
    b = data.bars_until(symbol, s.now, max(5, tf), min(n, 3000))
    return {"symbol": symbol, "tf": tf, "now": s.now, "bars": [[int(r[0])] + [round(x, 3) for x in r[1:]] for r in b]}


@app.get("/api/news")
def news_window(sid: str):
    """Calendar around the session clock (one day back, two ahead). Unreleased values are withheld."""
    s = _get(sid)
    day = 86_400_000
    return {"now": s.now, "events": news.window(s.now, s.now - day, s.now + 2 * day), "coverage": news.coverage()}


@app.get("/api/barstats")
def barstats(sid: str, symbol: str, tf: int = 60):
    """Volume and delta per bar from the futures trades (days with order book data only)."""
    s = _get(sid)
    q = s.engine.q.get(symbol)
    if q is None:
        return {"bars": None}
    return dom.bar_stats(symbol, s.now, (q[0] + q[1]) / 2.0, tf) or {"bars": None}


@app.get("/api/report/{sid}")
def report(sid: str):
    return stats.report(_get(sid))


@app.get("/api/export/{sid}.csv")
def export(sid: str):
    return PlainTextResponse(stats.trades_csv(_get(sid)), media_type="text/csv", headers={
        "Content-Disposition": f'attachment; filename="trades_{sid}.csv"'})


def _num(v):
    return None if v in (None, "") else float(v)


def _handle(s: Session, m: dict, ctl: dict):
    eng = s.engine
    c = m.get("cmd")
    if c == "play":
        ctl["playing"] = True
    elif c == "pause":
        ctl["playing"] = False
    elif c == "speed":
        ctl["speed"] = max(0.1, min(3600.0, float(m["v"])))
    elif c == "step":
        s.advance(s.now + int(m["ms"]), skip_gaps=False)
    elif c == "jump":
        if "ms" in m:
            target = int(m["ms"])
        else:
            hh, mm = map(int, m["time"].split(":"))
            cur = datetime.fromtimestamp(s.now / 1000, ZoneInfo(s.tz))
            t = cur.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if t <= cur:
                t += timedelta(days=1)
            target = int(t.timestamp() * 1000)
        if target > s.now:
            s.advance(target, skip_gaps=False)
            ctl["reload"] = True
    elif c == "next_day":
        s.advance(s.day_end, skip_gaps=False)
        ctl["reload"] = True
    elif c == "chart":
        s.set_chart(m["symbol"])
        ctl["reload"] = True
    elif c == "order":
        side = 1 if m["side"] in (1, "buy") else -1
        for acc in m.get("accounts", []):
            if acc not in eng.accounts:
                continue
            lots, risk = _num(m.get("lots")), _num(m.get("risk_pct"))
            eng.submit(acc, m["symbol"], side, m.get("kind", "market"), _num(m.get("price")), _num(m.get("sl")),
                       _num(m.get("tp")), lots, None if lots else (risk or eng.accounts[acc].risk_pct),
                       "hand", m.get("tag", ""), m.get("note", ""))
    elif c == "modify":
        kw = {k: _num(m[k]) for k in ("sl", "tp", "price", "lots") if k in m}
        eng.modify(m["account"], int(m["id"]), **kw)
    elif c == "be":
        p = eng.accounts[m["account"]].positions.get(int(m["id"]))
        if p:
            eng.modify(m["account"], p.id, sl=p.entry)
    elif c == "close":
        eng.close(m["account"], int(m["id"]), float(m.get("fraction", 1.0)))
    elif c == "close_all":
        eng.close_all(m["account"])
    elif c == "cancel":
        eng.cancel(m["account"], int(m["id"]))
    elif c == "add_symbol":
        if m.get("symbol") in SYMBOLS and data.available_days(m["symbol"]) and s.add_symbol(m["symbol"]):
            ctl["reload"] = True
    elif c == "add_account":
        if m.get("account", {}).get("broker") in PROFILES["brokers"]:
            s.add_account(m["account"])
    elif c == "set_copy":
        s.set_copy(m["account"], m.get("to", []))
    elif c == "dom_step":
        if m.get("symbol") in s.symbols:
            s.dom_step[m["symbol"]] = max(1, min(400, int(m.get("ticks", 1))))
    elif c == "algo":
        s.algo_enabled = s.cfg["algo_enabled"] = bool(m.get("on"))
        eng.log("", "expert", "Algo Trading switched " + ("on" if s.algo_enabled else "off"))
    elif c == "attach":
        s.attach(m["type"], [a for a in m.get("accounts", []) if a in eng.accounts], m.get("params", {}))
    elif c == "detach":
        s.detach(int(m["index"]))
    elif c == "save":
        s.save()
    if not ctl["playing"] and c in ("order", "close", "close_all"):
        # the clock stands still: execute now at the current quote instead of waiting for the next tick
        for _ in range(2):                      # second pass executes the copier orders of the first
            for a in eng.accounts.values():
                for o in a.orders.values():
                    if o.kind in ("market", "close"):
                        o.active_ms = min(o.active_ms, eng.now)
            for sym in list(eng.q):
                eng.flush(sym)


@app.websocket("/ws/{sid}")
async def ws(sock: WebSocket, sid: str):
    await sock.accept()
    if sid not in SESSIONS:
        await sock.close()
        return
    s = SESSIONS[sid]
    ctl = {"playing": False, "speed": 1.0, "reload": False, "dirty": True}

    async def pump():
        last = time.monotonic()
        while True:
            await asyncio.sleep(0.05)
            now = time.monotonic()
            dt, last = min(now - last, 0.25), now
            if ctl["playing"] and not s.ended:
                s.advance(s.now + int(dt * 1000 * ctl["speed"]))
            if ctl["playing"] or ctl["dirty"]:
                ctl["dirty"] = False
                frame = dict(s.state(), type="frame", playing=ctl["playing"], speed=ctl["speed"],
                             events=s.take_events())
                if ctl["reload"]:
                    ctl["reload"] = False
                    s.take_ticks()
                    frame["reload"] = True
                else:
                    frame["ticks"] = s.take_ticks()
                await sock.send_json(frame)

    task = asyncio.create_task(pump())
    try:
        while True:
            m = await sock.receive_json()
            try:
                _handle(s, m, ctl)
            except Exception as e:  # a bad command must not kill the session
                s.engine.log("", "error", f"command failed: {e!r}")
            ctl["dirty"] = True
    except WebSocketDisconnect:
        pass
    finally:
        task.cancel()
        s.save()


app.mount("/static", StaticFiles(directory=STATIC), name="static")
