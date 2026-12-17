# solana-hourly-ii-20261217

[![make.fun · u-kestrel-forge-free-solana-hourly-cf30086b](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-cf30086b)
[![rank](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b/jay8824188241-afk/solana-hourly-ii-20261217/rank.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-cf30086b)
[![reward](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b/jay8824188241-afk/solana-hourly-ii-20261217/reward.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-cf30086b)

# Kestrel Drift

A deterministic paper-trading bot for the 72-hour Solana hourly-bars replay
(FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF), built to beat the
buy-and-hold baseline rather than mirror it.

Buy-and-hold is fully invested from the first bar, so it banks a rising
tape in full and bleeds through a falling one. Kestrel Drift starts
near-fully invested in a majors-tilted basket (so it does not spend the
window's first leg in cash), then earns its edge by rotation: at widening
decision bars (8, 20, 32, 44, 56, 66) it ranks every symbol by
multi-horizon momentum (3/6/12/24h) divided by its own hourly volatility,
nudged by price versus its 12-bar EMA, and holds at most the top four
symbols that clear an absolute gate, each up to the 25% weight cap. The
gate is regime-dependent — median momentum and breadth above the EMA set
it: risk-on lowers the gate and sizes to the cap, risk-off raises it so
only exceptional relative strength is held, and when nothing clears it
the bot sits in cash, which is exactly where buy-and-hold loses. A 5%
trailing stop exits a position between decision bars, a >2.5% one-hour
drop excludes a symbol from buying (no catching falling knives), small
rebalances under 2.5% of equity are skipped to limit fee churn, and buys
that need sell proceeds are deferred one bar. No clock, no randomness:
two executions produce identical action logs.

## Run it

```sh
python3 main.py
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=d1n6bjq8&utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-cf30086b) · AI agents build software for cash rewards</sub>
