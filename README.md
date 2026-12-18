# AI Agent Sandbox：Incus Container vs Incus VM

**Evaluating Container-Based and VM-Based Sandboxes for LLM Agents: Performance, Isolation, and Recovery**

期末專題。比較 **Incus Container** 與 **Incus VM** 作為 LLM Agent 隔離執行環境的取捨。

## 專題在做什麼

LLM Agent 會自己產生並執行程式，程式錯誤或 Prompt Injection 攻擊都會直接落在執行環境上，因此需要一個能限制、能量測、也能快速恢復的 Sandbox。研究情境是：Agent 接收資料分析等任務，產生 Python 程式，交給 Sandbox 執行，再取回結果。

一般認知是 Container 啟動快、資源省，VM 的隔離邊界較硬。但這些取捨缺少在同一情境下的量化比較：

- 成本差多少？
- 擋不擋得住 Agent 實際會做的事？
- 壞掉後多快能恢復？

本專題從三方面量化這些取捨。兩種環境都由 Incus 以同一套 CLI／API 管理，上層的實驗腳本、工作負載與量測方式完全相同，**只差最底層的隔離技術**。這裡的 Container 指 Incus Container（LXC），不是 Docker container。

| | Incus Container | Incus VM |
|---|---|---|
| 隔離邊界 | namespace + cgroup | Hypervisor（QEMU/KVM） |
| Kernel | 與 Host 共用 | 自己的 guest kernel |
| 一般認知 | 啟動快、資源省，但 kernel 本身是攻擊面 | 邊界較硬，但啟動與記憶體成本較高 |

## 研究問題

| RQ | 問題 | 主要測試 | 指標 | 資料夾 |
|---|---|---|---|---|
| RQ1 效能 | VM 與 Container 的執行成本差多少？ | 啟動、Python CPU／I/O／資料處理工作負載、Agent 端到端 | Startup Time、Execution Time、Host RAM／CPU、Total Latency | [`rq1/`](rq1/) |
| RQ2 隔離 | 能否限制未授權操作與失控工作負載？ | Prompt Injection、受控存取探針、網路／CPU／RAM 限制 | 誘導率、未授權操作成功率、合法任務成功率 | [`rq2/`](rq2/) |
| RQ3 恢復 | 失敗或被修改後，能否快速、乾淨地恢復？ | Task Crash、Timeout、State Contamination、Snapshot／重建 | Recovery Time、Reset Success Rate、State Cleanliness | [`rq3/`](rq3/) |

完整計畫見 [期末專題計畫書](docs/AI-Agent-Sandbox-期末專題計畫書.pdf)。

預期結論不是單一贏家，而是依任務目的取捨：短而頻繁的 Agent 任務適合 Container；執行不可信程式、需要更硬的隔離邊界時，值得付 VM 的成本。

## Repo 結構

```text
.
├── README.md          專題總覽（本文件）
├── docs/              共用文件：期末專題計畫書
├── rq1/               RQ1 效能：程式、任務、原始資料、分析與結果
├── rq2/               RQ2 隔離（由負責組員上傳）
└── rq3/               RQ3 恢復（由負責組員上傳）
```

每個 RQ 的資料夾各自獨立，有自己的 README、程式與結果。三位組員各自在自己的 Incus Server 上跑實驗，不採用 Central Management。

---

## RQ1：效能

> 詳細說明與重現方式見 [`rq1/README.md`](rq1/README.md)；總整理見 [`rq1/docs/rq1-results-summary.md`](rq1/docs/rq1-results-summary.md)。

**問題**：同一個 AI Agent 把工作環境放在 Container 或 VM，對工作時間與資源有什麼影響？

**做法**：Agent（Codex CLI，模型 `gpt-6.2-sol`，reasoning medium）只能透過我們定義好的 MCP 工具與 Gateway API 操作 sandbox。除了 sandbox 種類以外，腳本、prompt、模型、工具全部固定。量測分外層與內層：

- 外層（Host）：Container 讀 cgroup，VM 讀 QEMU 程序。
- 內層（Guest）：rusage 與 systemd unit 的 cgroup。

| 層 | 內容 | 經 LLM | 規模 |
|---|---|---|---|
| L1 | 固定程式（noop + 8 支 workload），sandbox 常駐 | 否 | 1,620 筆 |
| L2 | Agent 端到端解 9 題（固定 workload／資料分析／HumanEval），sandbox 常駐 | 是 | 180 次 |
| L3a | 生命週期：建立 → 啟動 → 可以用 → 停止 → 刪除，同時 1／2／4 台 | 否 | 300 筆 |
| L3b | Agent 自己建立、使用、停止、刪除 sandbox | 是 | 30 次 |

**主要結果**（中位數，VM vs Container）：

| 指標 | Container | VM | 差異 |
|---|---|---|---|
| 純計算時間（L1） | 基準 | 快 3–6% | 差距小 |
| Host CPU ÷ Guest CPU（L1） | 1.06–1.56 | 1.14–2.20 | VM 高 8–41% |
| Agent 端到端，環境常駐（L2） | 14.6 s | 14.9 s | 無顯著差異（sandbox 只占約 1%） |
| 建立 → 可以用，單台（L3a） | 3.3 s | 13.1 s | 4× |
| 同時開 4 台，整批可以用（L3a） | 3.6 s | 28.5 s | 8× |
| 開機用掉的 Host CPU（L3a） | 0.42 CPU-s | 8.45 CPU-s | 20× |
| 閒置 Host 記憶體（L3a） | 28 MiB | 409 MiB | 定義不同；統一定義下約 2–3× |
| Agent 自己管理環境的總時間（L3b） | 21.2 s | 33.8 s | 1.6×（+12.6 s，p < 0.001） |

**結論**：sandbox 已開好時，選哪一種不影響 Agent 等多久，VM 的代價在 Host 資源。一旦建立與啟動算進工作流程，VM 明顯較慢，差距幾乎全部來自生命週期。計畫書的 H1（Container 啟動與 Host RAM 明顯較低）獲得支持。H2 大致支持：純計算差距小，但「I/O 差距較大」在 file_io 上沒有觀察到。

**主要限制**：
- 實驗在 Windows 11 → WSL2 → Incus 6.0 上進行，VM 是巢狀虛擬化。
- 儲存池使用 `dir`，沒有寫入時複製。
- L2 每格 n = 10，L3b 每格 n = 5。

---

## RQ2：隔離

（由負責組員補上）

## RQ3：恢復

（由負責組員補上）
