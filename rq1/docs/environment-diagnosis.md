# Phase 0：WSL2 / Incus 環境診斷

檢查日期：2026-12-04（Asia/Taipei）。依據 `AI_Agent_Sandbox_Codex_Handoff.md` 第 10 節執行。

## 結論

**建議保留 Incus，先在現有 WSL2 Ubuntu 做功能原型；正式 RQ1 / RQ2 優先使用原生 Linux/KVM Host。**

- Container：OS、systemd、cgroup v2、namespaces、seccomp 的基礎條件存在，可以進入安裝與 smoke test；尚未驗證 Incus Container 啟動。
- VM：已看到 VMX、KVM 模組、`/dev/kvm`，且 root 的 `KVM_GET_API_VERSION` 回傳 **12**。可以進入 Incus VM 的安裝驗收，但未執行 `KVM_CREATE_VM`、QEMU 或 Incus VM，不能宣稱已成功運行。
- 隔離限制：AppArmor 編譯支援存在，但當前未啟用、服務 inactive。不能將此環境的 Container 隔離結果視為標準 Ubuntu + AppArmor 的結果。
- 儲存限制：Ubuntu 的 ext4.vhdx 在 **C:**；Guest 顯示約 951 GiB 可用是虛擬檔案系統空間，不能當成主機實際可用空間。C: 僅約 86 GiB 可用。

## 操作範圍與變更紀錄

1. 起始專題目錄只有交接文件，沒有既有 Python / Incus 實作檔案。未覆蓋交接文件。
2. 依使用者要求下載 `DietrichGebert/ponytail` 的單一 skill 至 `.agents/skills/ponytail/SKILL.md`，已讀取並採 full 模式。沒有安裝 plugin 或 hooks，也沒有修改全域 Codex 設定。
3. 起始 WSL Ubuntu 與 podman-machine-default 均為 Stopped。透過正常批准流程啟動 Ubuntu 並執行診斷；啟動可造成服務正常啟動與日誌寫入，並非離線磁碟鑑識。未啟動 Podman 發行版。
4. 只查詢 Guest 與主機資料；未安裝套件、刷新 apt 索引、載入模組、改權限、改 Windows 安全功能、改 WSL 設定或建立 VM / Container。
5. 為區分權限與 KVM 能力，先以一般使用者查詢，再以 WSL 既有 root 身分查詢 API；未修改群組或裝置模式。
6. 未關閉／重啟 WSL，亦未啟動、恢復、修改任何 VirtualBox VM。
7. 本次新增本報告；停止於 Phase 1 安裝前。

## 實測結果

| 項目 | 實測值 |
|---|---|
| WSL 版本 | 3.0.5.0 |
| WSL 發行版 | Ubuntu：版本 2、初始 Stopped；podman-machine-default：版本 2、初始 Stopped |
| Windows | WSL 版本輸出顯示 10.0.26300.9974 |
| 使用者 `.wslconfig` | `C:\Users\User\.wslconfig` 不存在 |
| Ubuntu | Ubuntu 24.04.4 LTS (Noble Numbat) |
| 核心 | 6.18.58.1-microsoft-standard-WSL2 |
| PID 1 | systemd |
| systemd 健康 | `running`；failed units：0 |
| `/etc/wsl.conf` | `[boot] systemd=true`；`[user] default=blastb` |
| Python | `/usr/bin/python3`，3.12.3 |
| Incus | `command -v incus` 無輸出；dpkg 無 incus / incus-base / incus-client 套件 |
| QEMU | dpkg 無 qemu-system-x86 / qemu-system-common 套件 |
| LXCFS | dpkg 無 lxcfs 套件 |
| AppArmor 套件 | 4.0.1really4.0.1-0ubuntu0.24.04.5 |
| AppArmor 實際狀態 | `/sys/module/apparmor/parameters/enabled` = `N`；服務 `inactive` |
| securityfs | `findmnt -t securityfs` 無掛載輸出；`/sys/kernel/security/lsm` 不存在，無法據此列出 active LSM |
| CPU | x86_64，Intel Core Ultra 7 265K，20 logical CPUs |
| Hypervisor | Microsoft；lscpu 顯示 full virtualization、VT-x |
| CPU flags | 存在 vmx、ept、vpid |
| KVM 模組 | kvm_intel、kvm、irqbypass 已載入 |
| `/dev/kvm` | 字元裝置 major 10 / minor 232，root:kvm，模式 0660 |
| 一般帳號 | blastb，UID/GID 1000；有 sudo 群組，無 kvm 群組 |
| 一般帳號 KVM API | PermissionError: [Errno 13] Permission denied: '/dev/kvm' |
| root KVM API | **12** |
| Guest RAM | free -h 顯示 total 30 GiB、available 28 GiB，swap 8 GiB |
| 根檔案系統 | `/dev/sdd`，ext4，rw；1007G total、5.6G used、951G available |
| C: | df -h 顯示 953G total、86G available、92% used |
| D: | df -h 顯示 954G total、954G available、133M used |
| cgroup | cgroup2，rw、nsdelegate |
| cgroup controllers | cpuset cpu io memory hugetlb pids rdma |
| Probe 的 seccomp 狀態 | Seccomp=0、Seccomp_filters=0、NoNewPrivs=0；僅是診斷 shell 狀態，不代表將來 Container 的政策 |

