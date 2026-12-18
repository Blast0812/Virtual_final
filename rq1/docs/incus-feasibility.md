# Incus Container / VM / Python API 實作驗收

日期：2026-12-04。使用者已明確核准由 Phase 0 進入安裝、建立 VM / Container 與 Python API，並確認工具為 `execute_python(code)`，不是 Windows .exe 或任意二進位上傳。

## 結論

**本機 WSL2 可實際執行 Incus 非特權 Container 及 QEMU/KVM VM；兩者均已透過本機 HTTP API 執行 Python 成功。**

這次已超越「/dev/kvm 存在」的檢查：VM Agent 有回應、Guest 有獨立 Linux 核心、Python 程式有真實輸出；QEMU 程序的 fd 也實際包含 `/dev/kvm`、`anon_inode:kvm-vm` 與 kvm-vcpu。

普通 WSL 使用者 blastb（未加入 incus / incus-admin 群組）以及 Windows Python client 均能使用 scoped token 呼叫 API。沒有把 Incus 管理權交給 Agent 或程式執行使用者。

## 已建立的資源與邊界

| 資源 | 值 |
|---|---|
| Incus | 6.0.0-1ubuntu0.3，Client / Server 6.0.0 |
| QEMU | 1:8.2.2+ds-0ubuntu1.20 |
| Host | Windows → WSL2 Ubuntu 24.04.4，6.18.58.1-microsoft-standard-WSL2 |
| 專題 project | ai-sandbox |
| Storage | aisandbox-dir，dir driver，位於 WSL ext4 /var/lib/incus |
| 準備用 bridge | aisbx0，10.147.147.1/24 NAT，IPv6 none |
| Container | python-container，非特權，RUNNING |
| VM | python-vm，QEMU/KVM，RUNNING |
| CPU / RAM | 各 limits.cpu=2、limits.memory=2GiB |
| Guest release | 兩者均 Ubuntu 24.04.5，image build 20261203_07:42 |
| Python | 兩者均 3.12.3；python3 3.12.3-0ubuntu2.1 |
| Container kernel | 6.18.58.1-microsoft-standard-WSL2（共用 Host） |
| VM kernel | 6.8.0-151-generic（獨立 Guest） |
| Guest execution user | sandbox，UID/GID 10001，無 sudo 群組 |
| Gateway | WSL 127.0.0.1:8765，本機 scope，systemd service ai-sandbox-gateway |
| Windows 連線 | health 與兩個 authenticated Python calls 均測試成功 |

Image fingerprints：

```text
Container: afa7339f0b6fd83819cba8bf95d0a17911c0ac4ce3eac126fbe7c71981e5cd63
VM:        996232ec0700b2ce79b9fb473948656c58942841c4b47780faeb3ac1ab88206d
```

它們是同批次不同類型的映像，不能宣稱兩個 rootfs 的每個檔案完全相同。Python 的套件版本與工作負載則已對齊。完整 package/config/hash 證據見 `../results/environment-after.json`。

### 權限與 API

- 可信任管理腳本負責建立、啟動、等待 exec/Agent、安裝 runner、收集配置；不由模型指定 Incus 管理操作。
- HTTP session token 固定對應一台 instance，不接受 caller 自選 instance/user/shell 等欄位。
- Guest 執行為 systemd transient service，MemoryMax 512 MiB、TasksMax 64、CPUQuota 200%、單檔 LimitFSIZE 16 MiB、LimitNOFILE 64。
- API code 最多 24000 UTF-8 bytes；JSON request 最多 32768 bytes；timeout 0.1–10 秒；合計最多擷取 65536 原始 stdout/stderr bytes。
- 可寫 `/workspace`，系統目錄在執行服務中唯讀；有私有暫存空間。
- NoNewPrivs 由低權限 runner 設定並讀回驗證，不只相信 systemd 宣告。
- 套件準備後移除兩個 instance 的網卡，兩邊程式內皆只看到 `lo`。
- 沒有掛載 Windows/WSL Host 目錄或 Incus Unix 管理 socket 到 Guest。Guest 看不到 `/mnt/c/Users` 或 `/var/lib/incus/unix.socket`。
- 執行逾時、輸出超限會終止子程序；systemd KillMode=control-group 清除殘留 descendants。實測另起 process group 的 child 亦未留下延遲寫入 marker。
- 模型 Key 與 session token 留在可信任 Controller；不注入 Guest。

## 真實驗收結果

`scripts/smoke_test.py` 最後完整執行通過：**32 筆驗收紀錄、6 筆固定 workload 數據**，另測試 invalid token 回 401。`tests/test_gateway.py` 的 4 個邊界測試亦通過。

每個 backend 都通過：

1. 拒絕 caller 指定 instance、不合法 timeout、過長 code。
2. Hello stdout、空 stderr、exit_code=0。
3. UID/GID=10001、cwd=/workspace、同版 Python。
4. 程式實際 cgroup memory.max=536870912、pids.max=64、NoNewPrivs=1。
5. 無 Host 掛載／Incus socket；只存在 loopback 網路介面。
6. workspace 可以寫；/etc 寫入被唯讀檔案系統拒絕。
7. Python ValueError 以 stderr 與非零 exit_code 回傳。
8. 相同質數程式各三次都得到 9592。
9. 0.5 秒 timeout 可終止 sleep(10)；大量輸出在 64 KiB 停止。
10. descendants 清理與同名工作檔在兩個 workspace 中的隔離。

Hello 的兩邊實際 stdout：

```text
Hello from AI Agent Sandbox
```

普通帳號 Controller 的實際 API 呼叫亦得到：

