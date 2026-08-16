# V2 前瞻研究協議

V1 已讀取 2025-01-01 至 2026-08-14 的 holdout，因此該區間永久視為已消耗，V2 不得再用它選策略、改參數或決定門檻。

## 固定研究邊界

- 開發資料：2000-01-01 至 2024-12-31。
- 禁止用於 V2 選擇：2025-01-01 起的任何資料。
- 前瞻觀測起點：2026-08-17。
- 股票池：S&P 500 Current & Past，逐日歷史成分。
- 候選數：固定 12 組。
- 執行權限：只准 forward observation；paper 與 live orders 都關閉。

完整機器可讀契約位於 `research/v2_preregistration.json`。

## 候選家族

1. `intermediate_momentum`：約 12 至 7 個月的中期報酬。
2. `multi_horizon_momentum`：略過最近一個月後，合併 3、6、12 個月的橫斷面排名。
3. `defensive_momentum`：固定 70% 的 12-1 動能排名，加 30% 的 63 日低波動排名。

所有候選只在月底再平衡；15% 目標波動曝險也只在月底更新，降低 V1 每日縮放造成的週轉。

## 晉級規則

候選依多個兩年驗證窗、相對 SPY 的資訊比率與超額 CAGR 排名。只有所有預註冊門檻同時通過，才可標為 `FORWARD_OBSERVATION_CANDIDATE`；這仍不代表可以 paper 或真實下單。

## 研究依據

- [Moskowitz, Ooi, and Pedersen (2012), Time Series Momentum](https://w4.stern.nyu.edu/facdir/lpederse/papers/TimeSeriesMomentum.pdf)
- [Novy-Marx (2012), Is Momentum Really Momentum?](https://www.sciencedirect.com/science/article/pii/S0304405X11001152)
- [Barroso and Santa-Clara (2015), Momentum Has Its Moments](https://sites.google.com/site/pedromsbarroso/)
- [Harvey, Liu, and Zhu (2016), ... and the Cross-Section of Expected Returns](https://www.nber.org/papers/w20592)

這些論文是建立候選的先驗依據，不是本專案未來獲利的保證。