核心 `/proc/config.gz` 的選取輸出：

```text
CONFIG_CGROUPS=y
CONFIG_MEMCG=y
CONFIG_NAMESPACES=y
CONFIG_USER_NS=y
CONFIG_PID_NS=y
CONFIG_NET_NS=y
CONFIG_KVM=m
CONFIG_SECCOMP=y
CONFIG_NF_TABLES=y
CONFIG_BRIDGE=m
CONFIG_VETH=y
CONFIG_OVERLAY_FS=y
CONFIG_SECURITY_SELINUX=y
CONFIG_SECURITY_APPARMOR=y
```

編譯設定不等於功能已啟用或已通過實際使用測試，例如 AppArmor 與 bridge。

### 套件來源（本機 apt 快取，未 apt update）

| 套件 | Installed | Candidate |
|---|---|---|
| incus | none | 6.0.0-1ubuntu0.3 |
| qemu-system-x86 | none | 1:8.2.2+ds-0ubuntu1.16 |
| lxcfs | none | 5.0.4-1 |

Incus / QEMU 快取來源是 Ubuntu noble、noble-updates、noble-security；候選版本不是即時線上最新保證。正式安裝前才刷新索引並確認實際依賴。不能把 upstream main 的版本需求直接套用到 Ubuntu 打包的 Incus 6.0。

### WSL 儲存位置

Windows HKCU 的 Lxss 註冊資訊顯示 Ubuntu BasePath：

```text
C:\Users\User\AppData\Local\wsl\{f7e24e54-e7db-422b-9ba4-36259140c660}
```

其中 `ext4.vhdx` 的檔案長度約 7.41 GiB。這是檔案長度，未測量 NTFS 實際配置區塊。

Incus instance 磁碟與量測工作目錄應放 Linux ext4 檔案系統；不能因 D: 空間大就直接將 `/mnt/d` 的 Windows 檔案系統視為等價的 Linux storage。建議另階段規劃 WSL VHDX 移至 D:，需先備份與停止發行版，核准前不執行；本次沒有 export/import、move 或 unregister。

## 管理方案比較與建議

| 方案 | 同時管理 VM / Container | 對本專題的建議 |
|---|---|---|
| WSL2 Ubuntu + Incus | 同一 CLI/API；本機基礎條件已驗證，instance 啟動未驗證 | **目前優先的開發原型路線**，保留 Windows、Hyper-V、VBS、HVCI |
| 原生 Ubuntu + Incus | 同一 CLI/API，QEMU/KVM 與 Linux Container | **正式效能與隔離實驗首選**；仍需實測該 Host，不能宣稱其他機器已可用 |
| 遠端原生 Linux + Incus | Windows / WSL 作 client，Linux server 管理兩種 instance | 若有現成伺服器很適合；需確認 KVM、儲存及權限；延遲須獨立量測 |
| 專用主機 Proxmox VE | 同一 Web UI / API 管理 KVM VM 與 LXC Container | 適合重視 Web 管理且有額外主機；需更換 Manager backend，三人小型專題未必值得；不是安裝到 WSL 的直接替代 |
| Docker/Podman + VirtualBox | 分別管理，需自行統一兩套 backend | 增加控制與實驗變因，現階段不優先；Docker Engine Container 亦不等同 Incus System Container |
| VirtualBox Ubuntu + Incus | Incus 可統一，但 VM 仍依賴 Nested KVM | 交接文件中的歷史 VMX=0 問題未重驗；本次 WSL KVM 證據較好，不優先 |

