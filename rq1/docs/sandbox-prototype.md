# Sandbox 原型：Gateway 安裝、API 與驗收

已在本機 **WSL2 Ubuntu + Incus** 實際驗證 Container 與 KVM VM。兩者都能透過同一套本機 HTTP API 執行 Python；Agent 端只有 session execution token，沒有 Incus 管理權限。

```text
Trusted Agent Controller（Windows 或 WSL；保管模型 Key 與 session token）
    -> execute_python(code)
    -> HTTP Gateway，127.0.0.1:8765
    -> token 對應固定 session / instance
    -> Incus CLI / Unix API（只供可信任 Gateway / 管理腳本使用）
        -> python-container：非特權 Linux Container
        -> python-vm：QEMU/KVM VM，Guest Agent
            -> systemd transient service
            -> sandbox UID/GID 10001，/workspace
            -> Python 程式
```

目前是可執行的功能原型，不是對任意惡意程式碼提供完整安全保證的產品。實測證據與限制見 [實作驗收報告](incus-feasibility.md)。

## 已對齊的設定

| 項目 | Container / VM |
|---|---|
| Project | ai-sandbox |
| Ubuntu image | 同一發行版／建置批次：Ubuntu 24.04.5，20261203_07:42；兩種 image fingerprint 分別記錄 |
| Python | 3.12.3，同版 Ubuntu python3 / python3.12 套件 |
| Instance 配額 | 2 CPU、2 GiB RAM |
| 程式使用者／目錄 | UID/GID 10001，/workspace |
| 每次執行配額 | MemoryMax 512 MiB、TasksMax 64、CPUQuota 200%、單檔 16 MiB、64 個 file descriptors |
| 執行限制 | timeout 0.1–10 秒，預設 5 秒；stdout+stderr 原始輸出共 64 KiB |
| 權限 | NoNewPrivs=1；系統路徑唯讀、可寫工作區、私有暫存目錄 |
| 網路 | instance 網卡以 none 覆蓋，Guest 只有 loopback |
| Host 介面 | 沒有 Host 工作目錄或 Incus 管理 socket 掛載到 instance |

CPU 配額一致不代表已控制所有 benchmark 變因；尚未固定相同 Host CPU 核心。VM 是 8 GiB 虛擬磁碟，Container 的 dir storage 沒有同等總磁碟 quota。此版本不作公平磁碟效能或正式效能結論。

## 啟動與使用

以下第一個命令是可信任管理者操作，不是交給模型的工具。在一個 PowerShell 視窗保持此命令開啟，維持 WSL 與 Gateway 可用：

```powershell
wsl -d Ubuntu -u root --exec python3 <repo-in-wsl>/rq1/scripts/serve.py
```

`serve.py` 會啟動 Incus 與 Gateway，檢查 HTTP health，並以前景命令維持 WSL。Ctrl+C 只離開這個維持連線的命令，不刪除實例。Gateway 未另外 enable 開機自動啟動；WSL 沒有前景命令時可能結束，因此不能只依賴背景 systemd 服務保持可連線。

實例目前保持 RUNNING。若之後被手動停止，先由可信任管理者檢查，再啟動對應實例並等待 VM Agent；不要重跑 bootstrap 或 create 覆蓋目前資源：

```powershell
wsl -d Ubuntu -u root --exec incus --project ai-sandbox list
# 只在目標顯示 STOPPED 時執行相應的一行：
wsl -d Ubuntu -u root --exec incus --project ai-sandbox start python-container
wsl -d Ubuntu -u root --exec incus --project ai-sandbox start python-vm
```

在另一個 PowerShell 呼叫 API（普通 WSL 使用者；不使用 root）：

```powershell
wsl -d Ubuntu --exec python3 <repo-in-wsl>/rq1/examples/call_api.py --runtime container
wsl -d Ubuntu --exec python3 <repo-in-wsl>/rq1/examples/call_api.py --runtime vm

# 同一份程式分別交給兩個 sandbox：
wsl -d Ubuntu --exec python3 <repo-in-wsl>/rq1/examples/call_api.py --runtime container --file <repo-in-wsl>/rq1/examples/primes.py
wsl -d Ubuntu --exec python3 <repo-in-wsl>/rq1/examples/call_api.py --runtime vm --file <repo-in-wsl>/rq1/examples/primes.py
```

