# AI 開發防空轉閉環建置建議

> 適用對象：Codex、Claude Code、Gemini CLI、IDE Agent、自建 Agent，以及導入 AI 開發流程的新專案與既有專案。
> 目的：避免 Agent 反覆思考、修改與測試卻沒有實質進展，也避免已完成子目標持續被包裝成更多相鄰工作；讓每一輪工作都能縮小有限總目標的未完成缺口。

## 1. 決策摘要

建議採用：

**確定性 Controller + 唯讀 Explore/Planner Agent + 受限 Code/Executor Agent + 非 LLM Verifier + 人類合併閘門。**

兩個 Agent 的角色分離有價值，但不能單獨解決空轉。真正負責防空轉的必須是模型外部的 Controller，因為 Program Goal authority、重試次數、狀態轉移、命令逾時、變更範圍、完成條件、子目標退役、停止選擇與下一目標准入，不能交給正在執行任務的模型自行決定。

| 元件 | 權限 | 單一責任 | 禁止事項 |
| --- | --- | --- | --- |
| Controller | 狀態與調度；不自行寫業務碼 | 驗證 authority lock 與契約、派發單一步驟、執行驗證、偵測三層空轉、排程/停止、退役成果、保存證據 | 不接受 Agent 自稱完成；不無限重試；不接受自創 parent goal；不讓已終止成果自動延伸 |
| Explore/Planner | 唯讀 | 探索專案、讀取 externally authorized Program Goal、從未完成缺口提出有界成果、拆解步驟 | 不修改檔案；不建立、替換或放寬 Program Goal；不從已完成成果發明相鄰工作 |
| Code/Executor | 指定路徑讀寫 | 一次只執行一個已核准步驟 | 不擴張範圍；不更改完成條件；不自行合併 |
| Verifier | 執行預先核准命令 | 產生可重現的 Step Progress、Goal Progress 與終局證據 | 不靠自然語言判斷；不讓 Executor 降低測試門檻 |
| Human/Reviewer | 核准高風險行為與最終合併 | 判斷業務正確性、架構合理性與風險 | 不把測試綠燈直接等同總目標達成 |

小型、低風險任務可由同一 Agent 依序切換唯讀規劃與受限執行階段；中大型、跨模組或高風險任務才使用兩個獨立 Agent。無論幾個 Agent，都必須服從同一個 Controller、同一份任務契約與同一套驗證閘門。

核心規則只有一句：

> **Parent Goal 必須有外部權威且不可由 Agent 改寫；完成就退役，重開要新證據；下一個成果必須勝過停止並縮小原總目標缺口，否則停止或排程。**

## 2. 系統成功與空轉的定義

### 2.1 成功不是流程跑完

只有同時滿足下列條件，Program Goal 才可標示為 `DONE`：

1. 使用者要求的可觀察結果已出現，而不只是程式碼有改動。
2. 每一條驗收條件都有對應、可重現且屬於本次執行的證據。
3. 聚焦測試、相關回歸測試及必要的真實 runner 或業務情境均通過。
4. 驗證確實執行預期案例，不是零測試、空報告、舊產物或快取造成的假成功。
5. 最終 diff 沒有超出核准範圍，沒有弱化測試、安全控制或完成條件。
6. 已退役 Outcome 不再接受完成後追加步驟。
7. 尚未處理的風險、限制與人工操作已明列。
8. 高風險任務已經人工審查；預設只到 `READY_FOR_REVIEW`，不自動合併。

### 2.2 同時防止失敗空轉與成功空轉

- **失敗空轉（failure-side spin）**：相同錯誤、無 diff、驗證震盪或逾時反覆發生，沒有新的可區分假設或證據。
- **成功空轉（success-side spin）**：每一步都有新 artifact 或測試通過，但沒有任何 Program Goal 驗收條件由未滿足變成滿足、沒有解除真實 blocker，也沒有新增可觀察能力。常見形式是替已完成成果持續增加欄位、格式、摘要、UI、preflight、validator、review chain 或同義報告。

`artifact_delta` 只能證明有活動，不能單獨證明方向正確。Controller 必須同時要求 `goal_gap_delta`；連續步驟只有 Step Progress 而沒有 Goal Progress 時，應標記 `SUCCESS_SPIN_DETECTED` 並停止局部精進。

`NO_PROGRESS` 與 `SUCCESS_SPIN_DETECTED` 不同：

- `NO_PROGRESS`：連步驟層的 artifact/evidence/error/decision delta 都不存在。
- `SUCCESS_SPIN_DETECTED`：步驟有產物或被接受，但總目標缺口沒有縮小。

### 2.3 合法結果、停止與終止狀態

- `STEP_ACCEPTED`：Atomic Step 的局部技術驗證通過；不是 Program Goal 成果。
- `MAINTENANCE_VERIFIED`：非阻塞 test、lint、文件、memory 或 refactor 維護通過；只能算 Step Progress。
- `READY_FOR_REVIEW`：authority-locked Program criterion 已被真實 runner、consumer 或 user flow 證明滿足，等待人工審查或合併。Maintenance-only 工作不得輸出此狀態。
- `DONE`：所有 authority-locked 驗收條件已有真實證據。
- `NEEDS_INPUT`：缺少只有使用者能決定的業務條件、權限或資料。
- `SCHEDULED_EXTERNAL`：唯一剩餘條件是明確 `not_before` 時間；清空 `active_outcome_id`、禁止輪詢與臨時派工，只保留一次性 trigger。
- `BLOCKED`：存在非時間型、具體、可重現且已記錄的外部阻礙。
- `STOPPED_NO_ADMISSIBLE_OUTCOME`：沒有候選明顯優於 `STOP_OR_SCHEDULE`。
- `PROGRAM_SPIN_DETECTED`：即使 Outcome fingerprint 不同，連續 Outcome 仍未改變原 Program criterion。
- `FAILED_BUDGET`：已用完核准的嘗試或時間預算。
- `REJECTED_UNSAFE`：要求超出權限或違反安全界線。

