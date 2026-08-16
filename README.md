# Norgate 美股策略研究系統

這是一套以 Norgate Data US Stocks Platinum 為資料源的日線策略研究系統。目標是從美股歷史資料中找出「值得繼續模擬」的策略，而不是把一次漂亮回測誤當成自動提款機。

目前版本會產生研究排名、holdout 結果、資金曲線與下一交易時段的模擬目標倉位；**沒有接券商、沒有讀取券商密鑰、也不會送出 paper 或真實訂單**。

## 快速開始（Windows）

先讓 Norgate Data Updater 完成 Update 並保持執行，再於本資料夾開 PowerShell：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\run_lab.cmd doctor
.\run_lab.cmd demo
.\run_lab.cmd research
```

輸出會放在 `artifacts/research_時間戳/`：

- `report.md`：中文結論與 holdout 摘要
- `leaderboard.csv`：所有候選的滾動驗證排名
- `fold_metrics.csv`：各驗證窗績效
- `selected_strategy.json`：入選參數、狀態與執行邊界
- `equity_curve.csv`：策略與 SPY benchmark 資金曲線
- `latest_targets.csv`：診斷用 BUY/SELL/HOLD 模擬目標，每列均為 `order_authorized=false`
- `run_manifest.json`：資料區間、設定與防止未來函數的稽核資訊

只想先驗證少量真實資料時：

```powershell
.\run_lab.cmd research --max-symbols 50
```

注意：`--max-symbols` 依股票代號截取，只適合連線與效能測試，不能拿來下策略結論。正式研究應使用完整歷史股票池。

## 系統流程

```text
Norgate Updater
  -> S&P 500 Current & Past（含退市股）
  -> 每日歷史指數成分 + 總報酬調整價 + 未調整價/成交量
  -> 價格與流動性篩選
  -> 候選策略網格
  -> 下一交易時段執行 + 佣金/滑價
  -> 多個滾動驗證窗排名
  -> 最後兩個日曆年度 holdout
  -> 研究報告 + 未授權模擬目標
```

## 第一版搜尋空間

- 中期動能：63/126/252 日，並測試略過最近 21 日
- 低波動：63/126 日實現波動度
- 短期反轉：5/10/20 日
- 持股數：10/20/40
- 趨勢濾網：價格在 100/200 日均線之上
- 再平衡：每週或每月
- 風控：15% 目標波動、單股上限 10%、25% 回撤降曝險
- 成本：預設佣金 1 bps + 滑價 4 bps，按雙邊週轉扣除
- 晉級門檻：滾動窗穩健性、最大回撤，以及 holdout Sharpe 不低於 SPY

設定集中在 `config/research.toml`。請依實際券商的佣金、滑價、資金規模調整，否則結果沒有交易可行性。

## 研究誠信與限制

1. 預設使用 `S&P 500 Current & Past`，再以每一天的歷史成分狀態決定可交易股票，避免只用今天成分股造成倖存者偏誤。
2. 訊號在收盤後形成，權重延遲到下一市場交易時段才承擔報酬，避免同一根 K 線偷看收盤價又用該收盤價成交。
3. Norgate 的 `fundamental()` 是目前基本面，不是 point-in-time 歷史基本面，因此第一版明確不把它放進歷史選股。
4. 所有候選在最後兩個日曆年度之前完成選擇；holdout 只用來評估入選者。反覆看 holdout 後調參會污染它。
5. `PROMISING_RESEARCH_ONLY` 不是 paper 或實盤核准；至少還需要獨立 paper trading、容量/市場衝擊分析、券商成交規則與人工 kill switch。
6. `REJECTED` 時不得依 `latest_targets.csv` 交易；該檔只供診斷。
7. 合成資料只驗證程式流程，任何合成資料績效都不是投資證據。

## 為何先從 S&P 500 開始

Platinum 也可研究 Russell 3000 Current & Past。第一階段先用流動性較高的 S&P 500，可降低小型股滑價與資料異常對結論的影響。系統穩定後，可把 `watchlist` 和 `index_name` 改為 `Russell 3000 Current & Past` / `Russell 3000`，並提高成本與容量檢查標準。

## 測試

```powershell
$env:PYTHONPATH = "$PWD\src"
python -m unittest discover -s tests -v
```

本專案只快取你本機已授權的 Norgate 資料到 `data/cache/`；該資料夾與所有研究輸出已由 `.gitignore` 排除，不應上傳或分享原始資料。

## V2：凍結舊 holdout 後的前瞻研究

V1 的 2025–2026 holdout 已經看過，不能再拿來調參。V2 以 `config/v2.toml` 與 `research/v2_preregistration.json` 固定 12 個低週轉候選，選擇資料強制截止於 2024-12-31：

```powershell
.\run_lab.cmd research-v2
```

若所有開發期門檻通過，系統只會封存一個 `FORWARD_OBSERVATION_CANDIDATE`。2026-08-17 之後可記錄前瞻觀測；仍不送出 paper 或真實訂單：

```powershell
.\run_lab.cmd forward-v2
```

詳細邊界與研究依據見 [`docs/V2_PROTOCOL.md`](docs/V2_PROTOCOL.md)。

## AI development anti-spin loop

The repository has a deterministic control plane for future AI development work.
It validates the authority-locked Program Goal, compares work with
`STOP_OR_SCHEDULE`, records tamper-evident evidence and stops repeated work.

Run the stable verification entry points from PowerShell:

```powershell
.\scripts\verify-focused.ps1
.\scripts\verify-required.ps1
```

Inspect the current authority and ledger without modifying research data:

```powershell
.\run_lab.cmd anti-spin authority
.\run_lab.cmd anti-spin status
```

Read `AGENTS.md` and `docs/ai/CURRENT_STATE.md` before editing. A passing
verifier yields at most `READY_FOR_REVIEW`; it never merges, pushes, deploys,
retunes a rejected strategy or authorizes an order.
