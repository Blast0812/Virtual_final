"""Read the ChatGPT-plan Codex rate-limit usage via `codex app-server` (account/rateLimits/read).
Only usage percentages and reset times are returned; no account identifiers are kept."""
import json
import queue
import shutil
import subprocess
import threading
import time


def read_usage(timeout=30):
    proc = subprocess.Popen([shutil.which('codex'), 'app-server'], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding='utf-8')
    lines = queue.Queue()
    threading.Thread(target=lambda: [lines.put(l) for l in proc.stdout], daemon=True).start()

    def send(message):
        proc.stdin.write(json.dumps(message) + '\n')
        proc.stdin.flush()

    def wait_for(message_id, deadline):
        while time.monotonic() < deadline:
            try:
                message = json.loads(lines.get(timeout=max(0.1, deadline - time.monotonic())))
            except (queue.Empty, json.JSONDecodeError):
                continue
            if message.get('id') == message_id:
                return message
        raise TimeoutError('codex app-server did not answer')

    try:
        deadline = time.monotonic() + timeout
        send({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
              'params': {'clientInfo': {'name': 'rq1-usage-monitor', 'version': '0.1'}}})
        wait_for(1, deadline)
        send({'jsonrpc': '2.0', 'method': 'initialized'})
        send({'jsonrpc': '2.0', 'id': 2, 'method': 'account/rateLimits/read'})
        limits = wait_for(2, deadline)['result']['rateLimits']
    finally:
        # codex.cmd -> node -> codex.exe: kill the whole tree, not just the wrapper
        subprocess.run(['taskkill', '/T', '/F', '/PID', str(proc.pid)], capture_output=True)
    return {
        'read_at': time.time(),
        'five_hour_used_pct': limits['primary']['usedPercent'],
        'five_hour_resets_at': limits['primary']['resetsAt'],
        'weekly_used_pct': limits['secondary']['usedPercent'],
        'weekly_resets_at': limits['secondary']['resetsAt'],
        'rate_limit_reached': limits.get('rateLimitReachedType'),
    }


if __name__ == '__main__':
    print(json.dumps(read_usage(), indent=1))