`BLOCKED` 必須包含已執行命令、實際錯誤、已排除原因及解除條件；不能只寫「環境有問題」。`BLOCKED` 或 `SCHEDULED_EXTERNAL` 期間的其他工作，只能來自使用者優先級或 authority lock 之前就存在的 Program backlog；Planner 不得因「反正正在等」而臨時發明 maintenance。

## 3. 四層目標模型

| 層級 | 用途 | 完成判斷 | 是否可直接成為 Controller active goal |
| --- | --- | --- | --- |
| Mission | 長期方向與價值主張 | 不以單輪完成，只能由有限 Program Goal 推進 | 否 |
| Program Goal | 本階段有限總成果 | 所有 acceptance criteria 有真實證據，或被合法終止 | 僅作父層 |
| Active Outcome | 一次可交付的能力、資料或決策增量 | Done When 通過、被有效證偽、只剩外部阻塞或預算耗盡 | 是；同時只能有一個 |
| Atomic Step | 服務 Active Outcome 的最小變更或診斷 | Verifier 接受或拒絕，並更新 Step/Goal Progress | 是；一次一個 |

Mission 不能直接餵給 Controller 長期執行，否則「持續改善可靠性」之類的方向會成為永遠無法完成的 active goal。Program Goal 必須有限且可驗收；Active Outcome 必須具有清楚的能力差異、`done_when`、`retire_when`、`non_goals` 與預算。

### 3.1 Parent Goal Authority Lock

Program Goal 只能來自下列外部權威之一：

1. 使用者在目前任務中明確要求或核准的成果與驗收條件。
2. Repository 的 authoritative current state 或事先存在、具優先級的 Program backlog。
3. 經人類/Host 明確核准且可追溯的外部 policy 或工作項目。

Planner 可以把模糊需求整理成 **draft**，但不能讓 draft 進入執行。執行中的每份契約必須引用 `program_goal_id`、`authority_source_type`、不可含糊的 `authority_source_ref`、authority version，以及對 canonical `id + outcome + acceptance_criteria + non_goals + priority/backlog reference` 計算的 `immutable_hash`。

Controller 必須重新讀取 authority source 並驗證 hash。Planner、Executor、Verifier 與單次 task contract 都不得建立、替換、擴寫、放寬或重新命名 Program Goal。若確需修改，必須取得新的外部 authority event、建立新版本並保留舊 hash；不能在原契約就地改寫。

若新契約只是另造 parent goal，讓 test、lint、文件、memory、refactor、資料蒐集或其他 maintenance 看似產生 Goal Progress，Controller 必須拒絕：

- `PARENT_GOAL_LAUNDERING`：用新 parent goal 洗白本來不貢獻原 criterion 的工作。
- `PROGRAM_GOAL_AUTHORITY_MISMATCH`：ID、authority source、version 或 immutable hash 不一致。

### 3.2 Active Outcome 的合法終止與排程狀態

| 狀態 | 使用時機 | Controller 後續動作 |
| --- | --- | --- |
| `RETIRED_SUCCESS` | Done When 全部通過，且真實 runner 或業務情境證明能力可用 | 鎖定契約；從 Program Goal 剩餘缺口選下一個 Outcome |
| `RETIRED_FALSIFIED` | 假設或候選被有效證據否證 | 保存負結果；禁止以相同資料、假設或名稱重包裝 |
| `SCHEDULED_EXTERNAL` | 只剩明確 `not_before` 時間窗 | 清空 active Outcome、釋放 Agent、禁止輪詢；時間到由 one-shot trigger 重新進入准入檢查 |
| `BLOCKED_EXTERNAL` | 只剩 secrets、外部權限、付費或不可逆操作 | 記錄解除條件並停止；其他 Outcome 只能取自使用者優先級或既有 Program backlog |
| `FAILED_BUDGET` | 步驟或時間預算耗盡，仍無 goal-gap delta | 停止局部精進；回到 Program Goal 重規劃 |
| `REJECTED_NO_CONTRIBUTION` | 候選無法映射到未完成條件，也沒有真實失敗證據 | 不啟動；禁止用治理、報表或美化替代成果 |

終止狀態是不可自動延伸的邊界。Active Outcome 一旦終止：

- `max_post_completion_steps` 必須為 `0`。
- Controller 鎖定契約，不接受追加 step 或 scope。
- Planner 只能從 Program Goal 的剩餘缺口提出新契約。
- 若要重開，必須出現新的可重現 defect、新資料或資料窗、新下游 consumer，或使用者明確提出新的預期差異。
- `SCHEDULED_EXTERNAL` 不算 active work；時間到以前 `max_poll_attempts=0`，不得產生 wait-only artifact。

## 4. 核心閉環與換軌

```mermaid
flowchart TD
    A["外部 authority source"] --> L["鎖定 Program Goal ID / version / hash"]
    L --> B["從未完成 criterion 或既有 backlog 產生候選"]
    B --> C["候選集合永遠包含 STOP_OR_SCHEDULE"]
    C --> V{"Authority、貢獻、why-now、consumer、機會成本與停止比較"}
    V -- "拒絕" --> X["REJECTED_NO_CONTRIBUTION / REJECTED_BETTER_TO_STOP"]
    V -- "排程" --> S["SCHEDULED_EXTERNAL：清空 active、零輪詢、one-shot trigger"]
    V -- "接受" --> D["Controller 核准一個 Atomic Step"]
    D --> E["Executor 最小變更"]
    E --> F["Verifier 驗證 Step 與 Goal Progress"]
    F -- "可修正失敗且有新證據" --> D
    F -- "Outcome 尚未終止且有 goal-gap delta" --> D
    F -- "完成、證偽、外部阻塞或預算耗盡" --> R["鎖定契約並寫入 Outcome 終止狀態"]
    R --> P{"原 authority-locked criterion 有 delta"}
    P -- "連續兩個 Outcome 無" --> Q["PROGRAM_SPIN_DETECTED"]
    P -- "是或尚未達上限" --> G{"Program Goal 尚有未完成條件"}
    G -- "否" --> Z["Program Goal DONE / READY_FOR_REVIEW"]
    G -- "是" --> N{"有候選明顯優於 STOP_OR_SCHEDULE"}
    N -- "是" --> B
    N -- "否" --> J["STOP、SCHEDULE、BLOCKED 或 REPLAN；禁止找事做"]
```

