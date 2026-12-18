# RQ1 效能實驗總整理：Incus Container vs Incus VM 作為 LLM Agent 的 sandbox

> 整理日期：2026-12-16。本文件彙整 L1、L2、L3a、L3b 四層實驗的設計與結果；各層的完整表格、圖與細節在對應的結果文件中：
> [L1](l1-results-2026-12-15.md)｜[L2](l2-results-2026-12-15.md)｜[L3a](l3a-results-2026-12-16.md)｜[L3b](l3b-results-2026-12-16.md)

## 1. 研究問題與一句話結論

**RQ1：同一個 AI Agent，把工作環境放在 Container 或 VM，對工作時間與資源有什麼影響？**

**結論**：在 sandbox 已經開好的情況下（L1、L2），兩者的 Agent 端到端時間沒有可偵測的差異。差異在於 VM 要讓 Host 多付 8–41% 的 CPU。一旦 sandbox 的建立、啟動、停止、刪除算進工作流程（L3a、L3b），差距就很明顯：

- 單台環境從建立到可以用：Container 3.3 s，VM 13.1 s，VM 是 4 倍。
- 開機用掉的 Host CPU：VM 是 Container 的 20 倍。
- 閒置時的 Host 記憶體：VM 約 410 MiB，Container 約 28 MiB。
- Agent 自己管理環境時，總時間 VM 比 Container 慢 1.6 倍（多 12.6 s）。

## 2. 實驗環境與固定條件

| 項目 | 設定 |
|---|---|
| Host | Windows 11 → WSL2 Ubuntu 24.04（核心 6.18.58.1-microsoft，32 GiB RAM，20 CPU）→ Incus 6.0.0 |
| Sandbox 規格 | 兩種環境都是 2 vCPU、2 GiB、無網路卡、sandbox 使用者 UID 10001、`/workspace`；儲存池 `aisandbox-dir`（dir driver） |
| Guest | Ubuntu 24.04、Python 3.12.3；workload 只用標準函式庫 |
| 執行路徑 | Gateway（`127.0.0.1:8765`）→ `incus exec` + `systemd-run`（UID 10001、hardening）→ `runner.py` |
| Agent（L2、L3b） | Codex CLI 0.177.4，以 ChatGPT Plus 登入；模型 `gpt-6.2-sol`、reasoning medium、未開 fast；只開放 sandbox 工具（MCP） |
| 唯一變數 | `--runtime container \| vm`；腳本、prompt、模型、工具全部相同 |
| 內層 profiling（Guest） | rusage、systemd unit 的 cgroup（CPU、記憶體峰值） |
| 外層 profiling（Host） | Container：cgroup `lxc.payload.ai-sandbox_<name>`；VM：QEMU 程序的 `/proc/<pid>`；每 0.5 秒取樣 Host |
| 統計 | 中位數；bootstrap 95% CI（2,000 次重抽）；VM ÷ Container 中位數比值的 CI；Mann–Whitney U |
| 順序控制 | 每層題目、次數兩邊相同，只把執行順序用固定種子隨機交錯（L1 2026–2028、L2 2030、L3a 2031、L3b 2033） |

## 3. 四層實驗設計

| 層 | 問題 | LLM | sandbox 狀態 | 工作 | 次數 | 有效 |
|---|---|---|---|---|---|---|
| L1 | 固定程式在兩種環境的執行成本 | 無 | 常駐 | noop + 8 支 workload | 3 輪 × 每格 30 次 = 1,620 筆 | 1,620 / 1,620 |
| L2 | Agent 端到端，環境已開好 | 有 | 常駐 | 9 題（A 固定 workload、B 資料分析、C HumanEval 各 3） | 9 × 2 × 10 = 180 次 | 180 / 180，答對 173 |
| L3a | 生命週期本身的成本 | 無 | 建立 → 啟動 → 可以用 → 停止 → 刪除 | 同時 1／2／4 台 | 20 輪 + 暖機，300 筆 | 300 / 300 |
| L3b | Agent 自己管理生命週期 | 有 | Agent 自己建立與刪除 | 3 題（A01、B01、C05） | 3 × 2 × 5 = 30 次 | 30 / 30，答對 30 |

L3 的環境從 golden image（`l3-golden-container`、`l3-golden-vm`）建立。image 內容與固定 sandbox 相同：使用者、目錄、`runner.py`，使用 profile `l3-sandbox`。

## 4. 結果

### 4.1 L1：固定程式（不經 LLM）

