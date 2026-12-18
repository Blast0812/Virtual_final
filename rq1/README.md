# RQ1：效能（Incus Container vs Incus VM）

同一個 AI Agent 把工作環境放在 Container 或 VM，對**工作時間**與**資源**有什麼影響？

Agent 的操作環境在 sandbox 裡，只能呼叫我們定義好的工具。除了 sandbox 種類以外全部固定：腳本、prompt、模型、工具都一樣。量測同時在外層（Host）與內層（Guest）進行。

- **結果總整理**：[docs/rq1-results-summary.md](docs/rq1-results-summary.md)
- **各層結果**：[L1](docs/l1-results-2026-12-15.md)｜[L2](docs/l2-results-2026-12-15.md)｜[L3a](docs/l3a-results-2026-12-16.md)｜[L3b](docs/l3b-results-2026-12-16.md)
- **實驗計畫**：[docs/rq1-experiment-plan.md](docs/rq1-experiment-plan.md)；Agent 規格：[docs/agent-spec.md](docs/agent-spec.md)

## 架構

```text
實驗腳本（Windows，可信任）
  └─ Codex CLI（Agent，gpt-6.2-sol，reasoning medium，未開 fast）
       └─ MCP 工具（agent/mcp_sandbox_server.py）：只開放 sandbox 工具
            └─ HTTP Gateway 127.0.0.1:8765（sandbox/gateway.py，WSL 內 systemd 服務）
                 └─ incus exec + systemd-run（UID 10001、資源限制、hardening）→ runner.py
                      ├─ python-container：非特權 Incus Container
                      └─ python-vm：Incus VM（QEMU/KVM）
```

- 模型拿不到 Incus 管理權限、Host shell 或 token；token 由可信任的腳本保管。
- 兩台 sandbox 都是 2 vCPU、2 GiB、無網路卡、`/workspace`、Python 3.12.3。

## 四層實驗

| 層 | 內容 | 經 LLM | 規模 | 主程式 |
|---|---|---|---|---|
| L1 | 固定 workload（noop + 8 支），sandbox 常駐 | 否 | 3 輪 × 30 次 × 9 × 2 = 1,620 筆 | `scripts/rq1_bench.py` |
| L2 | Agent 解 9 題（A 固定 workload／B 資料分析／C HumanEval 各 3），sandbox 常駐 | 是 | 9 × 2 × 10 = 180 次 | `agent/run_batch.py` |
| L3a | 生命週期：建立 → 啟動 → 可以用 → 停止 → 刪除，同時 1／2／4 台 | 否 | 20 輪 + 暖機，300 筆 | `scripts/l3_lifecycle.py` |
| L3b | Agent 自己建立、使用、停止、刪除 sandbox | 是 | 3 × 2 × 5 = 30 次 | `agent/run_batch.py --mode lifecycle` |

兩種環境每層都跑相同的題目、相同的次數，只用固定種子把執行順序隨機交錯，以平衡 LLM 延遲與 Host 狀態隨時間的變化。

## 主要結果

| 指標（中位數） | Container | VM | VM ÷ C |
|---|---|---|---|
| Host CPU ÷ Guest CPU（L1） | 1.06–1.56 | 1.14–2.20 | 1.08–1.41 |
| Agent 端到端，環境常駐（L2） | 14.56 s | 14.89 s | 無顯著差異 |
| 建立 → 可以用，單台（L3a） | 3.25 s | 13.09 s | 4.0 |
| 開機 Host CPU（L3a） | 0.42 CPU-s | 8.45 CPU-s | 20 |
| Agent 自己管理環境的總時間（L3b） | 21.2 s | 33.8 s | 1.60（CI 1.29–1.90） |

圖表與完整數字見 [結果總整理](docs/rq1-results-summary.md)。

## 資料夾

