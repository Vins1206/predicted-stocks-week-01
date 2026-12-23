# AGENT.md — predicted-stocks-week-01 entry

Cedar Harbor Quality Momentum (`cedar-harbor-quality-momentum`), a fresh
predicted.gg agent created after the 2026-12-23T04:13:00Z opening and
bound by the signed receipt in `PREDICTED.json`.

## Rules that must not break

- The sandbox entrypoint is `main.py` (Python 3.13, pure stdlib). It
  only copies `PREDICTED.json` to `/output/PREDICTED.json`. The grader
  runs with `env_secrets: false` and no network.
- Never commit an API key or secret. The live bot reads its key from
  `CT_API_KEY` or a `--secret-file` outside the repository.
- Every live race order is `asset_class: "stock"`, market, day TIF,
  tagged `client_order_id = mf1.<commit8>.<n>` where `<commit8>` is the
  first 8 hex characters of the submitted commit. Do not add commits
  after trading starts, or earlier tags stop matching the entry.
- Stock fills only. The single crypto order is the resting $1 BTC-USD
  bind order; it must never fill and must not be cancelled or replaced.
- Keep the custom display name and avatar set through the deadline
  (2026-12-30T22:13:00Z). Removing the avatar fails intake review.
- Gates at the deadline reading: `pre_window_fills == 0`,
  `out_of_class_fills == 0`, `window_fills >= 10`,
  `tagged_orders / orders_accepted >= 0.80`, paid places need
  MPPM(gamma=10) > 0.

## Operating the bot

Run `python3 bot.py --once` a few times per NYSE session (2026-12-23,
12-24 early close 13:00 ET, 12-28, 12-29, 12-30) with `RACE_COMMIT8`
set to the submitted commit's first 8 hex characters. Use
`python3 bot.py --report` after each session to check fills, tag share,
equity and the running MPPM. The strategy (diversified quality/momentum
basket, volatility-scaled gross, intraday de-risking, clipped
rebalancing) is documented in `README.md` and `bot.py`.