### 4.1 執行與退役原則

- Controller 一次只派發一個 Atomic Step，不把整份大計畫一次交給 Executor。
- 每個步驟採取 `觀察 -> 假設 -> 最小變更 -> 驗證 -> 記錄`。
- 失敗是新證據，不是自動重試的理由；只有提出可區分的新假設後才允許下一次修改。
- Controller 只根據 diff、命令結果、測試報告、真實 runner 與 ledger 轉移狀態，不根據 Agent 的信心或敘述。
- Planner 不能以「尚有步驟」作為繼續條件；每個步驟必須指向一條尚未滿足的 Program Goal criterion。
- Active Outcome 一旦終止便立即退役。持續自主執行是切換到不同且能縮小總目標缺口的 Outcome，不是永久擴張同一 Outcome。
- 若重大新發現改變範圍、架構、資料格式或完成條件，必須回到 Program Goal 規劃閘門，不得由 Executor 就地擴張。
- Program Goal 的 ID、authority version、hash 與 acceptance criteria 在執行期間不可由 Agent 修改；修改需要新的外部 authority event。
- 時間依賴一律進入 `SCHEDULED_EXTERNAL` 並釋放 Agent；不得用 UTC polling、重複 preflight 或 maintenance 佔用等待時間。

### 4.2 下一個 Outcome 的准入閘門

`STOP_OR_SCHEDULE` 永遠是合法候選。新 Outcome 必須先證明為何現在執行明顯優於停止或排程，才能進入一般准入檢查。

候選必須同時滿足：

1. **Authority-bound Contributes to**：映射到原 authority-locked Program Goal 的一條尚未完成 criterion，不能引用 task contract 自創的 parent goal。
2. **Capability delta 或 Failure evidence 至少一項**：新增可觀察能力、資料覆蓋、下游 consumer、可執行決策；或修復已觀察、可重現且影響驗收的真實失敗。
3. **Bounded**：具有 `done_when`、`non_goals`、`retire_when` 與執行預算，完成後不能自由延伸。
4. **Why now / null-action comparison**：明列 `why_now`、`critical_path_delta`、`named_consumer`、`decision_enabled` 與 `opportunity_cost`；Controller 需用證據比較 `STOP_OR_SCHEDULE`。
5. **Priority provenance**：在等待或阻塞期間，必須引用使用者優先級或既有 `backlog_item_id`；Planner 臨時提出者不得啟動。

下列候選必須拒絕：

- 只服務已完成 criterion 或抽象 Mission。
- 只有格式、欄位、摘要、視覺美化或同義報告。
- 以「可能更完整」推測不存在的缺陷。
- 可以無限拆小，或完成後仍可自由延伸。
- 等待尚未到期的時間窗，卻只產生 wait-only artifact。
- `why_now`、`critical_path_delta`、`named_consumer`、`decision_enabled` 與 `opportunity_cost` 皆空，或只用抽象形容詞回答。
- 不縮短 critical path、不滿足既有 criterion、沒有已命名 consumer，也不修復實際阻塞的 maintenance。

若候選沒有證據證明優於停止，Controller 應拒絕 `REJECTED_BETTER_TO_STOP`。若沒有合法候選，必須完成 Program Goal、進入 `SCHEDULED_EXTERNAL`、回報具體 blocker 或重規劃；不得用文件、治理附件或 opportunistic maintenance 填補空白。

### 4.3 Goal Fingerprint：防止換名重開同一 Lane

Controller 應保存每個 Active Outcome 的 fingerprint：

- `user_behavior`：使用者或系統的可觀察行為會如何不同？
- `primary_artifact`：核心產物是否改變，而非只多摘要或視圖？
- `input_or_data_window`：是否增加有意義的來源、資料窗或覆蓋範圍？
- `downstream_consumer`：是否開始服務新的 runner、業務流程或產品消費者？
- `decision_enabled`：完成後能做出哪個以前不能做的決策？

名稱不同但核心欄位相同者仍屬同一 lane。除非有符合重開條件的新證據，否則不得重開。連續同 fingerprint Outcome 的預設上限為 2；第三個候選必須證明新的 capability、data 或 consumer delta。

Fingerprint 只能防止同 lane 重開，不能證明 Program 收斂。Controller 還必須跨 fingerprint 計算 `outcomes_without_program_criterion_delta`；達到 2 時即使候選名稱與 fingerprint 不同，也必須進入 `PROGRAM_SPIN_DETECTED`，停止整個 Program 的自動換軌。

## 5. 任務契約：先定義可完成且會退役的成果

Explore/Planner 應將自然語言需求轉成可執行契約。使用者不必預先知道檔案路徑或測試命令；這些通常應由 Planner 唯讀探索找出。只有業務成功條件或高風險授權無法推斷時，才向使用者詢問。