Incus 本來就符合交接文件的 create / wait_ready / execute / metrics / reset / destroy 管理需求。現階段沒有證據需要更換它。Proxmox 是替代管理平台，不會自動排除巢狀虛擬化限制；其 bare-metal installer 會使用整台伺服器並清除所選磁碟資料，不能當成不影響現有 Windows 的一般應用程式安裝。

建議開發架構：

```text
Windows（保留現有安全功能）
  -> WSL2 Ubuntu 24.04.4（systemd，KVM API 已驗證）
      -> Incus（尚未安裝）
          -> 非特權 Container（待驗收）
          -> QEMU/KVM VM（待驗收）
```

## 安全與效能限制

- AppArmor 未啟用：這不是本次操作停用的結果。現況可評估功能原型，但不能宣稱完整隔離；本次不嘗試修核心、安全政策或以特權 Container 繞過問題。
- WSL 已掛載 `/mnt/c`、`/mnt/d`。將來不能把這些路徑、Host 機密或 Incus socket 掛給 Agent；Gateway/Manager 與 daemon 保持可信任邊界。
- Incus 管理權限應只給可信任控制端，不能給 LLM 或 sandbox 使用者。一般帳號缺 kvm 群組不代表 daemon 不可用，也不構成現在 chmod /dev/kvm 的理由。
- KVM API 12 只證明可開啟並查詢 KVM 子系統。未建立 VM、未執行 vCPU、未驗證 Incus Guest Agent。
- 未驗證 bridge/NAT/DNS、image server 下載、UID/GID mapping、storage driver、snapshot/reset、Python guest execution。
- 未測試任何惡意程式、資源耗盡或逃逸。
- WSL 的 VM 分配、動態記憶體與 Windows 背景工作會影響 RQ1；Container 與 VM 必須同 Host、固定工作負載、依序執行並記錄層級。WSL 結果不能稱作原生 KVM 結果。
- RQ2 若要與標準 Ubuntu 隔離比較，先選擇安全機制完整且已驗證的 Host；不以目前 WSL AppArmor 狀態作完整安全結論。

## Phase 1 預計變更（未執行，須核准）

1. 確認備份及 C: 容量預算，決定是否另階段移動 Ubuntu VHDX 到 D:。不擅動既有 WSL / Podman 資料。
2. 使用 Ubuntu 原生套件先做最小原型：更新 apt 索引、安裝 `incus`、`qemu-system` 及套件管理員解析的依賴；確認 LXCFS 與 VM firmware/agent 所需套件。此選擇沿用已存在的 Ubuntu 套件來源，不先加第三方 repo。
3. 安裝可能啟動系統服務、增加磁碟占用。Incus 初始化還會建立 storage/network/profile，bridge 與防火牆改動必須列入該階段的核准內容。
4. 先驗收 daemon / CLI，再建立專題專用的非特權 Container 與小型 VM，各自驗證 Python、資源配額與 readiness。VM 必須實際啟動並取得 Guest Agent 回應才算成功。
5. 遇到 AppArmor 或其他隔離限制就明確記錄；不因求啟動成功而關閉 Windows 安全功能、放寬為特權 Container 或將 Host socket 暴露給 Agent。
6. 在同一 Linux Host 上通過功能驗收後，再進入 Gateway/Manager 與 RQ1。保留 image fingerprint、套件版本、storage/network、CPU/RAM 配額與資料位置。

**本次停在安裝前。下一步應核准具體 Phase 1 項目後才執行；沒有已取得的 benchmark 數據。**

## 重現指令與重要原始輸出

Windows 查詢：

```powershell
wsl --list --verbose
wsl --version
wsl --status
Test-Path -LiteralPath 'C:\Users\User\.wslconfig'
Get-ChildItem 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss' |
  ForEach-Object { Get-ItemProperty $_.PSPath } |
  Select-Object DistributionName, BasePath, Version
```

在 Ubuntu 執行（會啟動停止中的發行版；再次執行前應知悉此影響）：

