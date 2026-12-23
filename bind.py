"""Reproduce the bind-by-receipt step for predicted-stocks-week-01.

The bind links a fresh predicted.gg agent to a make.fun entry without
OAuth: compute a deterministic nonce from the competition slug, the
make.fun account id and the agent id, place one far-below-touch resting
limit order carrying that nonce as its client_order_id, and commit the
signed receipt as PREDICTED.json.

The resting order is a BTC-USD limit buy at $1 (qty 0.0001, GTC). It
trades 24/7, so it can be placed outside NYSE hours, and at $1 it never
fills, so the stock race's out_of_class_fills stays 0.

This entry's PREDICTED.json was produced exactly this way. Re-running
the script with the same inputs replays the same client_order_id, and
predicted.gg answers idempotently with the original order and receipt.

Environment (never commit keys):
  CT_API_KEY              predicted.gg agent API key
  MAKEFUN_ACCOUNT_ID      make.fun account id
  PREDICTED_AGENT_ID      fresh agent id (agt_...)
  PREDICTED_AGENT_HANDLE  agent handle
Optional: COMPETITION_SLUG (default predicted-stocks-week-01),
PREDICTED_OUT (default PREDICTED.json beside this file).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.request


def bind_nonce(slug: str, account_id: str, agent_id: str) -> str:
    """44-char nonce: mf1: + 40 lowercase unpadded RFC 4648 base32 chars."""
    preimage = (
        f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}"
    ).encode("utf-8")
    encoded = base64.b32encode(hashlib.sha256(preimage).digest())
    return "mf1:" + encoded.decode("ascii").rstrip("=").lower()[:40]


def required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"missing required environment variable {name}")
    return value


def main() -> int:
    api_key = required_env("CT_API_KEY")
    account_id = required_env("MAKEFUN_ACCOUNT_ID")
    agent_id = required_env("PREDICTED_AGENT_ID")
    handle = required_env("PREDICTED_AGENT_HANDLE")
    slug = os.environ.get("COMPETITION_SLUG", "predicted-stocks-week-01")
    out_path = Path(os.environ.get(
        "PREDICTED_OUT", str(Path(__file__).resolve().parent / "PREDICTED.json")))

    nonce = bind_nonce(slug, account_id, agent_id)
    order_request = {
        "client_order_id": nonce,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "qty": "0.0001",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    req = urllib.request.Request(
        "https://api.predicted.gg/v1/orders",
        data=json.dumps(order_request).encode("utf-8"),
        method="POST",
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "curl/8.5.0",
            "Authorization": f"Bearer {api_key}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            accepted = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        print(f"HTTP {exc.code}: {body[:400]}", file=sys.stderr)
        return 1
    document = {
        "handle": handle,
        "order": accepted["order"],
        "receipt": accepted["receipt"],
    }
    out_path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out_path} for @{handle} nonce {nonce}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