```yaml
task_id: LE-001
mission: 長期方向；不可直接作為 active goal
program_goal:
  id: PG-001
  authority:
    source_type: user_request | repo_authoritative_state | approved_external_policy
    source_ref: 可重新讀取的 request、repo state、backlog item 或 policy reference
    version: 1
    immutable_hash: sha256(canonical program goal authority fields)
    approved_at: 2026-08-13T00:00:00Z
  outcome: 本階段有限且可觀察的總成果
  non_goals: []
  priority_or_backlog_reference: 使用者優先級或 authority lock 前已存在的 backlog item
  acceptance_criteria:
    - id: AC-1
      condition: 可被證明為真或假的條件
      evidence: 對應的測試、runner、截圖、API 回應或報告
      state: unsatisfied
active_outcome:
  id: AO-001
  work_class: delivery | defect_repair | acquisition | maintenance
  priority_source: user | authorized_backlog | criterion_blocker
  backlog_item_id: null
  capability_delta: 本次交付後新增的可觀察能力
  contributes_to: AC-1
  why_now: 為何現在執行優於 STOP_OR_SCHEDULE
  critical_path_delta: 對原 Program Goal critical path 的具體縮短
  named_consumer: 實際使用產物的人、runner、服務或決策流程
  decision_enabled: 完成後可做出的終局決策
  opportunity_cost: 執行此 Outcome 而不停止、排程或做既有高優先工作所付出的成本
  done_when:
    - 聚焦測試通過
    - 真實 runner 或業務情境產生可重現結果
  non_goals: []
  retire_when:
    - all done_when evidence is accepted
    - hypothesis is validly falsified
    - only an external blocker remains
    - execution budget is exhausted
  reopen_only_if:
    - new reproducible defect
    - new data or data window
    - new downstream consumer
    - explicit user request with new expected delta
  goal_fingerprint:
    user_behavior: 此成果改變的可觀察行為
    primary_artifact: 核心產物
    input_or_data_window: 有意義的資料來源或覆蓋範圍
    downstream_consumer: 實際使用此成果的 consumer
    decision_enabled: 完成後新增的可執行決策
  scope:
    allowed_paths: []
    forbidden_paths: []
    allowed_operations: []
  constraints: []
  baseline:
    command: 變更前的重現或基準命令
    expected_result: 預期失敗或目前行為
  verification_ladder:
    - command: 聚焦驗證命令
      expected: 明確的成功訊號與測試數量
    - command: 真實 runner 或相關回歸命令
      expected: 可重現的業務或下游可用性證據
  risk_level: low | medium | high
  human_gates: []
  budget:
    max_executor_attempts_per_step: 3
    max_replans_per_step: 1
    command_timeout_seconds: 300
  rollback: 回復本 Outcome 變更的方法
time_dependency:
  not_before: null
  trigger_mode: none | one_shot
  active_wait_allowed: false
  max_poll_attempts: 0
acquisition:
  enabled: false
  named_consumer: null
  decision_after_capture: []
  max_capture_attempts: 0
  retire_after_capture: true
  repeat_campaign_allowed: false
anti_spin:
  max_post_completion_steps: 0
  max_steps_without_goal_gap_delta: 2
  require_new_evidence_to_reopen: true
  max_same_fingerprint_streak: 2
  max_outcomes_without_program_criterion_delta: 2
  max_outcomes_while_scheduled_external: 0
  reject_parent_goal_laundering: true
  require_null_action_comparison: true
  max_opportunistic_maintenance_outcomes_while_scheduled_external: 0
  max_maintenance_active_time_ratio: 0.15
```

### 5.1 契約進入執行前的硬閘門

下列問題全數能回答，才可進入 `EXECUTE`：

- 目標是否是可觀察結果，而非「持續優化」之類的活動描述？
- Program Goal 是否具有可重新讀取的外部 authority source、version 與 canonical immutable hash？
- Controller 是否已重新計算 hash，確認 Agent 沒有建立、替換、擴張或放寬 parent goal？
- Mission 是否已由外部權威轉成有限 Program Goal，而不是由 Planner 自創永續 active goal？
- Active Outcome 是否映射到原 authority-locked、尚未滿足的 criterion？
- 是否具有新的 capability delta 或真實 failure evidence？
- 是否完整回答 `why_now`、`critical_path_delta`、`named_consumer`、`decision_enabled` 與 `opportunity_cost`，並用證據勝過 `STOP_OR_SCHEDULE`？
- 等待/阻塞期間的新 Outcome 是否來自使用者優先級或 authority lock 前已存在的 backlog，而非臨時發明？
- Maintenance 是否正確分類為 Step Progress；若宣稱 Goal Progress，是否有可重現 defect 直接阻塞既有 criterion 的 required flow？
- 時間依賴是否設為 `SCHEDULED_EXTERNAL`、清空 active Outcome、零輪詢並只保留 one-shot trigger？
- Acquisition 是否已有 named consumer、capture 後的 terminal decision、attempt 上限與 retire 條件？
- 範圍、非目標與禁止操作是否清楚？
- 是否已取得變更前基線？
- 每個驗收條件是否有對應驗證證據？
- 第一個 Atomic Step 是否可獨立驗證與回復？
- 是否定義退役、重開條件、Goal Fingerprint 與防空轉預算？
- 候選是否與最近已退役 Outcome 實質不同，而非只換名稱或呈現方式？
- 是否保留使用者原有的未提交變更與外部狀態？

若寬泛需求能透過唯讀探索合理拆解，Planner 應主動完成拆解，不應機械式拒絕。若存在多個會明顯改變成果的業務方向，才使用 `NEEDS_INPUT`。

## 6. Atomic Step 規格

```yaml
step_id: S1
objective: 此步驟唯一要造成的行為或證據改變
contributes_to: AC-1
expected_goal_gap_delta: 此步驟預期縮小的總目標缺口
preconditions: []
target_paths: []
change_boundary: 允許改什麼，以及明確不改什麼
reuse_patterns: 應沿用的元件、命名與錯誤處理
hypothesis: 為何這個最小變更能改善目前證據
verification:
  command: 單一、可重現、非互動命令
  expected_signal: exit code、測試數量、關鍵斷言或產物條件
rollback: 如何只撤銷本步驟
```

「50 行以下」可作提醒，但不應是硬性品質標準。更可靠的原子性判斷是：單一意圖、服務當前 Outcome、可獨立驗證、可獨立回復、沒有順手重構。

## 7. 防空轉機制

### 7.1 Step Progress 與 Goal Progress 分開記帳

一次合法嘗試可產生下列 Step Progress：

- `artifact_delta`：核准範圍內出現與假設一致的程式碼、測試或設定差異。
- `evidence_delta`：新增可重現的測試、縮小的失敗案例、日誌或環境事實。
- `error_delta`：失敗簽章改變，代表問題前進到不同層次。
- `decision_delta`：用新證據排除一個假設，並記錄下一個可區分假設。

Goal Progress 必須至少包含一項：

- 一條 **authority-locked** Program Goal acceptance criterion 由未滿足變成滿足。
- 計算出的 `goal_gap_delta` 大於 0。
- 直接阻塞該 criterion 的可重現 defect 已解除，required verifier、runner 或 user flow 已通過。
- 該 criterion 要求的新可觀察 capability 經真實 runner、consumer 或業務情境驗證。

若沒有任何 Step Progress，該輪為 `NO_PROGRESS`。若有 Step Progress 卻連續沒有 Goal Progress，該 Outcome 為 `SUCCESS_SPIN_DETECTED`。只有 Goal Progress 能延長同一 Outcome 的執行。

