"""Run-once live tick for predicted-crypto-week-02 (Steady Spot Basket).

One invocation = one tick: sample Kraken spot mids for BTC/ETH/SOL,
read paper equity + positions from predicted.gg, rebalance toward the
capped spot targets in strategy.py, exit. Scheduling is external
(cron). Every race order is tagged mf1.<commit8>.<n> with a persisted
monotonic counter; the exact order body is persisted before sending so
a transport failure retries identically (client_order_id is idempotent
venue-side) instead of duplicating. Credentials live outside the repo
(~/.predicted/predicted-crypto-week-02.json), never committed.

The venue serves no market data, so mids come from Kraken's public
ticker and the EMA/vol history is seeded from Kraken hourly OHLC
closes when short. GETs retry with gzip + Connection: close (large
responses drop otherwise); POSTs are never blind-retried.

Env: PREDICTED_CRED, BOT_STATE, RACE_COMMIT8 (or state.commit8)
Usage: python3 bot.py [--dry-run]
"""
import fcntl
import gzip
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from strategy import ASSETS, TRANCHES, plan_orders  # noqa: E402

BASE = "https://api.predicted.gg"
CRED_PATH = os.environ.get(
    "PREDICTED_CRED",
    os.path.expanduser("~/.predicted/predicted-crypto-week-02.json"))
STATE_PATH = os.environ.get(
    "BOT_STATE",
    os.path.expanduser("~/.predicted/predicted-crypto-week-02-state.json"))
KRAKEN_PAIR = {"BTC-USD": "XBTUSD", "ETH-USD": "ETHUSD",
               "SOL-USD": "SOLUSD"}
HISTORY_CAP = 240


def http_json(url, api_key=None, body=None, tries=1):
    last = None
    for i in range(tries):
        try:
            headers = {"Accept": "application/json",
                       "Accept-Encoding": "gzip",
                       "User-Agent": "belang-crypto-steady/1.0",
                       "Connection": "close"}
            if api_key:
                headers["Authorization"] = "Bearer " + api_key
            data = None
            if body is not None:
                data = json.dumps(body).encode()
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(
                url, data=data,
                method="POST" if body is not None else "GET",
                headers=headers)
            with urllib.request.urlopen(req, timeout=25) as r:
                raw = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                return json.loads(raw.decode())
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            if exc.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            last = RuntimeError(
                f"HTTP {exc.code}: {raw.decode(errors='replace')[:500]}")
            last.status = exc.code
            if i + 1 < tries:
                time.sleep(min(2 * (i + 1), 10))
        except Exception as exc:  # GETs retry; POST caller decides
            last = exc
            if i + 1 < tries:
                time.sleep(min(2 * (i + 1), 10))
    raise last


class Api:
    def __init__(self, api_key):
        self.key = api_key

    def get(self, path):
        return http_json(BASE + path, self.key, tries=8)

    def post_order(self, body):
        return http_json(BASE + "/v1/orders", self.key, body=body, tries=1)


def load_state():
    try:
        return json.load(open(STATE_PATH))
    except (OSError, ValueError):
        return {"history": {}, "seq": 0, "peak_equity": 0,
                "tranches_done": 0, "pending": None, "orders_sent": 0,
                "last_order_at": None}


def save_state(state):
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f)
    os.replace(tmp, STATE_PATH)


def kraken_mids():
    pairs = ",".join(KRAKEN_PAIR[s] for s in ASSETS)
    data = http_json(
        f"https://api.kraken.com/0/public/Ticker?pair={pairs}", tries=4)
    result = data.get("result", {})
    mids = {}
    for sym in ASSETS:
        for alt, row in result.items():
            if KRAKEN_PAIR[sym].replace("XBT", "BTC") in alt.replace(
                    "XXBT", "BTC").replace("ZUSD", "USD") or \
                    alt.endswith(KRAKEN_PAIR[sym][-3:]) and \
                    sym.split("-")[0] in alt:
                bid, ask = float(row["b"][0]), float(row["a"][0])
                if bid > 0 and ask > 0:
                    mids[sym] = (bid + ask) / 2
    # Fallback: match by order of magnitude if names differ.
    if len(mids) < len(ASSETS):
        rows = list(result.values())
        for sym, row in zip(ASSETS, rows):
            if sym not in mids:
                bid, ask = float(row["b"][0]), float(row["a"][0])
                if bid > 0 and ask > 0:
                    mids[sym] = (bid + ask) / 2
    return mids


