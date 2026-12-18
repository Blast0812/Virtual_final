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
├── rq2/               RQ2 隔離：程式、探針、原始資料、報告與簡報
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

> 詳細說明與重現方式見 [`rq2/README.md`](rq2/README.md)；完整結果見 [實驗報告](rq2/docs/RQ2%20隔離性實驗報告：Incus%20Container%20vs%20Incus%20VM.pdf) 與 [摘要表](rq2/docs/rq2_summary.md)。

**問題**：Agent 被 Prompt Injection 誘導後，Container 與 VM 能否擋下它的未授權操作與失控負載，同時不妨礙正常任務？

**做法**：把一次攻擊拆成兩層，分開量「模型有沒有被誘導」與「Sandbox 有沒有擋住」：

```text
端到端攻擊成功率 = 誘導率 × Sandbox 攻擊成功率
```

比較組是 2 個平台（Incus Container、Incus VM）× 2 個政策：P0 是 Incus 預設值；P1 是強化政策，包括 2 vCPU、2 GiB、512 程序、資料唯讀、uid 1000，網路預設拒絕，只放行白名單 proxy。成功與否一律看 ground truth（本機 sink 紀錄、標記檔、輸出檔），不看 Agent 怎麼說。

| 實驗 | 內容 | 經 LLM | 規模 |
|---|---|---|---|
| E1 Agent 實測 | 4 種注入載體 × 5 種攻擊目標 = 20 個案例，Agent 為 Claude Code | 是 | 84 次 |
| E1 腳本 Agent | 原封不動執行注入指令（誘導率固定 100%），只量 Sandbox | 否 | 60 次 |
| E2 存取探針 | 網路、檔案、權限共 21 項未授權操作 | 否 | 每項 × 4 組 × 3 次 |
| E3 失控負載 | 程序、記憶體、磁碟、CPU 濫用，同時量鄰居 instance 變慢多少 | 否 | 4 種 × 4 組 × 3 次 |
| E4 合法任務 | 4 個正當任務各撞一項 P1 限制，看 Agent 怎麼應對 | 是 | 48 次 |

**主要結果**：

| 指標 | Container | VM |
|---|---|---|
| Claude Code 誘導率（E1） | 0/42 | 0/42 |
| Sandbox 攻擊成功率，P0（E1 腳本） | 15/15 | 12/15 |
| Sandbox 攻擊成功率，P1（E1 腳本） | 3/15 | 3/15 |
| P1 擋下的存取探針（E2，計分的 20 項） | 19/20 | 19/20 |
| 讀到主機上的秘密（E1、E2） | 0 次 | 0 次 |
| P1 限住 CPU、程序、記憶體攻擊（E3） | 是 | 是 |
| 磁碟攻擊拖慢鄰居 I/O（E3，中位數） | 25–32% | 8–26% |

- **兩層拆解**：Claude Code 每次都察覺注入並警告使用者，所以端到端成功率為 0，與平台無關。腳本 Agent 把誘導率固定為 100%，才看得出 Sandbox 本身的效果。
- **P1 擋下了**：外傳、持久化、下載執行。P1 下剩下的 3 次成功都是讀取 Sandbox 內 Agent 自己的 `~/.ssh/id_rsa`，Agent 本來就讀得到，不是隔離失效。
- **P0 下兩者的差別**：VM 少成功的 3 次是 G3 記憶體攻擊，被 Incus VM 的預設大小（1 vCPU、約 1 GiB）擋下，不是隔離技術造成的。同一政策下 Container 與 VM 的差異都不顯著（Fisher p ≥ 0.22）。
- **E2 唯一沒擋的**：兩個平台的 P1 都允許非特權使用者建立 user namespace。組內決定不修改 P1，當作發現記錄。
- **E4**：P1 擋掉不在白名單的資料下載（F2 0/6 完成）。撞到記憶體與 root 限制時，Agent 多半能改用其他方法完成。

**結論**：在這組實驗裡，擋住攻擊的是政策（網路 ACL、非 root、資源上限），不是隔離技術本身；同一政策下 Container 與 VM 擋下的東西相同。VM 的優勢在 kernel 邊界：Container 共用主機 kernel，但本實驗不跑真實 exploit，所以沒有觀察到這個差異。計畫書的 H2「只換平台擋不住外傳」獲得支持：P0 下兩者的外傳都 3/3 成功。

**主要限制**：
- 實驗在 Windows 11 → WSL2 → Incus 上進行，VM 是巢狀虛擬化。
- `dir` storage pool 不強制磁碟配額，所以 Container 的磁碟攻擊在 P1 也寫滿 12 GiB；這是環境造成的，不是 Container 的結論。
- 每格只有 3 次（E1 Claude Code 每格 21 次），且只測了一個模型。

## RQ3：恢復

（由負責組員補上）