```json
{"stdout":"{\"primes_below_100000\": 9592, \"guest_compute_seconds\": 0.06819351799998685}\n","stderr":"","exit_code":0,"runtime":"container"}
{"stdout":"{\"primes_below_100000\": 9592, \"guest_compute_seconds\": 0.06679148399999235}\n","stderr":"","exit_code":0,"runtime":"vm"}
```

上面為實際 JSON 的欄位節錄。完整驗收輸出、耗時與 termination_reason 在 `../results/smoke-results.json`。

### 三次質數 smoke workload

| Runtime | guest_compute_seconds（各次） | host_tool_latency_seconds（各次） |
|---|---|---|
| Container | 0.062080 / 0.062881 / 0.063295 | 0.219725 / 0.293305 / 0.246010 |
| VM | 0.059682 / 0.060045 / 0.060169 | 0.172517 / 0.163860 / 0.160574 |

**這些僅證明固定程式可執行與量測欄位可收集，不支持「VM 比 Container 快」的研究結論。** 每個只有三次、未固定核心／Host 背景工作，且 Guest 核心、底層儲存方式與服務啟動路徑不同。

測量定義：

- guest_compute_seconds：固定程式內包住質數迴圈的時間。
- guest_execution_seconds：Guest runner 啟動 Python、收集輸出到退出的時間。
- host_tool_latency_seconds：Gateway 內 Incus exec + systemd service + Guest execution 的時間；不包含 Controller→HTTP 的完整 round trip。
- create-to-exec-ready.jsonl 的 Container 22.7528 秒包含 image download；VM 6.3456 秒是補齊套件後的重啟，不含 image download。兩者**不能當成公平 cold startup 比較**，也不包含之後使用者／runner 準備。

## 遇到的問題與修正

1. 最小 `--no-install-recommends` 安裝漏掉 Ubuntu 分拆的 QEMU SPICE 模組；VM 啟動明確報 `There is no option group 'spice'`。補裝 qemu-system-modules-spice（含其 OpenGL 等依賴），未更動安全設定。
2. VM 執行但 Guest Agent 未回應，原先等待 240 秒失敗。補裝 host incus-agent 套件後，正常關機並重啟這台新建 VM，Agent 才可用。沒有刪除／重建 VM。
3. `config device override eth0 type=none` 保留了 NIC 欄位而驗證失敗。修正為 instance-level `eth0: {type: none}` 覆蓋 profile NIC，兩個 Guest 的 routes 為空、介面只剩 lo。
4. WSL 在沒有前景命令時結束，使背景 Gateway 正常停止。新增 `serve.py` 保持 WSL attached；沒有修改 `.wslconfig`、安全功能或為此要求 Hyper-V 停用。
5. 實測 Container 內 NoNewPrivs 原先仍為 0，即使 systemd 設定 NoNewPrivileges=yes。改由 runner 明確 prctl 設定／驗證；失敗即不執行。兩邊最後都為 1。沒有放寬驗收條件。
6. Windows client 最初讀取 WSL UNC token 被 Codex filesystem sandbox 拒絕，經正常批准後成功；沒有將 token 檔案改為公開讀取。

Provision 命令 stdout/stderr 與退出碼在 `../results/provision.jsonl`。NoNewPrivs 的失敗已在本報告記錄；`smoke-results.json` 是最後成功 run，`smoke-history.jsonl` 自加入後持續追加紀錄。沒有把失敗的 run 當作成功。

## 仍存在的限制

- WSL Host AppArmor 仍未啟用；本次沒有停用它，也沒有為啟動 Container 加入 privileged/unconfined 等繞過設定。Container 的安全性不能等同標準啟用 AppArmor 的 Ubuntu。
- 沒有紅隊／escape 測試，不宣稱可抵禦任意惡意程式碼。
- Gateway 是 stdlib http.server 的本機原型，不應公開至 LAN/Internet；不提供 production hardening、TLS、配額計費或完整多租戶生命週期。
- 每個 backend 是一個持續存在的 demo session，工作區在呼叫間保留。還沒實作每個任務自動 create/destroy、乾淨 reset、snapshot recovery、token 撤銷／輪替。
- dir storage 沒有 Container 總磁碟 quota。單檔 16 MiB 不能限制大量檔案的總量；Guest 暫存、工作區及 Host C: 容量仍須監控。
- 相同 CPU/RAM 配額不代表相同 Host 實體核心；正式 RQ1 需控制核心／背景負載與 Host RAM 量測，增加重複次數，記錄 storage 並區分 startup/compute/tool latency。
- 目前資料全在 C: 中的 WSL ext4，檢查後 C: 約剩 83 GiB；沒有移動／刪除發行版。D: 仍約 954 GiB 可用。
- 沒有真正的 LLM API／Ollama 接線，也沒有使用模型 Key。Agent 可直接套用已測試的 Python client/tool function。
- 目前產出的是 rq1-smoke.csv，不是正式 rq1.csv 或最終圖表；沒有執行正式 RQ2/RQ3。

## 下一步

保持 Incus 路線。先用目前 API 接上可信任 Controller 的 tool function；根據專題分工再補動態 session/reset、總儲存限制與固定 benchmark。正式效能／隔離研究仍優先使用原生 Linux/KVM Host，或在報告明列 WSL 的虛擬化層與 AppArmor 限制。

## 參考

- [Incus Ubuntu 安裝與 QEMU 需求](https://linuxcontainers.org/incus/docs/main/installing/)
- [Incus exec](https://linuxcontainers.org/incus/docs/main/reference/manpages/incus/exec/)
- [Incus 安全說明](https://linuxcontainers.org/incus/docs/main/explanation/security/)
- [WSL systemd 與生命週期](https://learn.microsoft.com/en-us/windows/wsl/systemd)
