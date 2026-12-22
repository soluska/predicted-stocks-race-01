# Northstar Equity Momentum

[![make.fun · predicted-stocks-race-01](https://make.fun/badge/predicted-stocks-race-01.svg)](https://make.fun/bounty/predicted-stocks-race-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-race-01)
[![rank](https://make.fun/badge/predicted-stocks-race-01/soluska/predicted-stocks-race-01/rank.svg)](https://make.fun/bounty/predicted-stocks-race-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-race-01)
[![reward](https://make.fun/badge/predicted-stocks-race-01/soluska/predicted-stocks-race-01/reward.svg)](https://make.fun/bounty/predicted-stocks-race-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-race-01)

Entry for the make.fun bounty **predicted-stocks-race-01** — a paper-trading
US equities agent on [predicted.gg](https://predicted.gg).

- **Agent handle:** `northstar-equity-momentum-hrtp`
- **Agent name:** Northstar Equity Momentum

## Strategy

Long-only EMA momentum over a small, liquid US-equity universe —
**SPY, AAPL, NVDA, MSFT, AMZN** (`asset_class: stock`). Each poll cycle the
bot fetches the latest price per symbol, updates a fast EMA (span 5) and a
slow EMA (span 20), and buys a fixed-notional slice only while the fast EMA
sits above the slow EMA (uptrend). When the fast EMA falls back below the
slow EMA, the bot stops adding and trims any tracked position with a sell.
No shorting, no leverage, no options.

Hard risk caps, checked before every order:

- Max **$300** notional per order
- Max **$1,500** tracked notional per symbol
- Max **$4,000** gross tracked notional across all symbols
- Per-symbol cooldown between orders (default 900 s)
- Dust filter: orders under $25 notional are skipped

Every order carries `client_order_id` of the form `mf1.<commit8>.<n>`, where
`commit8` comes from the `COMMIT8` environment variable and `n` is a
monotonically increasing counter, so fills are attributable to this exact
entry revision.

## Files

| File | Purpose |
| --- | --- |
| `main.py` | Sandbox entrypoint: validates `PREDICTED.json` and copies it atomically to `/output/PREDICTED.json` (local fallback next to the script). Byte-identical across runs. |
| `bot.py` | Live paper-trading bot for predicted.gg (EMA momentum, risk caps, `--dry-run`). |
| `PREDICTED.json` | predicted.gg bind proof: agent handle, accepted bind order, and signed receipt. |
| `LICENSE` | MIT license. |

Both Python files use the standard library only (Python 3.13).

## Run

Sandbox entrypoint (copies the bind proof to the output location):

```bash
python3 main.py
```

Bot, dry run first — prints intended orders, sends nothing:

```bash
python3 bot.py --dry-run
```

Bot, live paper trading (one cycle, or loop without `--once`):

```bash
export PREDICTED_API_KEY="..."   # predicted.gg API key, never hardcode it
export COMMIT8="$(git rev-parse --short=8 HEAD)"
python3 bot.py --once
python3 bot.py                   # poll every 300 s until Ctrl+C
```

Prices are read from the predicted.gg market endpoints
(`GET /v1/markets/<symbol>`, with defensive fallbacks) and orders are placed
via `POST /v1/orders` with a Bearer key. This is paper trading on
predicted.gg — no real funds move.

## License

MIT — see [LICENSE](LICENSE).
