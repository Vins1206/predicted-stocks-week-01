"""Sandbox entrypoint for predicted-stocks-week-01 (Python 3.13, pure stdlib).

The make.fun grader runs this file offline (env_secrets: false, no network).
Its only scored job is to copy the bind-by-receipt file PREDICTED.json from
the repository root to /output/PREDICTED.json, byte for byte, so the house
can read the bound predicted.gg agent's signed window snapshot and score
the five NYSE trading-day splits with MPPM(gamma=10).

Live trading is separate: bot.py runs on the entrant's own infrastructure
against https://api.predicted.gg during the NYSE sessions and tags every
race order mf1.<commit8>.<n>. Nothing in this entrypoint trades, reads a
secret, or touches the network.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import sys

# The house gate: PREDICTED.json is valid UTF-8 JSON within 16,384 bytes,
# holding a handle, an order whose client_order_id is the deterministic
# mf1:<40-char base32> bind nonce, and a signed receipt. Validate before
# copying so a corrupt bind file fails loudly here instead of scoring
# valid = 0 at the deadline reading.
MAX_BIND_BYTES = 16_384
NONCE_RE = re.compile(r"^mf1:[a-z2-7]{40}$")


def validate_bind_file(path: Path) -> str | None:
    """Return an error message, or None when the bind file is well formed."""
    raw = path.read_bytes()
    if len(raw) > MAX_BIND_BYTES:
        return f"PREDICTED.json is {len(raw)} bytes, over the {MAX_BIND_BYTES} cap"
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return f"PREDICTED.json is not valid UTF-8 JSON: {exc}"
    order = document.get("order") or {}
    receipt = document.get("receipt") or {}
    if not document.get("handle"):
        return "PREDICTED.json has no handle"
    if not NONCE_RE.match(str(order.get("client_order_id", ""))):
        return "bind order client_order_id is not an mf1:<base32> nonce"
    if order.get("client_order_id") != receipt.get("client_order_id"):
        return "order and receipt client_order_id differ"
    if not receipt.get("signature"):
        return "receipt has no signature"
    return None


def candidate_sources() -> list[Path]:
    """Where PREDICTED.json may live, most specific first.

    In the grader the repository is mounted at /bot. Locally the file sits
    beside this entrypoint. MAKEFUN_BOT_DIR overrides both for testing.
    """
    here = Path(__file__).resolve().parent
    override = os.environ.get("MAKEFUN_BOT_DIR", "").strip()
    roots = [Path(override)] if override else []
    roots.extend([Path("/bot"), here, Path.cwd()])
    seen: list[Path] = []
    for root in roots:
        candidate = root / "PREDICTED.json"
        if candidate not in seen:
            seen.append(candidate)
    return seen


def main() -> int:
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    source = next((p for p in candidate_sources() if p.is_file()), None)
    if source is None:
        print("PREDICTED.json not found beside the entrypoint", file=sys.stderr)
        return 1
    problem = validate_bind_file(source)
    if problem is not None:
        print(problem, file=sys.stderr)
        return 1
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, output_dir / "PREDICTED.json")
    except OSError as exc:
        print(f"could not copy PREDICTED.json to {output_dir}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