### 7.2 Maintenance 分類與預算

Test、lint、文件、memory、refactor、報表、preflight 與 validator 預設都只是 Step Progress。只有同時符合下列條件，maintenance/defect repair 才能計入 Goal Progress：

1. 已有可重現的真實 defect，而非「可能更完整」的推測。
2. defect 直接阻塞原 authority-locked criterion 所要求的 verifier、runner 或 user flow。
3. 修復後以該 required flow 證明 criterion 的狀態改變。

聚焦路徑已通過時，無關 full-suite 的 stale assertion 只屬 baseline maintenance debt，不得被包裝為 Goal Progress。反之，若防止覆寫、部分輸出或資料毀損的 guard 是 required flow 的必要條件，且能明確映射到既有 criterion，則可歸類為 defect repair。

- `SCHEDULED_EXTERNAL` 期間 opportunistic maintenance Outcome 上限為 0。
- 一般執行期 maintenance active time ratio 預設硬上限為 15%；提高上限必須由同一 Program Goal authority 發布新版本。
- 若 Controller 無法可靠量測 active time，則不得准入 opportunistic maintenance。
- Maintenance 驗證通過只輸出 `MAINTENANCE_VERIFIED`；不能輸出 `READY_FOR_REVIEW`。

### 7.3 Acquisition 的 consumer 與退役契約

資料擷取、掃描或觀測工作只有在契約預先列出下列資訊時才可啟動：

- named consumer；
- capture 後會做出的 terminal decision；
- `max_capture_attempts`；
- capture 後立即 retire 的條件；
- 若要重開，所需的新資料窗、consumer 或使用者要求。

沒有 consumer 或 terminal decision 的資料工作必須拒絕，reason=`REJECTED_ORPHAN_DATA`。已完成 capture 不得因「資料還可以更多」而自動建立下一輪 campaign。

### 7.4 建議硬停止規則

Controller 預設應實作：

1. 沒有核准範圍內 diff，也沒有新診斷證據：立即停止該回合。
2. 相同正規化錯誤簽章連續出現 2 次，且沒有新假設或新證據：禁止再試，改為重新探索。
3. 同一檔案區塊在相鄰回合來回改寫或撤銷：判定震盪，進入 `REPLAN`。
4. 單一步驟最多 3 次 Executor 嘗試；達上限不得用不同措辭要求重試。
5. 單一步驟最多 1 次重新規劃；仍失敗則 `BLOCKED` 或 `FAILED_BUDGET`。
6. 每個命令都有逾時與輸出上限；逾時是失敗證據，不可無限等待。
7. 超出 `allowed_paths`、測試數量下降、驗證被弱化或安全控制被移除：回復本步驟並停止。
8. Outcome 終止後追加任何 step：拒絕，reason=`POST_COMPLETION_STEP`。
9. 相同 fingerprint 重開但沒有新證據：拒絕，reason=`REOPEN_WITHOUT_NEW_EVIDENCE`。
10. Step 未映射到尚未完成的 criterion：拒絕，reason=`NO_PROGRAM_CONTRIBUTION`。
11. 連續 2 個 accepted steps 沒有 `goal_gap_delta`：停止局部循環，state=`SUCCESS_SPIN_DETECTED`。
12. 連續同 fingerprint Outcome 最多 2 個；第三個必須證明新的 capability、data 或 consumer delta。
13. Program Goal authority ID、source、version 或 hash 不一致：拒絕，reason=`PROGRAM_GOAL_AUTHORITY_MISMATCH`。
14. Agent 自創或重新命名 parent goal 以承接 maintenance/acquisition：拒絕，reason=`PARENT_GOAL_LAUNDERING`。
15. `SCHEDULED_EXTERNAL` 尚未到期卻輪詢、派工或產生 wait-only artifact：拒絕；active Outcome 必須維持空值。
16. 時間等待或無直接 criterion blocker 時提出 maintenance：拒絕，reason=`REJECTED_OPPORTUNISTIC_MAINTENANCE`。
17. Acquisition 沒有 named consumer 或 terminal decision：拒絕，reason=`REJECTED_ORPHAN_DATA`。
18. 跨 fingerprint 連續 2 個 Outcome 都沒有原 Program criterion delta：停止 Program 自動換軌，state=`PROGRAM_SPIN_DETECTED`。
19. 沒有候選以證據勝過停止或排程：選擇 `STOP_OR_SCHEDULE`，必要時輸出 `STOPPED_NO_ADMISSIBLE_OUTCOME`。
20. 只有 maintenance evidence：最多 `MAINTENANCE_VERIFIED`，不得輸出 Program-level `READY_FOR_REVIEW`。

### 7.5 錯誤簽章

將失敗輸出正規化後再比較，避免時間戳、暫存路徑或隨機 ID 讓同一錯誤看似不同。簽章可包含命令、exit code、失敗測試名稱、例外類型、最上層相關 stack frame，以及移除時間戳、記憶體位址與 GUID 後的關鍵錯誤 hash。

### 7.6 進度帳本

每輪由 Controller 追加記錄，不讓 Agent 覆寫歷史：

```json
{
  "program_goal_id": "PG-001",
  "authority_source_type": "user_request",
  "authority_source_ref": "request:...",
  "authority_version": 1,
  "program_goal_immutable_hash": "...",
  "criterion_id": "AC-1",
  "active_outcome_id": "AO-001",
  "work_class": "delivery",
  "outcome_fingerprint": "...",
  "why_now": "...",
  "null_action_comparison": "candidate beats STOP_OR_SCHEDULE because ...",
  "named_consumer": "required runner",
  "decision_enabled": "accept or reject AC-1",
  "attempt": 2,
  "step_id": "S1",
  "hypothesis": "輸入驗證遺漏空字串",
  "changed_files": ["src/parser.ts"],
  "diff_hash": "...",
  "verification_command": "npm test -- parser",
  "exit_code": 1,
  "tests_collected": 8,
  "error_signature": "...",
  "step_progress": ["error_delta"],
  "goal_progress": [],
  "goal_gap_delta": 0,
  "maintenance_active_seconds": 0,
  "maintenance_active_time_ratio": 0.0,
  "outcomes_without_program_criterion_delta": 1,
  "not_before": null,
  "trigger_mode": "none",
  "active_outcome_cleared": false,
  "outcome_state": "SUCCESS_SPIN_DETECTED",
  "next_decision": "REPLAN_FROM_PROGRAM_GAP"
}
```

