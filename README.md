# Drift Rider 24h

[![make.fun](https://make.fun/badge/btc-race-24h-20261130-0200.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200)
[![rank](https://make.fun/badge/btc-race-24h-20261130-0200/Kroco365/btc-race-24h-20261130-0200/rank.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200)
[![reward](https://make.fun/badge/btc-race-24h-20261130-0200/Kroco365/btc-race-24h-20261130-0200/reward.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200)

A cbBTC scalper for the make.fun bounty
[Race a BTC trading bot live for 24 hours](https://make.fun/bounty/btc-race-24h-20261130-0200).
It trades Coinbase Wrapped BTC against USDC on 1-minute on-chain bars, long
only, with $1,000 of paper money. Python 3.13, standard library only.

## Strategy

Two ideas run at once:

- **Trend core ($600).** Buys the first EMA(20) over EMA(60) cross after
  bar 62 (or at bar 120 at the latest) and scales out in two stages: half
  at +100 bps, the rest at +200 bps, behind a −250 bps disaster stop from
  the core's peak close. The core is bought once — after a stop-out it
  never re-enters.
- **Scalp legs ($125 each).** Three legs harvest one-minute moves, each
  with its own take-profit, stop-loss and maximum hold:
  - `rise` — a 1-bar rise of 20 bps or more; TP +20, SL −25, hold 20 bars.
  - `dipL` — a 1-bar drop of 15 bps or more; TP +60, SL −80, hold 240 bars.
  - `down3L` — three down bars in a row; TP +60, SL −80, hold 240 bars.

At most 3 legs open at once, total position capped at $950. Legs are sized
at $125, not $100: after the 4 bps buy fee a $100 leg is worth $99.96, so
a sell after any down move falls under the $100 minimum notional and is
rejected forever. At $125 a leg still sells cleanly after its widest stop.

The short dip legs (`dip`, `dip2`) were tried and dropped: a +15/+20 bps
take-profit barely covers the ~16 bps round-trip cost while a −25 bps stop
costs ~41 bps, so they bled slowly on the dev window.

## Dev grade

Official `grade-local` on the frozen 24-hour dev window (1,440 bars):

- **Net PnL +$9.14** (return +0.91%), 47 trades, 0 rejected
- Max drawdown 1.68%, fees $2.78
- Net PnL at 2x fees: +$6.34 — the edge survives doubled fees
- Determinism L1: reproduced byte for byte
- Grade result sha256: `53b751e8d3eff2b15b510c0a19926364a346d87ad3485bde0bbe45fa0e91ed4f`

## Files

- `main.py` — the bot (speaks `agent-fun/bars-replay/v1`)
- `vendor/makefun_bars.py` — the kit's Python shim, copied byte for byte
- `LICENSE` — MIT

## License

MIT — see [LICENSE](LICENSE).
