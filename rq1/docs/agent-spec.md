# Agent 規格（L2 / L3 共用）

> 建立：2026-12-15｜狀態：Codex CLI 路線試跑成功（A01、B01 × container/vm），尚未正式量測

## 固定項目（除了 `--runtime` 之外全部固定）

| 項目 | 值 | 位置 |
|---|---|---|
| Agent | Codex CLI 0.177.4，`codex exec`，ChatGPT Plus 登入 | `agent/run_codex_task.py` |
| 模型 | `gpt-6.2-sol`（現行三級中的中階：Astra > Sol > Luna），reasoning effort `medium`；`service_tier="default"`，並關閉 `fast_mode`、`ultrafast_mode`（不使用 priority／fast） | 同上 `MODEL` / `REASONING_EFFORT` |
| Prompt 傳遞 | 經由 stdin（Windows 的 `codex.cmd` 會在換行處截斷命令列參數） | |
| 任務組 | A01–A08（固定程式）、B01–B06（CSV 分析）、C01–C06（HumanEval #10/#26/#39/#1/#46/#116），由 `tasks/build_tasks.py` 產生；批改器已用標準解在兩個 runtime 驗證 | `tasks/` |
| 使用者設定 | `--ignore-user-config --ignore-rules --ephemeral`：不讀 `~/.codex/config.toml`，不留 session | 同上 |
| Agent 指示 | `agent/codex_workdir/AGENTS.md`（只能用 sandbox 工具、最多 10 次工具呼叫、以 `FINAL_ANSWER:` 結尾） | 工作目錄刻意為空 |
| 工具 | MCP server `sandbox`：`execute_python(code)`、`run_workload(name)`；只有這兩個預先核准 | `agent/mcp_sandbox_server.py` |
| 關閉的內建功能 | shell_tool、unified_exec、browser/computer use、apps、plugins、image_generation、multi_agent、goals、web_search 等；`-s read-only`、`approval_policy=never` | `DISABLED_FEATURES` |
| 執行環境 | 由 `--runtime container|vm` 決定，MCP server 只拿得到該 runtime 的 token；模型不能選 | |

## 每個任務的流程

1. 可信任 runner 清空 `/workspace`（不開放給模型）。
2. 執行任務的 `setup_code`（例如產生 CSV），並以 `reference_code` 算出標準答案。
3. 啟動 `codex exec`，prompt 來自任務檔 `tasks/*.json`。
4. 批改 `FINAL_ANSWER`。
5. 輸出到 `results/agent-pilot/<run_id>/`：`events.jsonl`（每個 Codex 事件附相對時間）、`mcp_calls.jsonl`（每次工具呼叫的外層 RTT、Gateway、Guest 時間、程式碼）、`summary.json`。

## 防護檢查

- `summary.non_sandbox_items` 若不為空，代表 Agent 用了 sandbox 以外的工具，該次 run 判定違規。
- 已知限制：Codex 內建 system prompt 不在我們控制內（每次約 3 萬 input tokens，大多命中快取）；Plus 有使用量上限。

## 待辦

- 內層 profiling（Guest cgroup 的 CPU、記憶體峰值、I/O）需修改 `sandbox/guest_runner.py` / `sandbox/gateway.py`。
- 外層資源取樣（Host 每 0.5 秒記錄 QEMU / container cgroup）。
- 補齊任務組 A（8）、B（6）、C（6）。