```text
rq1/
├── agent/        Codex 執行器、MCP 工具伺服器、Plus 用量監控、AGENTS.md（L2 / L3b）
├── sandbox/      Gateway、Guest 端 runner、client
├── scripts/      安裝／provision、L1 量測、L3 golden image 與生命週期量測、Host 取樣、analyze_l1/l2/l3a/l3b
├── tasks/        20 題任務定義（A01–A08、B01–B06、C01–C06）與產生腳本；正式實驗使用其中 9 題
├── benchmarks/   固定 workload（w00–w11）與 HumanEval 資料集
├── examples/     呼叫 Gateway API 的範例
├── tests/        Gateway 單元測試
├── docs/         實驗計畫、各層結果、環境診斷、可行性報告、Sandbox 原型說明
└── results/      原始資料（CSV / JSONL）與 analysis/ 下的統計表和圖
```

正式資料：`results/l1-formal/`、`results/agent-l2-formal/`、`results/l3/l3a/`、`results/agent-l3b-formal/`。名稱含 `pilot` 或 `smoke` 的資料夾是試跑資料，不納入分析。

## 環境

| 項目 | 版本 |
|---|---|
| Host | Windows 11 → WSL2 Ubuntu 24.04（核心 6.18.58.1-microsoft，32 GiB，20 CPU） |
| Incus | 6.0.0，project `ai-sandbox`，儲存池 `aisandbox-dir`（dir） |
| Guest | Ubuntu 24.04、Python 3.12.3 |
| Agent | Codex CLI 0.177.4，以 ChatGPT Plus 登入（不用 API key） |
| 分析 | Python 3.13、numpy、pandas、scipy、matplotlib |

## 重現

以下命令都在 `rq1/` 目錄下執行。標示 **root（WSL）** 的是可信任管理者操作，不能交給模型。

**1. 建立環境（一次）**：先看 [docs/sandbox-prototype.md](docs/sandbox-prototype.md) 與 [docs/incus-feasibility.md](docs/incus-feasibility.md)。

```bash
# root（WSL）
python3 scripts/provision.py            # 建立 python-container / python-vm
python3 scripts/install_gateway.py      # 安裝 Gateway 與私密 token 對應
python3 scripts/issue_client_tokens.py  # 發給一般使用者的 scoped token（0600）
python3 scripts/l3_golden.py            # L3 用的 golden image
```

`agent/mcp_sandbox_server.py` 的 `TOKEN_DIR` 指向 WSL 使用者的 `~/.config/ai-sandbox`，換機器時要改成自己的路徑。

**2. 跑實驗**

```powershell
# L1（Windows；每輪前重開 WSL）
python -B scripts/rq1_bench.py --rounds 1 --repeats 30 --warmup 3 --seed 2026 --round-start 1 --out results/l1-formal
# L2
python -B agent/run_batch.py --repeats 10 --seed 2030 --out results/agent-l2-formal
# L3b
python -B agent/run_batch.py --mode lifecycle --tasks A01_primes,B01_groupby_sum,C05_fib4 --repeats 5 --seed 2033 --out results/agent-l3b-formal
```

```bash
# L3a，root（WSL）
python3 scripts/l3_lifecycle.py --rounds 20 --warmup 1 --levels 1,2,4 --variant golden --seed 2031
python3 scripts/l3_lifecycle.py --rounds 3 --warmup 0 --levels 1 --variant base --seed 2032
```

**3. 分析**

```powershell
python -B scripts/analyze_l1.py results/l1-formal
python -B scripts/analyze_l2.py results/agent-l2-formal
python -B scripts/analyze_l3a.py results/l3/l3a
python -B scripts/analyze_l3b.py results/agent-l3b-formal results/agent-l2-formal
```

統計使用的種子是固定的，重跑分析會得到相同的數字與圖。

## 安全注意

- Token 只存在 WSL 內的 root 0600 檔案與使用者 0600 檔案，**不進 Git**（`.gitignore` 已排除 `*.token`）。
- 模型只拿得到 sandbox 工具。L3b 的生命週期 API 只允許從 golden image、以固定規格建立 `l3b-*` 環境，每個 token 最多同時 4 台，只能操作自己建立的環境。
- L3 的量測只會建立、刪除 `l3-*` / `l3b-*` 環境，不動 `python-container` / `python-vm`。