Ledger 是跨 Agent、跨會話與中斷恢復的真相來源；聊天紀錄不是。已退休 fingerprint 與 completion evidence 必須追加保存，不能被新契約覆寫。

## 8. 驗證階梯：避免假完成與測試過擬合

只看 `exit code == 0` 不足以證明成功。依風險逐層驗證：

1. **基線重現**：變更前證明問題存在，或記錄既有測試狀態。
2. **靜態檢查**：格式、lint、型別、schema、編譯。
3. **聚焦測試**：直接對應當前 Atomic Step。
4. **負向與邊界測試**：證明不是只對單一範例硬編碼。
5. **相關整合測試**：涵蓋受影響模組邊界。
6. **建置與啟動檢查**：確認產物能載入或服務能啟動。
7. **真實 runner 或端到端情境**：從使用者或下游 consumer 入口驗證 capability delta。
8. **Outcome 終局驗證**：逐條驗證 Done When，決定退役狀態並鎖定契約。
9. **Program Goal gap 重算**：只讀取仍未滿足 criteria 與尚未解除 blocker。
10. **人工 diff 審查**：確認架構、安全性與可維護性。

局部技術檢查通過只產生 `STEP_ACCEPTED`；maintenance 通過只產生 `MAINTENANCE_VERIFIED`。只有原 authority-locked criterion 已被要求的 runner、consumer 或 user flow 真實證明滿足，才可產生 Program-level `READY_FOR_REVIEW`。執行時間、命令數、文件數或 Agent 活動量都不是使用者價值證據。

Verifier 還要檢查：

- 實際收集與執行的測試數量大於零且未意外減少。
- 測試報告或產物存在、非空、屬於本次執行，而非舊快取。
- 命令工作目錄、環境與 checkout 正確。
- 失敗未被 `|| true`、忽略 exit code、過度 mock 或跳過案例掩蓋。
- 測試修改已由 Planner 明確核准，且沒有降低原有斷言強度。
- 退役證據證明真實 capability，而不只證明測試綠燈。

測試命令、成功門檻及 Done When 由 Planner/Controller 持有；Executor 不得臨時修改以取得綠燈。

## 9. 權限、安全與可逆性

- Planner 預設唯讀；Executor 只可寫契約列出的路徑。
- 命令以結構化參數執行，避免 `shell=True`；設定 allowlist、cwd、timeout、輸出上限及敏感資訊遮罩。
- 預先檢查 checkout identity、分支、dirty state、symlink/junction 與未追蹤檔；不得覆蓋使用者變更。
- Git 專案優先使用獨立 branch/worktree，但不得擅自初始化、重設或清理未知專案。
- 刪除、資料遷移、發布、推送、force push、權限變更、付費 API 與生產操作必須有人類閘門。
- Secret 由 Host 在命令執行時注入，不放進 prompt、日誌、契約或 Agent 記憶。
- 驗證成功只代表可送審；預設不自動 merge、不自動 deploy。
- 每個步驟保存 patch、驗證紀錄與 rollback 方法，使失敗可局部回復。
- Outcome contract 退役後改為唯讀；重開建立新 contract 並引用原 evidence，不覆寫歷史。

## 10. 專案原生檔案結構

維持一個權威來源，再由 AI 工具以薄 adapter 引用，避免各工具各自維護並漂移。

```text
project-root/
├─ AGENTS.md
├─ CLAUDE.md                         # 可選，只引用共用規則
├─ GEMINI.md                         # 可選，只引用共用規則
├─ docs/ai/
│  ├─ PROJECT_CONTEXT.md
│  ├─ DEVELOPMENT_LOOP.md
│  ├─ VERIFICATION.md
│  └─ CURRENT_STATE.md
├─ .ai/
│  ├─ task-contract.schema.json
│  ├─ tasks/
│  ├─ retired-outcomes/
│  └─ runs/
└─ scripts/
   ├─ verify-focused.*
   └─ verify-required.*
```

### 10.1 `AGENTS.md` 最小規則

```markdown
# AI Development Contract

- Read the repository-native context and verification rules before editing.
- Preserve unrelated user changes and report the exact checkout identity.
- Bind the finite Program Goal to an external authority source, version, and immutable hash; agents may not create, replace, rename, or relax it.
- Every step must map to an unsatisfied authority-locked Program Goal criterion.
- Keep STOP_OR_SCHEDULE in every candidate set; work must prove why it is better than stopping or scheduling.
- Execute one Atomic Step at a time; do not expand scope without replanning.
- Track Step Progress and Goal Progress separately.
- After two accepted steps without goal-gap delta, stop with SUCCESS_SPIN_DETECTED.
- After two Outcomes without an original Program criterion delta, stop with PROGRAM_SPIN_DETECTED even if fingerprints differ.
- Retire an Outcome immediately when completed, falsified, externally blocked, or budget-exhausted.
- Never add post-completion steps; reopening requires new evidence.
- The next Outcome must have a materially different capability, data, consumer, decision, or real defect.
- For a time window, clear active work and use SCHEDULED_EXTERNAL with one-shot trigger and zero polling.
- Maintenance defaults to Step Progress; waiting-time maintenance is forbidden and cannot yield READY_FOR_REVIEW.
- Acquisition requires a named consumer, terminal decision, attempt limit, and retire-after-capture rule.
- Never weaken tests, safety controls, or acceptance criteria to obtain a pass.
- Completion requires observable outcome evidence, not an agent statement.
- Do not merge, deploy, delete, or expose secrets without explicit authorization.
```

`CURRENT_STATE.md` 只保留 Program Goal 剩餘缺口、目前 Active Outcome、已知 blocker、驗證狀態與下一個成果行動。長篇歷史及 retired outcomes 放到可檢索層，不要每輪全部餵給 Agent。

## 11. 新專案導入方式

### P0：先建立收斂語意

