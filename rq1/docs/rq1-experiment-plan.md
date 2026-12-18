# RQ1 實驗計畫：Container vs VM 作為 AI Agent Python Sandbox 的效能與資源成本

> 建立日期：2026-12-15｜狀態：**計畫 + workload 程式已備妥並在 Windows Host 校準；尚未在 sandbox 內正式量測**
> 前置：[RQ1 README](../README.md)、[實作驗收](incus-feasibility.md)、[Sandbox 原型說明](sandbox-prototype.md)、[期末專題計畫書](../../docs/AI-Agent-Sandbox-期末專題計畫書.pdf)

## 0. 為什麼分三層

本專題研究對象是 **Agent 的工具執行環境（Sandbox）**，不是模型本身。若每次量測都讓 LLM 現寫程式，演算法、錯誤重試與 API 延遲都會混入結果，量到的是模型隨機性而非 Container/VM 差異。因此：

| 層 | 名稱 | 有沒有 LLM | 回答的問題 |
|---|---|---|---|
| **L1** | 固定 workload 微基準 | 無 | 同一份程式在 Container 與 VM 執行的純 Sandbox 成本差異（受控實驗） |
| **L2** | Agent 端到端（End-to-End） | **有，真實 Agent 啟動並使用 Sandbox** | 在真實 Agent 任務中，Sandbox 啟動與工具呼叫占整體時間多少；任務能否完成 |
| **L3** | Agent trace 重播 | 無（重播 L2 錄到的程式） | 用「Agent 真的會產生的程式」做公平的 Container vs VM 比較 |

L2 跑一次就同時產生 L3 需要的 trace（Agent 每次送出的 code），所以執行順序是 L1 → L2 → L3。

---

## 1. 共同控制與統計方法

**控制變因**
- 同一台 Host（目前：Windows 11 → WSL2 → Incus），Container 與 VM 依序**交錯**執行（同一輪內隨機排序、固定亂數種子），抵消時間漂移與背景負載。
- 兩邊配額相同：2 vCPU、2 GiB RAM；每次執行 MemoryMax 512 MiB、TasksMax 64、CPUQuota 200%；同為 Ubuntu 24.04.5 + Python 3.12.3。
- Windows 電源設定固定為「最佳效能」，量測期間不開其他重負載程式；記錄 Host 背景狀態。
- **已知限制（報告須寫明）**：Core Ultra 7 265K 是 P-core + E-core 混合架構，而 WSL2 的 vCPU 由 Hyper-V 排程到實體核心，在 WSL 內 `limits.cpu` 釘選的只是 WSL vCPU，**無法保證落在同類實體核心**；VM 另多一層巢狀虛擬化。正式結論應在原生 Linux/KVM Host 重跑同一套腳本比對。

**重複與統計**（依 Georges et al., OOPSLA 2007；Kalibera & Jones, ISMM 2013 的建議）
- 每個 workload × runtime：丟棄前 3 次暖機，量測 30 次；整組在**不同 WSL 重啟後再重複 3 輪**（三層重複：輪 / 次），檢查輪間差異。
- 報告中位數、IQR、變異係數 CV；Container 對 VM 的比值以 **bootstrap 95% 信賴區間**表示（中位數比）；顯著性用 Mann–Whitney U。
- 每筆結果保留 `valid` 欄位（答案是否等於預期值）；`valid=false` 的資料不進統計且要另外列出。

**時間欄位定義（由內到外）**

| 欄位 | 量測位置 | 包含 |
|---|---|---|
| `compute_s` | workload 程式內 `perf_counter` | 純工作負載計算 |
| `guest_exec_s` | Guest runner | Python 直譯器啟動 + 程式 + 收集輸出 |
| `host_tool_s` | Gateway | `incus exec` + systemd transient unit + guest_exec |
| `client_rtt_s` | Controller（**需新增**） | HTTP + Gateway 全程 = Agent 實際感受到的工具延遲 |
| `per_call_overhead_s` | 推導 | `client_rtt_s − compute_s`：每次工具呼叫的 Sandbox 固定成本 |

---

## 2. L1：固定 workload 微基準

### 2.1 Workload 清單（已完成，位於 `benchmarks/workloads/`）

