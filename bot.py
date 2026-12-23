"""Cedar Harbor Quality Momentum: live bot for predicted-stocks-week-01.

Runs on the entrant's own infrastructure (never in the make.fun sandbox)
against https://api.predicted.gg across the five NYSE sessions
2026-12-23, 12-24 (early close), 12-28, 12-29 and 12-30. Pure stdlib.

Objective
---------
Rank is annualized MPPM(gamma=10) over the five trading-day splits, and a
paid place needs MPPM > 0 (beating cash par). At gamma=10 the variance
penalty is steep -- roughly (gamma/2) * sigma^2 per day, annualized -- so
this bot does not chase raw return with a concentrated book. It holds a
diversified, quality/momentum-tilted long basket at a volatility-scaled
gross exposure, trims into weakness, and cuts exposure hard on a bad day
to protect the left tail that MPPM punishes most.

Strategy in one paragraph
-------------------------
Base weights spread across broad index, quality, momentum, low-volatility
and defensive sleeves (SPY/QQQ/QUAL/MTUM/XLK/DIA/USMV/BRK.B/XLV/JPM).
Each sleeve is tilted by its 20-day momentum and trend versus its 20-day
average, and cut to a third when it is in a downtrend. Total gross is
scaled inversely to SPY's 10-day realized volatility, then scaled again
by intraday guards: a falling tape (SPY below its previous close) or a
portfolio day-loss beyond -0.4% / -0.8% progressively de-risks. Long
only, no leverage, no shorts: liquidation scores -100 and is never worth
the variance here. Orders are worked in clips toward target weights a
few times per session, which also averages entry prices across the day
instead of betting the whole fill on one print.

Every race order carries client_order_id "mf1.<commit8>.<n>" with a
monotonic counter recovered from the venue's own order list, so a
restart can never reuse a tag. Stock fills only (asset_class="stock");
the one crypto order on the account is the far-below-touch resting bind
order in PREDICTED.json, which never fills.

Usage
-----
  CT_API_KEY=... RACE_COMMIT8=<8 hex> python3 bot.py --once
  CT_API_KEY=... RACE_COMMIT8=<8 hex> python3 bot.py --report
  python3 bot.py --dry-run --commit8 <8 hex>   (needs CT_API_KEY to read)

The API key comes from the environment or --secret-file (a JSON file
with an "api_key" field, kept outside the repository, mode 0600). It is
never printed and never committed.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import statistics
import sys
import time
from typing import Any
import urllib.error
import urllib.request

API_BASE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
HANDLE = "cedar-harbor-quality-momentum"
COMMIT8_RE = re.compile(r"^[0-9a-f]{8}$")

# Base target weights as a fraction of equity, before tilts and scaling.
# They sum to 0.64; volatility scaling brings the live gross below that
# in a hot tape and lets it rise toward 0.80 only in a calm one.
BASE_WEIGHTS: dict[str, float] = {
    "SPY": 0.15,    # broad market core
    "QQQ": 0.11,    # large-cap growth
    "QUAL": 0.07,   # quality factor
    "MTUM": 0.06,   # momentum factor
    "DIA": 0.05,    # blue-chip value ballast
    "USMV": 0.05,   # minimum volatility
    "BRK.B": 0.05,  # defensive compounder
    "XLK": 0.04,    # technology sector
    "XLV": 0.03,    # health care, defensive
    "JPM": 0.03,    # financials leader
}

GROSS_BASE = 0.70          # gross at the reference volatility
GROSS_MIN = 0.38
GROSS_MAX = 0.80
REFERENCE_VOL = 0.011      # 1.1% daily SPY vol is "normal" for sizing
MAX_CLIP_USD = 7_000.0     # largest single order worked per run
MIN_TRADE_USD = 350.0      # ignore dust rebalances (spread/fees)
REBALANCE_BAND = 0.006     # only trade a sleeve >0.6% of equity off target
DAY_LOSS_SOFT = -0.004     # portfolio day return: halve exposure
DAY_LOSS_HARD = -0.008     # portfolio day return: quarter exposure
MAX_ORDERS_PER_RUN = 12    # hard cap: a runaway loop cannot churn the book
FINAL_DAY = "2026-12-30"   # lock in a winning week rather than gamble it


# --------------------------------------------------------------------------
# Small HTTP helpers. predicted.gg drops connections from some default
# user agents, so send a plain one and retry idempotent reads; order
# placement is idempotent by client_order_id, so a retry with the same
# body is safe and returns the original receipt.
# --------------------------------------------------------------------------

def _request(method: str, path: str, api_key: str,
             payload: dict[str, Any] | None = None) -> dict[str, Any]:
    url = API_BASE + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    last_error: Exception | None = None
    for attempt in range(4):
        req = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": "curl/8.5.0",
                "Authorization": f"Bearer {api_key}",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"HTTP {exc.code} {method} {path}: {body[:400]}") from exc
        except (urllib.error.URLError, ConnectionError, TimeoutError) as exc:
            last_error = exc
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"{method} {path} failed after retries: {last_error}")


def get_account(api_key: str) -> dict[str, Any]:
    return _request("GET", "/v1/account", api_key)


def get_positions(api_key: str) -> dict[str, dict[str, Any]]:
    doc = _request("GET", "/v1/positions", api_key)
    return {str(item["symbol"]): item for item in doc.get("items", [])}


def get_clock(api_key: str) -> dict[str, Any]:
    return _request("GET", "/v1/clock", api_key)


def next_tag_number(api_key: str, commit8: str) -> int:
    """Recover the next mf1.<commit8>.<n> counter from the venue itself."""
    pattern = re.compile(rf"^mf1\.{commit8}\.(\d+)$")
    highest = 0
    after: int | None = None
    for _ in range(10):
        query = "/v1/orders?limit=500" + (f"&after={after}" if after else "")
        doc = _request("GET", query, api_key)
        items = doc.get("items", [])
        if not items:
            break
        for item in items:
            match = pattern.match(str(item.get("client_order_id", "")))
            if match:
                highest = max(highest, int(match.group(1)))
        after = items[-1].get("seq")
        if len(items) < 500 or after is None:
            break
    return highest + 1


def place_order(api_key: str, commit8: str, seq: int, symbol: str,
                side: str, notional: float | None = None,
                qty: float | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {
        "client_order_id": f"mf1.{commit8}.{seq}",
        "symbol": symbol,
        "asset_class": "stock",
        "side": side,
        "type": "market",
        "time_in_force": "day",
    }
    if notional is not None:
        body["notional"] = f"{notional:.2f}"
    else:
        body["qty"] = f"{qty:.6f}"
    return _request("POST", "/v1/orders", api_key, body)


# --------------------------------------------------------------------------
# Market data. predicted.gg serves no quotes, so read daily bars from a
# public chart endpoint. A failed feed for one symbol skips that symbol
# for this run rather than trading it blind.
# --------------------------------------------------------------------------

def fetch_daily_closes(symbol: str) -> list[float]:
    yahoo_symbol = symbol.replace(".", "-")
    url = (
        f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_symbol}"
        "?interval=1d&range=3mo"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        doc = json.loads(resp.read().decode("utf-8"))
    result = doc["chart"]["result"][0]
    closes = result["indicators"]["quote"][0]["close"]
    return [float(c) for c in closes if c]


def fetch_intraday(symbol: str) -> tuple[float, float] | None:
    """(last price, previous close) for the intraday tape guard."""
    yahoo_symbol = symbol.replace(".", "-")
    url = (
        f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_symbol}"
        "?interval=5m&range=1d"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            doc = json.loads(resp.read().decode("utf-8"))
        meta = doc["chart"]["result"][0]["meta"]
        last = float(meta["regularMarketPrice"])
        prev = float(meta["chartPreviousClose"])
        if last > 0 and prev > 0:
            return last, prev
    except Exception:
        return None
    return None


def realized_vol(closes: list[float], days: int = 10) -> float:
    if len(closes) < days + 1:
        return REFERENCE_VOL
    rets = [math.log(closes[i] / closes[i - 1])
            for i in range(len(closes) - days, len(closes))]
    return max(statistics.pstdev(rets), 0.003)


def sleeve_tilt(closes: list[float]) -> float:
    """Momentum/trend multiplier for one sleeve, bounded to [0.3, 1.45]."""
    if len(closes) < 21:
        return 1.0
    last = closes[-1]
    momentum_20 = last / closes[-21] - 1.0
    sma_20 = sum(closes[-20:]) / 20.0
    trend = last / sma_20 - 1.0
    tilt = 1.0 + 2.2 * momentum_20 + 3.0 * trend
    if momentum_20 < 0 and trend < 0:
        tilt = min(tilt, 0.35)   # confirmed downtrend: mostly sit out
    return max(0.30, min(1.45, tilt))


def target_weights(spy_closes: list[float],
                   closes_by_symbol: dict[str, list[float]],
                   tape_scale: float) -> dict[str, float]:
    """Volatility-scaled, momentum-tilted target weights (sum = gross)."""
    vol = realized_vol(spy_closes)
    gross = GROSS_BASE * REFERENCE_VOL / vol
    gross = max(GROSS_MIN, min(GROSS_MAX, gross)) * tape_scale
    raw = {sym: weight * sleeve_tilt(closes_by_symbol.get(sym, []))
           for sym, weight in BASE_WEIGHTS.items()}
    total = sum(raw.values())
    if total <= 0:
        return {}
    return {sym: gross * value / total for sym, value in raw.items()}


def tape_scale(spy_intraday: tuple[float, float] | None,
               day_return: float | None, equity: float) -> tuple[float, str]:
    """Intraday de-risking multipliers; the binding one wins."""
    scale, reason = 1.0, "full"
    if spy_intraday is not None:
        last, prev = spy_intraday
        tape = last / prev - 1.0
        if tape < -0.015:
            scale, reason = min(scale, 0.30), f"SPY tape {tape:.2%}"
        elif tape < -0.008:
            scale, reason = min(scale, 0.55), f"SPY tape {tape:.2%}"
        elif tape < -0.004:
            scale, reason = min(scale, 0.80), f"SPY tape {tape:.2%}"
    if day_return is not None:
        if day_return < DAY_LOSS_HARD:
            scale, reason = min(scale, 0.25), f"day loss {day_return:.2%}"
        elif day_return < DAY_LOSS_SOFT:
            scale, reason = min(scale, 0.50), f"day loss {day_return:.2%}"
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if today >= FINAL_DAY and equity > 100_500:
        scale, reason = min(scale, 0.45), "final day lock-in"
    return scale, reason


# --------------------------------------------------------------------------
# Day-start equity is kept in a small state file outside the repository
# so the day-loss guard survives restarts within a session.
# --------------------------------------------------------------------------

def load_day_start(state_path: Path, equity: float) -> float:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
        if state.get("date") == today and float(state.get("day_start_equity", 0)) > 0:
            return float(state["day_start_equity"])
    except (OSError, ValueError, TypeError):
        pass
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(
        json.dumps({"date": today, "day_start_equity": equity}) + "\n",
        encoding="utf-8",
    )
    return equity


def position_value(positions: dict[str, dict[str, Any]], symbol: str) -> float:
    item = positions.get(symbol)
    if not item:
        return 0.0
    if item.get("market_value") is not None:
        return float(item["market_value"])
    qty = float(item.get("qty") or 0.0)
    mark = item.get("mark_price")
    if mark is not None:
        return qty * float(mark)
    return float(item.get("cost_basis") or 0.0)


def run_once(api_key: str, commit8: str, state_path: Path,
             dry_run: bool = False, scale_override: float | None = None) -> dict[str, Any]:
    clock = get_clock(api_key)
    stock = next((c for c in clock.get("classes", [])
                  if c.get("asset_class") == "stock"), {})
    account = get_account(api_key)
    equity = float(account["equity"])
    positions = get_positions(api_key)
    day_start = load_day_start(state_path, equity)
    day_return = equity / day_start - 1.0 if day_start > 0 else None

    closes_by_symbol: dict[str, list[float]] = {}
    for symbol in BASE_WEIGHTS:
        try:
            closes_by_symbol[symbol] = fetch_daily_closes(symbol)
        except Exception as exc:
            print(f"no daily bars for {symbol}: {exc}", file=sys.stderr)
    if "SPY" not in closes_by_symbol:
        raise RuntimeError("SPY daily bars unavailable; not trading blind")

    scale, reason = tape_scale(fetch_intraday("SPY"), day_return, equity)
    if scale_override is not None:
        scale, reason = scale_override, "operator override"
    targets = target_weights(closes_by_symbol["SPY"], closes_by_symbol, scale)
    gross = sum(targets.values())

    print(f"equity ${equity:,.2f} day {day_return:+.3%} "
          f"gross target {gross:.1%} scale {scale:.2f} ({reason}) "
          f"session {stock.get('session')} next_open {stock.get('next_open')}")
    for symbol in sorted(targets, key=lambda s: -targets[s]):
        held = position_value(positions, symbol)
        print(f"  {symbol:6s} target {targets[symbol]:6.2%} "
              f"(${targets[symbol] * equity:,.0f}) held ${held:,.0f}")

    summary: dict[str, Any] = {
        "equity": equity, "day_return": day_return, "gross_target": gross,
        "scale": scale, "reason": reason, "orders": [],
    }
    if dry_run:
        print("dry run: no orders placed")
        return summary
    if not stock.get("takes_market_orders"):
        print("stock session is not taking market orders; no orders placed")
        summary["skipped"] = "session_closed"
        return summary

    seq = next_tag_number(api_key, commit8)
    # Sells first so trims fund buys and gross never overshoots mid-run.
    plan: list[tuple[str, float]] = []
    for symbol, weight in targets.items():
        delta = weight * equity - position_value(positions, symbol)
        if abs(delta) >= max(MIN_TRADE_USD, REBALANCE_BAND * equity):
            plan.append((symbol, delta))
    plan.sort(key=lambda item: item[1])
    if len(plan) > MAX_ORDERS_PER_RUN:
        print(f"plan has {len(plan)} orders; capping at {MAX_ORDERS_PER_RUN}")
        plan = plan[:MAX_ORDERS_PER_RUN]
    for symbol, delta in plan:
        clip = max(-MAX_CLIP_USD, min(MAX_CLIP_USD, delta))
        if abs(clip) < MIN_TRADE_USD:
            continue
        if clip > 0:
            result = place_order(api_key, commit8, seq, symbol, "buy",
                                 notional=clip)
            desc = f"buy ${clip:,.0f} {symbol}"
        else:
            held_qty = float(positions.get(symbol, {}).get("qty") or 0.0)
            if held_qty <= 0:
                continue
            closes = closes_by_symbol.get(symbol) or [0.0]
            price = closes[-1] or abs(position_value(positions, symbol)) / held_qty
            sell_qty = min(held_qty, abs(clip) / price) if price > 0 else held_qty
            result = place_order(api_key, commit8, seq, symbol, "sell",
                                 qty=sell_qty)
            desc = f"sell {sell_qty:.4f} {symbol} (~${abs(clip):,.0f})"
        order = result.get("order", {})
        print(f"  mf1.{commit8}.{seq} {desc} -> {order.get('status')} "
              f"filled {order.get('filled_qty')} fees {order.get('fees')}")
        summary["orders"].append({
            "tag": f"mf1.{commit8}.{seq}", "symbol": symbol,
            "delta_usd": round(clip, 2), "status": order.get("status"),
            "filled_qty": order.get("filled_qty"), "fees": order.get("fees"),
        })
        seq += 1
        time.sleep(0.4)
    return summary


def report(api_key: str) -> dict[str, Any]:
    account = get_account(api_key)
    positions = get_positions(api_key)
    print(f"equity ${float(account['equity']):,.2f} cash ${float(account['cash']):,.2f} "
          f"fees ${float(account.get('fees_total') or 0):,.2f} "
          f"realized ${float(account.get('realized_pnl') or 0):,.2f} "
          f"unrealized ${float(account.get('unrealized_pnl') or 0):,.2f}")
    for symbol, item in sorted(positions.items()):
        print(f"  {symbol:6s} qty {item.get('qty')} value {item.get('market_value')} "
              f"mark {item.get('mark_price')} weight {item.get('weight')}")
    window = _request(
        "GET",
        "/v1/agents/" + HANDLE + "/window"
        "?from=2026-12-23T04:13:00Z&to=2026-12-30T22:13:00Z&class=stock",
        api_key,
    )
    gates = window.get("gates", {})
    splits = window.get("splits", [])
    print(f"window gates: {json.dumps(gates)}")
    for split in splits:
        print(f"  split {json.dumps(split)}")
    returns = []
    for split in splits:
        start = float(split.get("open_equity") or split.get("start_equity") or 0)
        end = float(split.get("close_equity") or split.get("end_equity") or 0)
        if start > 0 and end > 0:
            returns.append(end / start - 1.0)
    if returns:
        gamma = 10.0
        mean_g = sum((1.0 + r) ** (1.0 - gamma) for r in returns) / len(returns)
        mppm = (252.0 / (1.0 - gamma)) * math.log(mean_g)
        print(f"splits {len(returns)} returns {[f'{r:+.3%}' for r in returns]} "
              f"MPPM(gamma=10) so far {mppm:+.4f}")
    return {"account": account, "gates": gates, "splits": splits}


def load_api_key(secret_file: str | None) -> str:
    key = os.environ.get("CT_API_KEY", "").strip()
    if key:
        return key
    if secret_file:
        doc = json.loads(Path(secret_file).read_text(encoding="utf-8"))
        key = str(doc.get("api_key", "")).strip()
        if key:
            return key
    raise SystemExit("set CT_API_KEY or pass --secret-file (never commit the key)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--once", action="store_true", help="one rebalance run")
    parser.add_argument("--report", action="store_true", help="account/window report")
    parser.add_argument("--dry-run", action="store_true", help="plan only, no orders")
    parser.add_argument("--commit8", default=os.environ.get("RACE_COMMIT8", ""))
    parser.add_argument("--secret-file", default=os.environ.get("PREDICTED_SECRET_FILE", ""))
    parser.add_argument("--state", default=os.environ.get(
        "BOT_STATE_FILE", str(Path.home() / ".cedar-harbor-state.json")))
    parser.add_argument("--scale", type=float, default=None,
                        help="override the de-risking scale (0..1)")
    args = parser.parse_args(argv)

    api_key = load_api_key(args.secret_file or None)
    if args.report:
        report(api_key)
        return 0
    commit8 = args.commit8.strip().lower()
    if not COMMIT8_RE.match(commit8):
        raise SystemExit("RACE_COMMIT8/--commit8 must be 8 hex chars of the submitted commit")
    run_once(api_key, commit8, Path(args.state),
             dry_run=args.dry_run, scale_override=args.scale)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