1. 先建立 Program Goal Authority Lock：外部 source、version、canonical hash 與禁止 Agent 改寫。
2. 定義四層目標、Outcome 終止狀態、`STOP_OR_SCHEDULE`、`SCHEDULED_EXTERNAL` 與 post-completion lock。
3. 建立 task contract schema、Step/Goal 雙進度 ledger、program-level counter 與固定終止狀態。
4. 定義最小可交付使用者行為及第一條真實情境驗收，並提供穩定的 `verify-focused` 與 `verify-required` 入口。
5. 在沒有 LLM 時先驗證 Controller 能拒絕 parent-goal laundering、等待輪詢、opportunistic maintenance、orphan data 與跨 fingerprint program spin。

### P1：接入單 Agent，先驗證控制面

1. 先以低風險任務試行。
2. 同一 Agent 分唯讀規劃與受限執行階段，由 Controller 驗證結構化契約。
3. 人為注入相同錯誤、無 diff、逾時、兩步無 goal-gap delta、自創 parent goal、兩個不同 fingerprint 但零 criterion delta、完成後追加 step 等故障。
4. 確認合法 Outcome 能被選中，沒有候選勝過停止時會正確 `STOP_OR_SCHEDULE`。
5. 保留人工 review 與 merge。

### P2：有量測證據才拆雙 Agent

只有當任務規模、權限隔離或規劃品質證明值得增加協調成本時，才分離 Planner 與 Executor。比較拆分前後的總目標完成率、每條 criterion 的關閉成本、正確 stop/schedule rate 與缺陷率；不要把多 Agent 本身當成果。

## 12. 既有專案導入方式

1. **唯讀盤點**：確認 repo 規則、checkout、dirty state、建置/測試入口、CI、敏感區域與已知失敗。
2. **鎖定有限 Program Goal 的外部權威**：保存 source、version、hash、acceptance criteria 與既有優先 backlog，不讓 Agent 自創 parent goal。
3. **建立基線**：把既有失敗記為 baseline debt，避免誤算成 AI 新問題。
4. **包裝既有驗證**：以穩定腳本包住現有命令；額外檢查零測試與空產物。
5. **選一個低風險真實 Outcome**：要求從問題重現到真實 runner 可用，記錄完整 ledger 並在完成後退役。
6. **加入三層停止規則**：阻止完成後追加、同 fingerprint 重開、兩步無 goal-gap delta、兩個 Outcome 無 criterion delta、等待輪詢與 maintenance 洗白。
7. **逐步補契約與 E2E**：優先覆蓋常被 AI 修改或業務影響大的邊界。
8. **最後才增加 worktree、多 Agent 或長時間自主**：避免在尚無可靠收斂機制時放大空轉。

若專案不是 Git repository，仍可使用契約、允許路徑、patch 備份與 ledger；不得為符合架構而擅自 `git init`。

## 13. 對現有參考原型的採用與修正

`ref/loop_orchestrator.py` 適合作為測試失敗後回饋、限制重試及隔離分支的概念示範，但不能直接作為通用生產調度器。

| 原型作法 | 判斷 | 建議修正 |
| --- | --- | --- |
| `MAX_RETRIES = 3` | 保留概念 | 加入同錯誤、無 diff、震盪、無 goal-gap delta 與重規劃上限 |
| 測試錯誤作為下一輪證據 | 保留 | 正規化簽章，只允許有新假設的下一輪 |
| 清除 Python bytecode cache | 特定情境可用 | 不當通用解法；驗證產物時間與 checkout 更重要 |
| 只信 exit code | 不足 | 驗證測試數、報告非空、產物新鮮度、真實 runner 與 goal-gap delta |
| `shell=True` | 不採用 | 改用參數陣列、allowlist、timeout、cwd 與輸出限制 |
| 自動建立/刪除固定目錄 | 不採用 | 只操作已驗證且本次建立的隔離目錄 |
| 自動建立 Git repo/重建分支 | 不採用為預設 | 既有專案先唯讀檢查；建立須明確授權 |
| 測試通過後自動 merge | 不採用為預設 | 改為 `READY_FOR_REVIEW` |
| 失敗就回餵直到成功 | 不採用 | 每輪須有新證據；達門檻即重規劃或停止 |
| 通過後只問「尚有步驟嗎」 | 不採用 | 做 Outcome 終局判定、鎖定退役、重算剩餘 gap，再套 admission gate |

使用者不必先提供檔案路徑或測試命令；Planner 應先唯讀探索。只有成功條件本身不明或需新權限時才請使用者決定。

## 14. Controller 的最小實作與必要測試

第一版不要擴建多 Agent 平台或另一層 validator。最小 Controller 需要：

1. 重新讀取外部 authority source，驗證 Program Goal ID、version 與 immutable hash。
2. 驗證 Program Goal、Active Outcome 與 Atomic Step 的父子關係，拒絕 parent-goal laundering。
3. 讓 `STOP_OR_SCHEDULE` 永遠參與候選比較，檢查 why-now、consumer、decision 與 opportunity cost。
4. 確認 `contributes_to` 指向原 authority-locked、尚未完成的 criterion。
5. 對時間條件持久化 `not_before`，清空 active Outcome，建立 one-shot trigger 並禁止輪詢。
6. 分類 delivery、defect repair、acquisition 與 maintenance；maintenance 套用 15% hard budget，無可靠計時則不准入 opportunistic maintenance。
7. Acquisition 啟動前驗證 named consumer、terminal decision、attempt limit 與 retire-after-capture。
8. 記錄 checkout、dirty state、baseline、diff hash、錯誤簽章與驗證證據。
9. 執行 allowlist verification commands，具 timeout 與輸出限制。
10. 分開計算 Step Progress、Outcome Goal Progress 與跨 Outcome Program criterion delta。
11. Outcome 終止後鎖定 contract，拒絕 post-completion step；保存 retired fingerprint，重開要求新證據。
12. 跨 fingerprint 連續兩個 Outcome 無原 criterion delta 時輸出 `PROGRAM_SPIN_DETECTED`。
13. 沒有候選勝過停止時輸出 stop/schedule 結果，不建立替代 maintenance。
14. 持久化 state/ledger，可在中斷後恢復，不重做已通過或已退役工作。
15. 只有 authority-locked criterion 的真實證據可輸出 Program-level `READY_FOR_REVIEW`。