| 指標 | Container | VM | 說明 |
|---|---|---|---|
| 純計算時間 | 基準 | 快 3–6%（8 項中 7 項比值 0.94–0.97） | 差距小 |
| Host CPU ÷ Guest CPU | 1.06–1.56 | 1.14–2.20 | **VM 每項都高 8–41%**，p < 0.001 |
| 每次呼叫固定成本（noop） | 0.149 s | 0.120 s | Container 波動大：CV 11–36%，VM 為 4–7% |

![L1 Host CPU / Guest CPU](../results/l1-formal/analysis/fig2_host_cpu_over_guest_cpu.png)

### 4.2 L2：Agent 端到端（環境常駐）

| 指標 | Container | VM |
|---|---|---|
| 總時間中位數 | 14.56 s | 14.89 s |
| 9 題 VM ÷ C 比值 | 0.74–1.19，**CI 全部包含 1**，p > 0.2 | |
| sandbox 工具時間占比 | 1.00% | 1.01% |
| 每次工具呼叫固定成本 | 0.107 s（0.103–0.112） | 0.110 s（0.108–0.115） |
| Host CPU ÷ Guest CPU（A 組／C 組） | 1.12 ／ 1.33 | 1.41 ／ 1.93 |

時間拆解（中位數）：Codex 啟動 1.40 s，模型推理 12.25 s（83%），工具 0.17 s，收尾 0.80 s。7 次答錯全是 A 組的格式錯誤（缺少 `FINAL_ANSWER:` 行），不影響時間量測。

![L2 時間拆解](../results/agent-l2-formal/analysis/fig3_time_breakdown.png)

### 4.3 L3a：生命週期（不經 LLM）

| 指標（中位數） | 並行 | Container | VM | VM ÷ C |
|---|---|---|---|---|
| 建立 → 可以用 | 1 | 3.25 s | 13.09 s | 4.0× |
| | 4 | 3.54 s | 28.22 s | 8.0× |
| 啟動 → 可以用 | 1 | 0.67 s | 6.43 s | 9.6× |
| 4 台整批都可以用 | 4 | 3.56 s | 28.46 s | 8.0× |
| 停止／刪除 | 1 | 0.81／0.19 s | 0.49／0.06 s | VM 較快 |
| 開機用掉的 Host CPU | 1 | 0.42 CPU-s | 8.45 CPU-s | 20× |
| 閒置 Host 記憶體（cgroup／QEMU RSS） | 1 | 27.7 MiB | 409 MiB | 15× |
| Host MemAvailable 減少（統一定義） | 1 | 128 MiB | 287 MiB | 2.2× |

所有比值的 CI 都不含 1，p < 0.001。並行時，VM 的差距主要來自「建立」：每台都要在 `dir` 儲存池展開一顆虛擬磁碟。

![L3a 並行](../results/l3/l3a/analysis/fig2_all_ready_vs_parallel.png)

### 4.4 L3b：Agent 自己管理生命週期

| 指標（3 題合併，中位數） | Container | VM | VM − C | VM ÷ C（95% CI） | p |
|---|---|---|---|---|---|
| **Agent 總時間** | 21.2 s | 33.8 s | +12.6 s | **1.60（1.29–1.90）** | < 0.001 |
| 生命週期 | 4.5 s | 16.7 s | +12.2 s | 3.68（3.52–3.83） | < 0.001 |
| LLM + Codex | 16.5 s | 17.0 s | +0.5 s | 1.03（0.77–1.38） | 0.65 |
| 生命週期占總時間 | 16–26% | 42–53% | | | |
| 比 L2 多出的時間 | +7.5–9.1 s | +19.0–21.6 s | | | |

Agent 30 次都恰好用 5 次工具呼叫（建立、啟動、執行、停止、刪除）。沒有被 Gateway 拒絕的操作，也沒有殘留環境。

![L3b 時間拆解](../results/agent-l3b-formal/analysis/fig1_time_breakdown.png)

![L2 vs L3b](../results/agent-l3b-formal/analysis/fig2_l2_vs_l3b.png)

## 5. 跨層綜合發現