全部只用 Python 標準函式庫（Sandbox 無網路、未安裝第三方套件），單檔 < 3 KB（API 上限 24,000 bytes），結果確定性可驗證。下表時間為 **Windows Host Python 3.13 的校準值**，只用來確認負載落在 0.1–1 s、遠低於 10 s timeout，**不是實驗結果**。

| ID | 類型 | 內容 | 來源／依據 | 正確性檢查 | Host 校準 |
|---|---|---|---|---|---|
| W00 noop | 固定成本 | 不做事 | 量測每次呼叫的固定 overhead（Agent 產生的程式多半很小，這是關鍵值） | — | ~0 s |
| W01 primes | CPU 整數 | 100,000 以下質數個數（試除法） | 專題初期指定的基準 | = 9,592 | 0.07 s |
| W02 nbody | CPU 浮點 | 5 天體模擬 200,000 步 | [Benchmarks Game](https://benchmarksgame-team.pages.debian.net/benchmarksgame/) / [pyperformance](https://github.com/python/pyperformance) `nbody` | 初始能量 = −0.169075164（官方值）＋終值凍結 | 0.60 s |
| W03 spectral_norm | CPU 浮點/迴圈 | n=200 矩陣譜範數 | Benchmarks Game / pyperformance `spectral_norm` | 凍結值 1.274223601 | 0.15 s |
| W04 fannkuch | CPU 整數/列表 | fannkuch-redux n=9 | Benchmarks Game / pyperformance `fannkuch` | checksum 8629、flips 30（與官方參考值一致） | 0.25 s |
| W05 binary_trees | 記憶體配置 / GC | 深度 16 二元樹建立與走訪 | Benchmarks Game `binary-trees` | 節點數有解析公式 | 0.82 s |
| W06 float | 數學函式庫 | 2M 次 sin/cos/sqrt | [FunctionBench](https://github.com/ddps-lab/serverless-faas-workbench) `float`（Kim & Lee, IEEE CLOUD 2019） | 相對誤差 1e-9（不同 libm 可能有末位差） | 0.28 s |
| W07 json | 序列化 | 5,000 筆記錄 dumps/loads 40 輪 | pyperformance `json_dumps` / `json_loads` | SHA-256 凍結 | 0.36 s |
| W08 csv_analysis | 資料分析 + 檔案 | 產生 20 萬列 CSV（6.9 MB）→ 寫入 `/workspace` → 解析 → group-by 營收、類別中位數價格、最多訂單月份 | 對應 Agent 資料分析任務型態（[InfiAgent-DABench](https://proceedings.mlr.press/v235/hu24s.html), ICML 2024）；僅用 stdlib `csv` | 答案 SHA-256 凍結；另回報三個階段時間 | 0.64 s |
| W09 sqlite | 資料庫 / 檔案 | 10 萬列 insert + index + 聚合查詢 | pyperformance `sqlite_synth` 類型 | 查詢結果 SHA-256 凍結 | 0.15 s |
| W10 file_io | 磁碟 I/O | 8×8 MiB 循序寫入+fsync、讀回；2,000 個 4 KiB 小檔建立/stat/刪除 | Felter et al. 2015 用 fio 量 I/O；FunctionBench `dd` | 讀回雜湊、檔案大小 | 0.87 s |
| W11 compression | 壓縮 | 8.6 MB 文字 zlib 壓縮/解壓 | [SeBS](https://arxiv.org/abs/2012.14132) `compression`（Middleware 2021） | 解壓後雜湊相符 | 0.25 s |

注意事項：
- W10 的讀回可能命中 Guest page cache，報告須寫為「Guest 檔案系統路徑成本」而非裸磁碟效能；Container 的 `dir` storage 與 VM 的 8 GiB 虛擬磁碟底層不同，本身就是比較的一部分，須在報告寫明。
- 凍結值來自 Windows Host 的校準；第一次在 Guest 執行時若 `valid=false`，先查原因（例如 libm 差異），**不可直接改預期值讓它通過**。

### 2.2 E1：Warm 執行（核心）

- 使用目前常駐的 `python-container` / `python-vm`，透過 Gateway 執行 W00–W11。
- 3 輪 × 每輪（3 暖機 + 30 次）× 12 workload × 2 runtime ≈ 2,376 次呼叫，每輪約 20–30 分鐘。
- 輸出 `results/rq1.csv`（欄位見 §5）。

### 2.3 E2：Sandbox 生命週期（建立／啟動／重設／刪除）

先由可信任管理者把目前已準備好的 instance 從 snapshot `incus publish` 成「golden image」（含 sandbox 使用者、runner、Python），之後從 golden image 建立臨時 `bench-c-NN` / `bench-v-NN`；**不動現有兩台**。

| 量測 | 定義 | 次數 |
|---|---|---|
| `create_to_ready_s` | `incus launch`（image 已在本機）→ 第一次 `execute_python(noop)` 成功 | 每 runtime 10 次 |
| 分段 | launch 回傳 → exec/agent 可用 → Python 可用 | 同上 |
| `start_to_ready_s` | stopped instance 啟動 → noop 成功 | 10 |
| `snapshot_restore_s` | restore 到乾淨 snapshot → noop 成功（與 RQ3 共用） | 10 |
| `delete_s` | stop + delete 完成 | 10 |

參考：Firecracker（Agache et al., NSDI 2020）與 Manco et al.（SOSP 2017）都以「開機到可執行應用程式碼」的時間作為主要指標。

> 需要使用者核准：建立 golden image 與臨時 instance 會新增 Incus 資源並占用 WSL 磁碟（VM image 數 GB）。

### 2.4 E3：資源成本

- **閒置**：instance 啟動 60 秒後，Host 端記憶體占用（Container：cgroup `memory.current`；VM：QEMU 程序 RSS）、`MemAvailable` 變化量。
- **負載中**：執行 W05（記憶體）與 W02（CPU）期間的 Host CPU 時間（Container cgroup `cpu.stat` vs QEMU 程序 CPU time），算「Host CPU 秒 / Guest 計算秒」的倍數。
- **磁碟**：每個 instance 的 storage 占用。
- Firecracker 論文以每個 microVM 的記憶體 overhead 作為主要指標，本實驗沿用同一概念。

### 2.5 E4（選做）：並行

同時 K = 1, 2, 4, 8 個 session 執行 W01／W08，量 `client_rtt_s` 的中位數與 p95、成功率；以及同時建立 K 個 instance 的總完成時間（Firecracker 論文的並行建立實驗）。

---

## 3. L2：Agent 端到端（AI 啟動並使用 Sandbox）

### 3.1 流程與「啟動 Sandbox」的定義

依專題安全設計，**Agent 本身不能呼叫 Incus 或 Host Shell**。「AI 啟動 Sandbox」的實際意義是：Agent 收到任務 → 可信任 Controller 為這個任務配置 session sandbox → Agent 只能透過 `execute_python(code)` 使用它。

```text
任務開始
 ├─ [sandbox_acquire]  依模式：cold=新建 / warm=從預熱池取 / persistent=沿用常駐
 ├─ 回合 1: [llm_call] → 模型輸出 tool call → [tool_call] HTTP→Gateway→Guest → 結果回給模型
 ├─ 回合 2: [llm_call] → ……（最多 5 回合）
 ├─ [llm_call] 最終答案
 ├─ [grade]  在 sandbox 內跑測試／比對答案
 └─ [sandbox_release]  cold=刪除 / warm=重設後歸還 / persistent=不動
```

**獨立變數**：runtime（container / vm）× 生命週期模式（cold / warm / persistent）。
cold 模式最能顯現 VM 開機成本；warm 模式是實務上常見的預熱池做法；persistent 是目前原型的狀態（工作區會殘留，只作對照）。

### 3.2 任務集

| 任務集 | 內容 | 評分 | 來源 |
|---|---|---|---|
| A. 程式題 | [HumanEval](https://arxiv.org/abs/2107.03374) 以固定種子抽 20 題（純 Python、stdlib） | 在 sandbox 內執行官方 unit tests，pass/fail | Chen et al., 2021；可選 MBPP（Austin et al., 2021），InterCode 也用 MBPP 作 Python 環境 |
| B. 資料分析題 | 10 題 DABench 風格的 CSV 封閉式問答（例：「哪個 region 營收最高？」） | 答案與標準答案完全比對 | 形式仿 InfiAgent-DABench；CSV 由可信任 Controller 在任務開始時以固定種子程式產生在 `/workspace` |

> 若想直接用 InfiAgent-DABench 原始資料：需在 Guest 安裝 pandas，並提供把 CSV 放進 sandbox 的管道（例如唯讀資料目錄）。這需要暫時開網路重新準備 image，屬於系統變更，需先核准。第一版先用 B 的 stdlib 版本。

**模型設定**：固定模型版本、temperature 0、每題最多 5 回合、每個設定重複 3 次。
規模：30 題 × 2 runtime × 3 模式 × 3 次 = 540 個 Agent run（約 1,500 次 LLM 呼叫）。若預算有限，persistent 只跑 1 次，或模式只取 cold + warm。

### 3.3 量測方法：事件時間軸（trace）

Controller 對每個步驟記一筆 JSONL 事件，全部使用 **Controller 的 `time.monotonic()`**，避免 Host 與 Guest 時鐘不一致：

```json
{"run_id":"r0042","task_id":"HumanEval/17","runtime":"vm","mode":"cold","repeat":1,
 "event":"tool_call","turn":2,"t_start":123.401,"t_end":123.612,
 "client_rtt_s":0.211,"host_tool_s":0.170,"guest_exec_s":0.072,
 "exit_code":0,"termination_reason":null,"code_sha256":"…","code_bytes":312}
```

事件種類：`sandbox_acquire`、`llm_call`（另記 input/output tokens、模型名稱）、`tool_call`（另存完整 code 到 `traces/code/<sha>.py`，供 L3 重播）、`grade`、`sandbox_release`。

**推導指標（每個 run）**

| 指標 | 計算 |
|---|---|
| `T_total` | 任務開始到最終答案 |
| `T_llm` | 所有 `llm_call` 時間總和 |
| `T_startup` | `sandbox_acquire` |
| `T_tool` | 所有 `tool_call` 的 `client_rtt_s` 總和 |
| `T_other` | `T_total − T_llm − T_startup − T_tool`（Controller 自身處理） |
| **`sandbox_share`** | `(T_startup + T_tool) / T_total`：Sandbox 占整體 Agent 時間的比例 |
| 任務成功率 | pass@1；另記回合數、tool call 次數、tokens |

### 3.4 呈現方式

1. **堆疊長條圖（主圖）**：x 軸為 6 種設定（container/vm × cold/warm/persistent），每條堆疊 `T_startup`／`T_llm`／`T_tool`／`T_other` 的中位數，一眼看出 Sandbox 成本相對於 LLM 的大小。
2. **時間軸瀑布圖**：挑同一個任務，畫 Container-cold 與 VM-cold 的甘特圖（每列是一個事件），展示「Agent 啟動並使用 Sandbox」的真實過程。報告 demo 最直觀。
3. **工具延遲 CDF**：所有 `tool_call` 的 `client_rtt_s`，Container vs VM 兩條曲線。
4. **總表**：成功率、中位回合數、`T_total` 中位數與 IQR、`sandbox_share` 中位數。

預期解讀方向（待資料驗證）：warm 模式下 `sandbox_share` 可能很小（LLM 主導）；cold 模式下 VM 開機時間可能明顯拉高 `T_total`。這可以直接支持「什麼情境選 Container / VM」的結論。

---

## 4. L3：Agent trace 重播

- 收集 L2 中所有 `tool_call` 的程式（依 SHA-256 去重），**不經 LLM**，在 warm 的 Container 與 VM 各重播 10 次（交錯、固定順序種子）。
- 比較每段程式的 `client_rtt_s`、`guest_exec_s`；同時檢查兩個 runtime 的 stdout/exit_code 是否一致（行為一致性）。
- 以程式大小或 `compute_s` 分組，搭配 W00 noop 說明：Agent 產生的程式多半很短，**固定 per-call overhead 才是主要差異來源**。這個結論要等資料出來才能確認。

---

## 5. 輸出檔案與欄位

| 檔案 | 內容 |
|---|---|
| `results/rq1.csv` | L1 E1：`round, order_index, runtime, workload, repeat, warmup, valid, exit_code, termination_reason, compute_s, guest_exec_s, host_tool_s, client_rtt_s, workload_sha256, timestamp_utc` |
| `results/rq1-lifecycle.csv` | E2：`runtime, op, repeat, seconds, phase_*`、image fingerprint |
| `results/rq1-resources.csv` | E3：`runtime, state, host_rss_mib, host_cpu_s, guest_compute_s, disk_mib` |
| `results/agent-traces.jsonl` | L2 事件 |
| `results/agent-runs.csv` | L2 每個 run 的推導指標 |
| `results/rq1-replay.csv` | L3 |
| `results/figures/*.png` | 圖表 |
| `results/environment-*.json` | 每輪前擷取的版本／設定（沿用 `scripts/capture_environment.py`） |

所有數字都必須來自真實執行；失敗與無效的 run 也要保留。

---

## 6. 執行順序與工作量估計

| 順序 | 工作 | 產出 | 需要核准？ |
|---|---|---|---|
| 1 | `client.py` 加上 `client_rtt_s`；寫 `scripts/rq1_bench.py`（E1 runner：交錯排序、暖機、CSV） | runner | 否（只寫程式） |
| 2 | 先跑 1 輪 smoke（每項 3 次），確認 Guest 內 12 支 workload 全部 `valid=true` | smoke CSV | 執行既有 Gateway |
| 3 | E1 正式 3 輪 + 統計／圖表腳本 | `rq1.csv`、圖 | — |
| 4 | golden image、E2 生命週期、E3 資源 | lifecycle / resources CSV | **是**（新增 Incus 資源） |
| 5 | Agent Controller（tool-calling loop + trace）、任務集 A/B | L2 資料與圖 | **是**（選模型／API Key） |
| 6 | L3 重播 | replay CSV | — |
| 7 | （若有原生 Linux）同腳本重跑 E1/E2 對照 | 對照表 | 視主機而定 |

---

## 7. 給 RQ2 / RQ3 組員的可用基準（參考）

- RQ2 Isolation：RedCode（Guo et al., NeurIPS 2024 D&B，code agent 危險程式執行）、AgentDojo（Debenedetti et al., NeurIPS 2024 D&B，prompt injection）。
- RQ3 Recovery：可直接沿用 E2 的 snapshot restore 量測與 golden image。

## 8. 參考文獻

- W. Felter, A. Ferreira, R. Rajamony, J. Rubio. *An Updated Performance Comparison of Virtual Machines and Linux Containers.* ISPASS 2015. [PDF](https://people.computing.clemson.edu/~jmarty/projects/lowLatencyNetworking/papers/NFVandContainers/AnupdatedPerfAnalysisofContainersandVMs.pdf)
- A. Agache et al. *Firecracker: Lightweight Virtualization for Serverless Applications.* NSDI 2020. [Link](https://www.usenix.org/conference/nsdi20/presentation/agache)
- F. Manco et al. *My VM is Lighter (and Safer) than your Container.* SOSP 2017.
- M. Copik et al. *SeBS: A Serverless Benchmark Suite for Function-as-a-Service Computing.* Middleware 2021. [arXiv](https://arxiv.org/abs/2012.14132)
- J. Kim, K. Lee. *FunctionBench: A Suite of Workloads for Serverless Cloud Function Service.* IEEE CLOUD 2019. [PDF](https://kimjeongchul.github.io/assets/paper/FunctionBench%20-%20A%20Suite%20of%20Workloads%20for%20Serverless%20Cloud%20Function%20Service.pdf)
- pyperformance：<https://github.com/python/pyperformance>；Computer Language Benchmarks Game：<https://benchmarksgame-team.pages.debian.net/benchmarksgame/>
- M. Chen et al. *Evaluating Large Language Models Trained on Code* (HumanEval). arXiv:2107.03374, 2021.
- J. Austin et al. *Program Synthesis with Large Language Models* (MBPP). arXiv:2108.07732, 2021.
- J. Yang et al. *InterCode: Standardizing and Benchmarking Interactive Coding with Execution Feedback.* NeurIPS 2023 D&B. [Link](https://proceedings.neurips.cc/paper_files/paper/2023/hash/4b175d846fb008d540d233c188379ff9-Abstract.html)
- X. Hu et al. *InfiAgent-DABench: Evaluating Agents on Data Analysis Tasks.* ICML 2024. [Link](https://proceedings.mlr.press/v235/hu24s.html)
- A. Georges, D. Buytaert, L. Eeckhout. *Statistically Rigorous Java Performance Evaluation.* OOPSLA 2007.
- T. Kalibera, R. Jones. *Rigorous Benchmarking in Reasonable Time.* ISMM 2013.