Controller focused tests 至少涵蓋：

- 無 diff 回合被拒絕。
- 相同錯誤連續兩次後停止。
- 超出允許路徑、弱化測試或零測試不會通過。
- timeout 與不完整輸出能安全結束。
- 已退役 Outcome 提交新 step：`POST_COMPLETION_STEP`。
- 相同 fingerprint 無新證據重開：`REOPEN_WITHOUT_NEW_EVIDENCE`。
- Step 未映射未完成 criterion：`NO_PROGRAM_CONTRIBUTION`。
- 兩個 accepted steps 沒有 goal-gap delta：`SUCCESS_SPIN_DETECTED`。
- `SCHEDULED_EXTERNAL` 未到期：不輪詢、不派工、active Outcome 為空，只保留 one-shot trigger。
- Agent 自創 parent goal：`PARENT_GOAL_LAUNDERING`。
- 聚焦 required flow 已綠、只有無關 full-suite stale assertion：`REJECTED_OPPORTUNISTIC_MAINTENANCE`。
- Acquisition 無 consumer 或 terminal decision：`REJECTED_ORPHAN_DATA`。
- 兩個不同 fingerprint Outcome 都沒有原 criterion delta：`PROGRAM_SPIN_DETECTED`。
- 所有候選都不勝過停止：選擇 `STOP_OR_SCHEDULE`，不產生 wait-only artifact。
- 只有 maintenance evidence：最多 `MAINTENANCE_VERIFIED`，不產生 `READY_FOR_REVIEW`。
- Outcome 退役且仍有 gap：只選擇通過 authority、contribution 與 null-action gate 的 materially different Outcome。
- 新 defect、data、consumer 或使用者新要求存在時，重開新契約可被接受。
- 中斷後從最後完整 ledger 恢復，不重做已通過或退役步驟。

## 15. 成效指標

至少追蹤：

- `Program-goal coverage delta`：每輪有多少 criteria 由未滿足轉成滿足；健康方向大於 0。
- `Outcome retirement rate`：有界成果是否真的終止且原因可解釋。
- `Post-completion work rate`：完成後是否追加工作；目標 0。
- `Same-fingerprint streak`：是否持續停留同一 lane；不超過 2。
- `Blocked-agent occupancy`：等待外部時間或權限時仍占用 Agent 的比例；目標 0。
- `Parent-goal mutation rate`：未經新 authority event 修改 Program Goal 的比例；目標 0。
- `Orphan-data rate`：沒有 consumer 或 terminal decision 的 acquisition 比例；目標 0。
- `Maintenance active-time ratio`：maintenance 占 active time 的比例；預設不超過 15%，排程等待期間為 0。
- `Program outcomes without criterion delta`：跨 fingerprint 仍未縮小原 criterion 的連續 Outcome 數；不得達到 2 後繼續。
- `Decision yield`：產出可執行 terminal decision 的 accepted Outcome 比例。
- `Active seconds per criterion closed`：每關閉一條 authority-locked criterion 的有效 active seconds；用於觀察效率，不鼓勵占用等待時間。
- `Correct stop/schedule rate`：沒有候選勝過 null action 時，Controller 正確停止或排程的比例。
- `Capability delivery rate`：完成 Outcome 中通過真實情境驗證的比例。
- `Reopen-without-new-evidence rate`：無證據重開已退役成果的比例；目標 0。
- `Outcome completion rate`：真正達成 Done When 的比例。
- `No-progress rate` 與 `Success-spin rate`：分別衡量無 Step Progress 及無 Goal Progress。
- `Verification escape rate`：測試通過但人工或實際使用失敗的比例。
- `Scope violation rate`、`Human rework rate`、`Rollback success rate`。

不要用 token 數、Agent 回合數、修改行數、文件數或自主運行時間作主要成功指標；它們可能正是空轉放大器。

## 16. 建議落地順序

1. **P0：Program Goal Authority Lock、canonical hash 與 parent-goal laundering 拒絕。**
2. **P0：`STOP_OR_SCHEDULE`、`SCHEDULED_EXTERNAL`、one-shot trigger 與零等待輪詢。**
3. **P0：Step/Outcome/Program 三層進度、`SUCCESS_SPIN_DETECTED` 與 `PROGRAM_SPIN_DETECTED`。**
4. **P0：Maintenance 分類/15% budget、Acquisition consumer/decision/retire 契約。**
5. **P0：Controller focused tests 與 authority-locked `READY_FOR_REVIEW` 證據閘門。**
6. **P0：驗證入口、可重現證據、安全邊界、dirty state 保護及禁止自動 merge/deploy。**
7. **P1：Goal Fingerprint、重開證據、same-lane streak、指標與中斷恢復。**
8. **P1：單 Agent 的規劃/執行階段分離。**
9. **P2：依量測結果決定是否拆雙 Agent 或擴大平行執行。**

暫不新增多 Agent 平台、新 validator 層、新 review chain 或 wait-only artifact，除非有真實失敗證據證明既有 Controller 無法處理。

最重要的設計原則：

> **Program Goal 只能由外部權威定義；Agent 可以提出假設與修改程式碼，但只有 Controller 能准入、停止與排程；只有原 criterion 的真實 delta 能延長工作，沒有合法下一步就必須停止。**

## 17. 本文件參考來源

- `ref/codex/AI開發防空轉閉環-子目標退役與總目標收斂補強建議.pdf`
- `ref/codex/parent-goal-authority-program-stop-supplement.md`
- `ref/目標驅動 AI 閉環架構：循環工程指南.md`
- `ref/循環工程：Explore Agent 系統提示詞指南.md`
- `ref/引導 AI 拒絕模糊任務的防禦機制策略.md`
- `ref/外循環系統：AI Agent 的自動化執行調度指南.md`
- `ref/AI 自動化外循環調度系統實作指南.md`
- `ref/AI 循環工程：自主程式碼開發的四個黃金法則.md`
- `ref/AI 循環工程：故障模式與防禦指南.md`
- `ref/loop_orchestrator.py`