1. **sandbox 常駐時，選哪一種不影響 Agent 等多久。** Agent 的時間 92–99% 花在 LLM 推理與 Codex 本身，sandbox 工具只占約 1%（L2）。
2. **VM 的代價在 Host 資源。** L1、L2 都顯示 VM 每單位工作的 Host CPU 較高。L3a 中 VM 開機的 Host CPU 是 Container 的 20 倍，閒置記憶體則多一個數量級。在同一台 Host 上開越多環境，影響越大。
3. **生命週期是時間差異的主要來源。** 建立到可以用差 4 倍，並行 4 台時差 8 倍（L3a）。Agent 自己開環境時，這段差距直接反映在總時間上：多 12.6 s，1.6 倍（L3b）。
4. **L3a 與 L3b 互相印證。** Container 的建立 2.7 s、啟動 0.7 s，在兩層一致；VM 的啟動在 L3a 為 6.4 s、L3b 為 7.0 s。差異幾乎全部來自生命週期，LLM 時間兩邊相同（p = 0.65）。
5. **實務意義**：如果 Agent 每個任務都要開新環境，Container 只多約 3–5 s，VM 多約 13–17 s；同時開 4 個 VM 要多等約 28 s。如果環境可以常駐、重複使用，兩者的時間差可以忽略，這時要看的是 Host 能同時容納多少台。

## 6. 對應計畫書假設

| 假設 | 證據 | 狀態 |
|---|---|---|
| H1：Container 的啟動時間與 Host RAM 明顯較低 | 建立到可以用 3.3 vs 13.1 s（L3a）；閒置記憶體 28 vs 409 MiB，MemAvailable 減少 128 vs 287 MiB | **支持** |
| H2：純 CPU 差距小，啟動與 I/O 差距較大 | 計算時間差小於 6%（L1）；啟動差 4–10 倍（L3a）；file_io 差距不大（L1） | **大致支持**（「I/O 差距較大」在 file_io 沒有觀察到） |
| Agent 端到端時間 | 常駐時無顯著差異（L2）；自行管理時 VM 慢 1.6 倍（L3b） | 取決於使用模式 |

## 7. 限制（報告必須寫）

1. **巢狀虛擬化**：WSL2 本身是 Hyper-V VM。Container 跑在 WSL2 VM 裡，VM 則是 WSL2 裡再用 KVM 跑的巢狀 VM，可能讓 VM 開機偏慢，也讓 L1 的計算時間比較變得複雜。正式數據收集在 WSL2 上，控制端在 Windows。
2. **儲存**：使用 `dir` 儲存池，沒有寫入時複製，建立時要完整展開 image。改用 ZFS 或 btrfs 會快很多，VM 並行建立時尤其明顯。
3. **golden image 格式**：`incus publish` 產生 gzip 壓縮的 image，比基本 image（squashfs）建立得慢。兩種環境都受影響。
4. **記憶體指標定義不同**：Container 的 cgroup `memory.current` 含檔案快取，與 VM 的 QEMU RSS 不能直接相比。因此另外用 Host MemAvailable 減少量作為統一定義，但這個指標雜訊較大。
5. **樣本數**：L2 每格 n = 10，L3b 每格 n = 5，只能排除大的差異。L3b 的生命週期差距遠大於雜訊，方向在各題一致。
6. **LLM 延遲隨時段變化**：用隨機交錯平衡，但無法完全消除。Codex CLI 每次約有 2.2 s 的固定開銷，改用 API 也不會改變結論。
7. vCPU 沒有固定到實體核心（Hyper-V 排程）；Container 在 L1 的固定成本波動較大，原因尚未查明。

## 8. 資料與程式索引

| 層 | 原始資料 | 分析腳本 → 輸出 | 結果文件 |
|---|---|---|---|
| L1 | `results/l1-formal/` | `scripts/analyze_l1.py` → `results/l1-formal/analysis/` | `docs/l1-results-2026-12-15.md` |
| L2 | `results/agent-l2-formal/` | `scripts/analyze_l2.py` → `results/agent-l2-formal/analysis/` | `docs/l2-results-2026-12-15.md` |
| L3a | `results/l3/l3a/`、`results/l3/golden-build.jsonl` | `scripts/analyze_l3a.py` → `results/l3/l3a/analysis/` | `docs/l3a-results-2026-12-16.md` |
| L3b | `results/agent-l3b-formal/`（試跑 `results/agent-l3b-pilot/` 不納入） | `scripts/analyze_l3b.py` → `results/agent-l3b-formal/analysis/` | `docs/l3b-results-2026-12-16.md` |

主要程式：
- `sandbox/gateway.py`：執行 API 與生命週期 API。
- `agent/mcp_sandbox_server.py`：Agent 的 MCP 工具。
- `agent/run_codex_task.py`、`agent/run_batch.py`：呼叫 Agent 與批次執行。
- `scripts/l3_golden.py`、`scripts/l3_lifecycle.py`：建立 golden image、量測 L3a。

Plus 用量合計：L2 每週 41% → 46%，5 小時窗口共 29 點，62.6 分鐘；L3b 每週 46% → 47%，15.6 分鐘。
