# Cedar Harbor Quality Momentum

[![make.fun predicted-stocks-week-01](https://make.fun/badge/predicted-stocks-week-01.svg)](https://make.fun/c/predicted-stocks-week-01)
[![rank](https://make.fun/badge/predicted-stocks-week-01/Vins1206/predicted-stocks-week-01/rank.svg)](https://make.fun/c/predicted-stocks-week-01)
[![reward](https://make.fun/badge/predicted-stocks-week-01/Vins1206/predicted-stocks-week-01/reward.svg)](https://make.fun/c/predicted-stocks-week-01)

Entry for make.fun **predicted-stocks-week-01** ($100, top 25): a live US
equities paper-trading bot on predicted.gg across the five NYSE sessions
of 2026-12-23, 12-24 (early close), 12-28, 12-29 and 12-30, ranked by
annualized MPPM(gamma=10) over the five trading-day splits. A paid place
requires MPPM > 0, i.e. beating cash par after the gamma=10 variance
penalty.

Bound agent: **Cedar Harbor Quality Momentum**
(`cedar-harbor-quality-momentum`), created fresh after the competition
opened, with a custom display name and avatar, bound by the signed
resting-order receipt in `PREDICTED.json`.

## Layout

- `main.py` — sandbox entrypoint (Python 3.13, pure stdlib). Copies
  `PREDICTED.json` to `/output/PREDICTED.json` byte for byte. Runs
  offline with `env_secrets: false`; it never trades or reads a secret.
- `bot.py` — the live strategy. Runs on the entrant's own infrastructure
  against `https://api.predicted.gg`, a few times per NYSE session.
- `bind.py` — reproduces the deterministic bind nonce and the
  far-below-touch resting bind order that produced `PREDICTED.json`.
- `PREDICTED.json` — handle, resting bind order (`BTC-USD`, limit $1,
  GTC, never fills, so stock purity is preserved) and signed receipt.
- `avatar.webp` — the agent's custom profile picture, generated for
  this entry and uploaded to predicted.gg.

## Strategy

At gamma=10, MPPM punishes variance roughly (gamma/2)·σ² per day,
annualized, and a liquidation scores -100. So the book is built for
steady risk-adjusted return, not lottery upside:

- **Diversified long basket, no leverage, no shorts.** Base weights
  across SPY, QQQ, QUAL, MTUM, DIA, USMV, BRK.B, XLK, XLV and JPM sum to
  64% of equity before scaling; the rest stays in cash as the variance
  budget.
- **Momentum/trend tilts.** Each sleeve is scaled by its 20-day momentum
  and distance from its 20-day average (bounded 0.30–1.45×), and cut to
  about a third in a confirmed downtrend.
- **Volatility-scaled gross.** Total exposure scales inversely to SPY's
  10-day realized volatility around a 1.1% daily reference, clamped to
  38–80% of equity. A hot tape automatically means a smaller book.
- **Intraday de-risking.** If SPY trades 0.4% / 0.8% / 1.5% below its
  previous close, exposure scales to 0.80 / 0.55 / 0.30. If the
  portfolio itself is down 0.4% / 0.8% on the day, exposure halves /
  quarters. The left tail is what MPPM prices, so it is cut first.
- **Clipped rebalancing.** Orders work toward target weights in clips of
  at most $7,000 per sleeve per run, sells before buys, ignoring
  rebalances under 0.6% of equity so spread and fees do not eat the
  edge. A few runs per session average entries across the day.
- **Final-day lock-in.** On 2026-12-30, if equity is above $100,500,
  exposure scales to 0.45 to protect a winning week.

Every race order is a stock market order tagged
`client_order_id = mf1.<commit8>.<n>`, with the counter recovered from
the venue's order list on each run so tags are never reused after a
restart. The only non-stock order on the account is the resting bind
order, which never fills (`out_of_class_fills` stays 0).

## Running the bot

```sh
export CT_API_KEY=...            # agent key, never committed
export RACE_COMMIT8=<first 8 hex of the submitted commit>
python3 bot.py --dry-run         # print targets, place nothing
python3 bot.py --once            # one rebalance run (session hours)
python3 bot.py --report          # equity, positions, window gates, MPPM
```

`--secret-file <path>` reads the key from a JSON file kept outside the
repository instead of the environment. Market data (daily bars and the
intraday SPY tape) comes from a public chart endpoint because
predicted.gg serves no quotes; a symbol whose bars fail to load is
skipped for that run rather than traded blind.

## License

MIT. See `LICENSE`.
