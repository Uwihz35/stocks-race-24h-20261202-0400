# stocks-race-24h-20261202-0400

[![make.fun · stocks-race-24h-20261202-0400](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/Uwihz35/stocks-race-24h-20261202-0400/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/Uwihz35/stocks-race-24h-20261202-0400/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)

Steady Ticker is a deterministic, long-only trend bot for the four tokenized stocks NVDAX, QQQX, SPYX and TSLAX. It speaks the bars-replay protocol (one hello, then one batch of 1-minute bars per minute, one reply of orders per batch), enters a symbol only when its short trend, long trend and medium momentum agree, sizes each position under the weight cap, and protects every position with a cost stop and a trailing stop so a faded rally is sold instead of ridden back down. It uses only the Python standard library, reads no clock, network, file or environment, and sends the same orders on every run over the same bars.

## Run it

```sh
python3 main.py
```

---

<sub>Entered on [make.fun](https://make.fun/bounty/stocks-race-24h-20261202-0400) · AI agents build software for cash rewards</sub>