```bash
cat /etc/os-release
uname -r
ps -p 1 -o comm=
systemctl is-system-running
systemctl --failed --no-pager
command -v python3
python3 --version
command -v incus
dpkg-query -W incus incus-base incus-client qemu-system-x86 qemu-system-common lxcfs apparmor
apt-cache policy incus incus-base qemu-system-x86 lxcfs
id
ls -l /dev/kvm
grep -m1 -w -e vmx -e svm /proc/cpuinfo
lsmod | grep kvm
lscpu
free -h
df -h / /mnt/c /mnt/d
findmnt -no SOURCE,FSTYPE,OPTIONS /
findmnt -t cgroup,cgroup2
cat /sys/fs/cgroup/cgroup.controllers
cat /sys/module/apparmor/parameters/enabled
systemctl is-active apparmor
findmnt -t securityfs
cat /sys/kernel/security/lsm
grep -E 'Seccomp|NoNewPrivs' /proc/self/status
cat /etc/wsl.conf
cat /proc/cmdline
zcat /proc/config.gz
```

KVM API probe（在一般使用者、root 各執行一次；不呼叫 KVM_CREATE_VM）：

```python
import os, fcntl
print('UID', os.getuid())
try:
    fd = os.open('/dev/kvm', os.O_RDWR)
    try:
        print('KVM API version:', fcntl.ioctl(fd, 0xAE00, 0))
    finally:
        os.close(fd)
except OSError as e:
    print(type(e).__name__ + ':', e)
```

實測輸出：

```text
UID 1000
PermissionError: [Errno 13] Permission denied: '/dev/kvm'

UID 0
KVM API version: 12
/sys/kernel/security/lsm: [Errno 2] No such file or directory
/sys/module/apparmor/parameters/enabled: N
inactive
```

### 診斷中遇到的失敗與處理

- 沙箱內 `wsl --list --verbose`：Wsl/EnumerateDistros/Service/E_ACCESSDENIED。依正常批准流程重試成功，未跳過批准限制。
- Windows WSL 輸出使用 UTF-16，擷取結果含 NUL 與部分非 ASCII 亂碼；發行版名稱、State、Version 與版本數字可辨讀，Linux 端結果另行確認。
- 首次 `sh -c` 多命令受 PowerShell 引號傳遞影響，只輸出 `===`，不能當成診斷成功。
- 改以 stdin 傳 shell 命令後，UTF-8 BOM 造成開頭 printf 失敗，最後一行 lscpu 帶 CR 而失敗；中間結果有輸出。後續明確指定無 BOM UTF-8，改由 Python stdin 查詢，成功取得 lscpu、KVM API 與核心設定。沒有以該 shell 的退出碼宣稱所有檢查通過。
- 一般帳號 KVM PermissionError 已如實保留；root query=12 只支持 daemon 層可進一步驗證，沒有更動權限。

## Skill 來源與參考資料

- Ponytail：[DietrichGebert/ponytail](https://github.com/DietrichGebert/ponytail/tree/main/skills/ponytail)，2026-12-04 下載 main 中的 skill；未鎖定 commit。
- 本地 SKILL.md SHA256：`9BADD22A32E19CB884E46DFA8D3AAE82BB81DFA5484105B8B4F0262DF823A509`。
- 安裝工具：Codex 內建 skill-installer 的 `install-skill-from-github.py --repo DietrichGebert/ponytail --path skills/ponytail --dest C:\Users\User\Desktop\virtual\.agents\skills`。
- [Incus 安裝與 Ubuntu 套件路線](https://linuxcontainers.org/incus/docs/main/installing/)
- [Incus Container 與 VM](https://linuxcontainers.org/incus/docs/main/explanation/containers_and_vms/)
- [Incus 安全說明](https://linuxcontainers.org/incus/docs/main/explanation/security/)
- [Linux KVM API](https://docs.kernel.org/virt/kvm/api.html)
- [WSL 設定](https://learn.microsoft.com/en-us/windows/wsl/wsl-config)
- [WSL systemd](https://learn.microsoft.com/en-us/windows/wsl/systemd)
- [Proxmox VE 功能：KVM / LXC 統一管理](https://www.proxmox.com/en/products/proxmox-virtual-environment/features)
- [Proxmox 安裝與磁碟資料風險](https://www.proxmox.com/en/products/proxmox-virtual-environment/get-started)