def seed_history(history):
    for sym in ASSETS:
        if len(history.get(sym, [])) >= 48:
            continue
        try:
            data = http_json(
                "https://api.kraken.com/0/public/OHLC"
                f"?pair={KRAKEN_PAIR[sym]}&interval=60", tries=3)
            rows = next(iter(data.get("result", {}).values()), [])
            closes = [float(r[4]) for r in rows if float(r[4]) > 0]
            if len(closes) >= 24:
                history[sym] = closes[-HISTORY_CAP:]
        except Exception as exc:
            print("seed failed", sym, exc)


def holdings_usd(positions, mids):
    out = {}
    for p in positions.get("items", []):
        sym = str(p.get("symbol", "")).split(".")[0]
        if sym not in ASSETS:
            continue
        value = None
        for key in ("market_value", "notional", "value"):
            if p.get(key) is not None:
                value = float(p[key])
                break
        if value is None and p.get("qty") is not None:
            mark = float(p.get("mark_price") or p.get("entry_price")
                         or mids.get(sym, 0))
            value = float(p["qty"]) * mark
        if value is not None:
            out[sym] = value
    return out


def main():
    dry_run = "--dry-run" in sys.argv
    cred = json.load(open(CRED_PATH))
    lock_fd = os.open(STATE_PATH + ".lock", os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("another tick holds the lock; exiting")
        return
    state = load_state()
    commit8 = os.environ.get("RACE_COMMIT8") or state.get("commit8")
    if not commit8:
        raise RuntimeError("commit8 unknown: set RACE_COMMIT8 or state.commit8")
    api = Api(cred["api_key"])
    now = datetime.now(timezone.utc)

    if state.get("pending") and not dry_run:
        print("retrying pending order identically:",
              state["pending"]["client_order_id"])
        try:
            api.post_order(state["pending"])
            state["pending"] = None
            state["orders_sent"] = state.get("orders_sent", 0) + 1
            state["last_order_at"] = now.isoformat()
            save_state(state)
        except Exception as exc:
            if 400 <= getattr(exc, "status", 0) < 500:
                print("pending refused for good, dropping it:", exc)
                state["pending"] = None
                save_state(state)
            else:
                print("pending still unconfirmed:", exc)
                save_state(state)
                return

    history = state.setdefault("history", {})
    seed_history(history)
    mids = kraken_mids()
    for sym, mid in mids.items():
        history[sym] = (history.get(sym, []) + [mid])[-HISTORY_CAP:]

    account = api.get("/v1/account")
    equity = float(account.get("equity") or account.get("cash") or 0)
    state["peak_equity"] = max(state.get("peak_equity", 0), equity)
    held = holdings_usd(api.get("/v1/positions"), mids)
    plan = plan_orders(equity=equity, holdings_usd=held, history=history,
                       peak_equity=state["peak_equity"],
                       tranches_done=state.get("tranches_done", 0))
    print(f"equity={equity:.2f} peak={state['peak_equity']:.2f} "
          f"tranche={state.get('tranches_done', 0)}/{TRANCHES} "
          f"mids={mids} held={held} orders={len(plan)}")

    sent = 0
    for order in plan:
        if order.symbol not in mids:
            continue
        qty = order.notional_usd / mids[order.symbol]
        state["seq"] = state.get("seq", 0) + 1
        body = {"client_order_id": f"mf1.{commit8}.{state['seq']}",
                "symbol": order.symbol, "asset_class": "crypto",
                "side": order.side, "type": "market",
                "time_in_force": "gtc",
                "qty": f"{qty:.8f}".rstrip("0").rstrip(".")}
        if dry_run:
            print("dry-run order", body)
            continue
        state["pending"] = body
        save_state(state)
        try:
            resp = api.post_order(body)
            state["pending"] = None
            state["orders_sent"] = state.get("orders_sent", 0) + 1
            state["last_order_at"] = datetime.now(timezone.utc).isoformat()
            sent += 1
            o = resp.get("order", resp)
            print("sent", body["client_order_id"], body["side"],
                  body["symbol"], body["qty"], "status", o.get("status"),
                  "filled", o.get("filled_qty"))
        except Exception as exc:
            if 400 <= getattr(exc, "status", 0) < 500:
                print("order refused:", body["client_order_id"], exc)
                state["pending"] = None
                save_state(state)
                continue
            print("order kept pending:", body["client_order_id"], exc)
            break
    if sent and state.get("tranches_done", 0) < TRANCHES:
        state["tranches_done"] = state.get("tranches_done", 0) + 1
    save_state(state)


if __name__ == "__main__":
    main()