Windows 原生 Python 也已測試成功。在本專題目錄執行：

```powershell
python -B examples/call_api.py --runtime container --token-file '\\wsl.localhost\Ubuntu\home\<wsl-user>\.config\ai-sandbox\container.token'
python -B examples/call_api.py --runtime vm --token-file '\\wsl.localhost\Ubuntu\home\<wsl-user>\.config\ai-sandbox\vm.token'
```

若執行環境的沙箱不允許存取 WSL UNC 私密檔案，需要正常批准讀取；不要放寬檔案權限或把 token 複製到公開／可提交的檔案。

## API 合約與 Agent 接法

```http
POST http://127.0.0.1:8765/v1/execute
Authorization: Bearer <session execution token>
Content-Type: application/json

{"code":"print('hello')","timeout_seconds":5}
```

兩個 token 分別固定對應 Container 與 VM。API 不接受 runtime、instance、shell、user、Host 路徑等控制欄位，這些都是可信任管理者的責任。每個 session 同時最多一個執行；忙碌時回 HTTP 409。

回應欄位：

```json
{
  "stdout": "hello\n",
  "stderr": "",
  "exit_code": 0,
  "termination_reason": null,
  "runtime": "container",
  "session_id": "container-demo",
  "guest_execution_seconds": 0.01,
  "host_tool_latency_seconds": 0.12
}
```

上面只展示欄位格式，時間是示意值；真實輸出在 results。Python 程式出錯仍回 HTTP 200，使用非零 exit_code 與 stderr 表達；逾時／輸出過量用 termination_reason 表達。輸入錯誤用 400/413、token 錯誤用 401、執行基礎設施失敗用 502。

可信任 Controller 內可使用 [sandbox/client.py](../sandbox/client.py)：

```python
from pathlib import Path
from sandbox.client import execute_python

# 固定由 Controller 配置 backend；credential 不放入模型 prompt 或 sandbox。
token = (Path.home() / '.config/ai-sandbox/container.token').read_text().strip()

def agent_execute_python(code: str):
    return execute_python(code, token=token, timeout_seconds=5)
```

只把 `agent_execute_python(code)` 暴露成模型工具。不要把 Python Controller 的任意 Host 執行能力、root shell 或 Incus CLI 暴露給模型。目前沒有接外部模型 API，也不需要模型 Key 才能驗證 sandbox。

Token 在 WSL 的位置：

- Gateway 私密映射：`/var/lib/ai-sandbox/sessions.json`，root-only 0600。
- 可信任 Controller（WSL 一般使用者）：`~/.config/ai-sandbox/container.token`、`vm.token`，0600；父目錄 0700。
- 模型只傳 code，credential 由可信任 Controller 加到 HTTP header；token 不放入 Git、結果檔或 Guest。

## 驗收與紀錄

```powershell
python -B tests/test_gateway.py
wsl -d Ubuntu -u root --exec python3 <repo-in-wsl>/rq1/scripts/smoke_test.py
```

第二個命令是可信任驗收程式，讀 root-only mapping 來測試兩個 backend；日常 Controller 不需要這項權限。smoke test 會在兩個 `/workspace` 中寫入受控測試檔案，使用相同檔名驗證隔離；這兩個目錄目前是 demo/test 工作區，尚非每次請求新建的乾淨環境。

- [results/smoke-results.json](../results/smoke-results.json)：最後完整驗收的 32 筆結果。
- [results/rq1-smoke.csv](../results/rq1-smoke.csv)：各三次相同質數 workload，僅 smoke test。
- [results/environment-after.json](../results/environment-after.json)：版本、設定、映像 fingerprint、runner 雜湊與 QEMU KVM fd 證據。
- [results/provision.jsonl](../results/provision.jsonl)：建立／準備命令、stdout、stderr、退出碼。
- [docs/environment-diagnosis.md](environment-diagnosis.md)：安裝前 Phase 0 歷史報告。

下一步才是動態 session create/destroy、reset/snapshot、總儲存 quota、完整 RQ1 數據與圖表、RQ2/RQ3，以及真正的 LLM tool-calling demo。
