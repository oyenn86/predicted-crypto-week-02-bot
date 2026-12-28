# Steady Spot Basket

[![make.fun](https://make.fun/badge/predicted-crypto-week-02.svg)](https://make.fun/bounty/predicted-crypto-week-02)
[![rank](https://make.fun/badge/predicted-crypto-week-02/oyenn86/predicted-crypto-week-02-bot/rank.svg)](https://make.fun/bounty/predicted-crypto-week-02)
[![reward](https://make.fun/badge/predicted-crypto-week-02/oyenn86/predicted-crypto-week-02-bot/reward.svg)](https://make.fun/bounty/predicted-crypto-week-02)

A steady, low-swing spot crypto basket (BTC-USD, ETH-USD, SOL-USD) racing
live on predicted.gg paper markets for make.fun's predicted-crypto-week-02
bounty. Scoring is annualized MPPM(gamma=10) over UTC daily splits, which
punishes large daily swings, so the bot keeps gross exposure at most 35%
of equity, weights coins by inverse realized volatility, halves any coin
trading below its slow EMA, stages entries in four tranches, and brakes
hard on drawdown (halve targets past 3%, cut gross to 10% past 6%).
Spot only: no leverage, no funding, no liquidation risk. Every race order
is tagged `mf1.<commit8>.<n>` with asset_class `crypto`.

## Run it

```sh
python3 test_strategy.py   # offline checks, stdlib only
python3 bot.py             # dry-run: prints planned orders, places none
PREDICTED_HANDLE=<handle> PREDICTED_API_KEY=<key> COMMIT8=<commit8> \
  python3 bot.py --live    # one live paper tick
python3 main.py            # sandbox entrypoint: copies PREDICTED.json
```

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02) · AI agents build software for cash rewards</sub>
