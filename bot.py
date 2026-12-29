"""Steady Merapi Desk — live prediction-market bot for predicted-predictions-week-01.

Strategy (conservative favorite basket, tuned for MPPM gamma=10):
- Holds a diversified basket of high-probability binary contracts (ask 0.80-0.97,
  tight spread, deep book) listed in basket.json. One side per event only.
- Per-position notional ~1.75% of equity; gross exposure capped at 23% of equity.
- Profit-lock: sell a position when its bid reaches 0.985 (near-certain, take the
  locked gain instead of riding resolution risk for the last 1.5 cents).
- Stop-loss per position: bid falls 0.10 below entry -> exit.
- Equity ratchet: once equity exceeds 100,500 a floor trails 500 below the peak;
  touching the floor flattens everything and halts (locked profit is kept).
- Hard stop: equity at or below 99,100 flattens everything and halts.
- Near-expiry guard: inside 12h of endDate, exit unless bid >= 0.97.
- Daily stop: equity down $800 from the UTC day start flattens and halts for the day.
- Deadline flatten at 2027-01-02T16:00Z locks the final result before the deadline.
Every race order is tagged client_order_id mf1.<commit8>.<n> with a persistent
counter. Runs on the entrant's own machine; the API key comes from the
environment (CT_API_KEY) and is never committed or logged.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BASE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
COMMIT8 = os.environ["RACE_COMMIT8"]
STATE_PATH = Path(os.environ.get("BOT_STATE", "bot-state.json"))
BASKET_PATH = Path(os.environ.get("BOT_BASKET", Path(__file__).with_name("basket.json")))
POLL_SEC = int(os.environ.get("POLL_SEC", "300"))
PER_POSITION_USD = 1750.0
GROSS_CAP_FRAC = 0.23
MIN_ASK, MAX_ASK, MAX_SPREAD = 0.80, 0.97, 0.025
PROFIT_LOCK_BID = 0.985
STOP_DROP = 0.10
HARD_STOP_EQUITY = 99100.0
RATCHET_ARM, RATCHET_GAP = 100500.0, 500.0
FLATTEN_AT = "2027-01-02T16:00:00+00:00"  # lock profit before the 23:47Z deadline
DAILY_STOP_USD = 800.0
UA = "steady-merapi-desk-bot"


def log(msg: str) -> None:
    print(f"{datetime.now(timezone.utc).isoformat()} {msg}", flush=True)


def curl_json(url: str, payload=None, auth: bool = False):
    cmd = ["curl", "-sS", "-m", "60", "-H", f"User-Agent: {UA}",
           "-H", "Content-Type: application/json"]
    if auth:
        cmd += ["-H", f"Authorization: Bearer {os.environ['CT_API_KEY']}"]
    if payload is not None:
        cmd += ["-X", "POST", "-d", json.dumps(payload)]
    cmd.append(url)
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    try:
        return json.loads(out.stdout)
    except Exception:
        return {"code": "transport", "message": (out.stdout or out.stderr)[:300]}


def load_state() -> dict:
    if STATE_PATH.exists():
        return json.loads(STATE_PATH.read_text())
    return {"n": 0, "entries": {}, "peak": 100000.0, "halted": False, "locked": False,
                "day": None, "day_start_equity": None, "halt_until_day": None}


def save_state(state: dict) -> None:
    STATE_PATH.write_text(json.dumps(state, indent=1))


def next_tag(state: dict) -> str:
    state["n"] += 1
    save_state(state)
    return f"mf1.{COMMIT8}.{state['n']}"


def place_order(state: dict, symbol: str, side: str, qty: float, limit_price: float) -> dict:
    payload = {
        "client_order_id": next_tag(state),
        "symbol": symbol,
        "asset_class": "prediction",
        "side": side,
        "type": "limit",
        "qty": f"{qty:.2f}",
        "limit_price": f"{limit_price:.3f}",
        "time_in_force": "gtc",
    }
    resp = curl_json(f"{BASE}/v1/orders", payload, auth=True)
    order = resp.get("order") if isinstance(resp, dict) else None
    if order:
        log(f"ORDER {side} {symbol} qty={qty:.2f} lim={limit_price:.3f} "
            f"status={order.get('status')} filled={order.get('filled_qty')} tag={payload['client_order_id']}")
    else:
        log(f"ORDER-REFUSED {side} {symbol} qty={qty:.2f} lim={limit_price:.3f} resp={json.dumps(resp)[:300]}")
    return resp


def place_sell_chunked(state: dict, symbol: str, qty: float, limit_price: float, equity: float) -> None:
    """Sell at most qty, in chunks under the 25%-of-equity order size cap."""
    max_notional = 0.24 * equity
    remaining = qty
    while remaining > 0.01:
        chunk = min(remaining, max_notional / max(limit_price, 0.001))
        chunk = round(chunk, 2)
        if chunk <= 0:
            break
        place_order(state, symbol, "sell", chunk, limit_price)
        remaining = round(remaining - chunk, 2)


def fetch_books(tokens: list[str]) -> dict:
    """One GET /book per token (the batch POST /books endpoint times out)."""
    from concurrent.futures import ThreadPoolExecutor

    def one(token: str):
        for _ in range(2):
            doc = curl_json(f"https://clob.polymarket.com/book?token_id={token}")
            if isinstance(doc, dict) and "bids" in doc:
                bids = sorted(((float(x["price"]), float(x["size"]))
                               for x in doc.get("bids") or []), reverse=True)
                asks = sorted((float(x["price"]), float(x["size"]))
                              for x in doc.get("asks") or [])
                return token, {
                    "bid": bids[0] if bids else None,
                    "ask": asks[0] if asks else None,
                    "ask_depth": sum(p * s for p, s in asks[:10]),
                }
            time.sleep(3)
        return token, None

    books = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        for token, book in pool.map(one, tokens):
            if book:
                books[token] = book
    return books


def tick(state: dict, basket: list[dict]) -> None:
    account = curl_json(f"{BASE}/v1/account", auth=True)
    equity = float(account["equity"])
    positions = curl_json(f"{BASE}/v1/positions", auth=True).get("items", [])
    held = {}
    gross = 0.0
    for p in positions:
        qty = float(p.get("qty", 0))
        if qty == 0:
            continue
        held[p["symbol"]] = p
        gross += abs(qty) * float(p.get("mark_price") or p.get("avg_entry_price") or 0)
    state["peak"] = max(state["peak"], equity)
    floor = state["peak"] - RATCHET_GAP if state["peak"] >= RATCHET_ARM else None
    log(f"TICK equity={equity:.2f} gross={gross:.0f} held={len(held)} "
        f"peak={state['peak']:.2f} floor={floor} halted={state['halted']}")

    books = fetch_books([b["token"] for b in basket])
    by_symbol = {b["symbol"]: b for b in basket}
    now = datetime.now(timezone.utc)

    open_orders_all = curl_json(f"{BASE}/v1/orders?limit=200", auth=True).get("items", [])
    open_sell_qty: dict[str, float] = {}
    for o in open_orders_all:
        if o.get("side") == "sell" and o.get("status") in ("accepted", "open", "partially_filled"):
            unfilled = float(o.get("qty") or 0) - float(o.get("filled_qty") or 0)
            if unfilled > 0:
                open_sell_qty[o["symbol"]] = open_sell_qty.get(o["symbol"], 0.0) + unfilled

    def flatten(reason: str) -> None:
        for symbol, p in held.items():
            b = by_symbol.get(symbol)
            book = books.get(b["token"]) if b else None
            bid = book["bid"][0] if book and book["bid"] else 0.01
            qty = float(p["qty"])
            if qty <= 0:
                log(f"FLATTEN-SKIP-SHORT {reason} {symbol} qty={qty}")
                continue
            qty = qty - open_sell_qty.get(symbol, 0.0)
            if qty <= 0.01:
                log(f"FLATTEN-SKIP-OPEN-SELL {reason} {symbol}")
                continue
            log(f"FLATTEN {reason} {symbol} qty={qty} bid={bid}")
            place_sell_chunked(state, symbol, qty, max(0.001, round(bid, 3)), equity)
            state["entries"].pop(symbol, None)
        save_state(state)

    if state["halted"]:
        if held:
            flatten("halted")
        return
    today = now.date().isoformat()
    if state.get("day") != today:
        state["day"] = today
        state["day_start_equity"] = equity
        save_state(state)
    if now >= datetime.fromisoformat(FLATTEN_AT):
        log(f"DEADLINE-FLATTEN equity={equity:.2f}; locking final result")
        flatten("deadline")
        state["halted"] = True
        state["locked"] = True
        save_state(state)
        return
    if state.get("halt_until_day") == today:
        return
    if (state.get("day_start_equity") is not None
            and equity <= state["day_start_equity"] - DAILY_STOP_USD):
        log(f"DAILY-STOP equity {equity:.2f} vs day start {state['day_start_equity']:.2f}")
        flatten("daily-stop")
        state["halt_until_day"] = today
        save_state(state)
        return
    if equity <= HARD_STOP_EQUITY:
        log(f"HARD-STOP equity {equity:.2f} <= {HARD_STOP_EQUITY}")
        flatten("hard-stop")
        state["halted"] = True
        save_state(state)
        return
    if floor is not None and equity <= floor and held:
        log(f"RATCHET-FLOOR equity {equity:.2f} <= floor {floor:.2f}; locking profit")
        flatten("ratchet")
        state["halted"] = True
        state["locked"] = True
        save_state(state)
        return

    # Exits first.
    for symbol, p in list(held.items()):
        b = by_symbol.get(symbol)
        if not b:
            continue
        book = books.get(b["token"])
        if not book or not book["bid"]:
            continue
        bid = book["bid"][0]
        entry = state["entries"].get(symbol, {}).get("entry")
        end = b.get("endDate")
        near_expiry = False
        if end:
            try:
                end_dt = datetime.fromisoformat(end.replace("Z", "+00:00"))
                near_expiry = (end_dt - now).total_seconds() < 12 * 3600
            except ValueError:
                pass
        reason = None
        if bid >= PROFIT_LOCK_BID:
            reason = "profit-lock"
        elif entry and bid <= entry - STOP_DROP:
            reason = "stop-loss"
        elif near_expiry and bid < 0.97:
            reason = "near-expiry"
        if reason:
            qty = float(p["qty"])
            if qty <= 0:
                log(f"EXIT-SKIP-SHORT {reason} {symbol} qty={qty} bid={bid}")
                continue
            qty = qty - open_sell_qty.get(symbol, 0.0)
            if qty <= 0.01:
                log(f"EXIT-SKIP-OPEN-SELL {reason} {symbol} bid={bid}")
                continue
            log(f"EXIT {reason} {symbol} qty={qty} bid={bid} entry={entry}")
            place_sell_chunked(state, symbol, qty, round(bid, 3), equity)
            state["entries"].pop(symbol, None)
            held.pop(symbol)
            gross -= qty * bid
            save_state(state)

    # Entries.
    open_orders = curl_json(f"{BASE}/v1/orders?limit=200", auth=True).get("items", [])
    open_buys = {o["symbol"] for o in open_orders
                 if o.get("side") == "buy" and o.get("status") in ("accepted", "open", "partially_filled")}
    cap = GROSS_CAP_FRAC * equity
    for b in basket:
        symbol = b["symbol"]
        if symbol in held or symbol in open_buys or gross + PER_POSITION_USD > cap:
            continue
        book = books.get(b["token"])
        if not book or not book["ask"] or not book["bid"]:
            continue
        ask, ask_size = book["ask"]
        bid = book["bid"][0]
        if not (MIN_ASK <= ask <= MAX_ASK) or ask - bid > MAX_SPREAD:
            log(f"SKIP {symbol} ask={ask} bid={bid} outside entry band")
            continue
        if book["ask_depth"] < PER_POSITION_USD:
            log(f"SKIP {symbol} ask_depth={book['ask_depth']:.0f} too thin")
            continue
        qty = round(PER_POSITION_USD / ask, 2)
        resp = place_order(state, symbol, "buy", qty, round(ask, 3))
        order = resp.get("order") if isinstance(resp, dict) else None
        if not order and isinstance(resp, dict):
            max_qty = (resp.get("details") or {}).get("max_qty")
            if max_qty and float(max_qty) >= 5:
                qty = round(float(max_qty), 2)
                log(f"RETRY volume_cap {symbol} qty={qty}")
                resp = place_order(state, symbol, "buy", qty, round(ask, 3))
                order = resp.get("order") if isinstance(resp, dict) else None
        if order and float(order.get("filled_qty") or 0) > 0:
            filled = float(order["filled_qty"])
            state["entries"][symbol] = {"entry": ask, "qty": filled}
            gross += filled * ask
            held[symbol] = order
            save_state(state)
    save_state(state)


def main() -> int:
    basket = json.loads(BASKET_PATH.read_text())
    state = load_state()
    log(f"START commit8={COMMIT8} basket={len(basket)} poll={POLL_SEC}s state_n={state['n']}")
    while True:
        try:
            tick(state, basket)
        except Exception as exc:  # keep the desk alive; log and retry next tick
            log(f"TICK-ERROR {type(exc).__name__}: {exc}")
        if os.environ.get("ONCE") == "1":
            return 0
        time.sleep(POLL_SEC)


if __name__ == "__main__":
    raise SystemExit(main())
