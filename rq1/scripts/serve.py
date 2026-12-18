"""Keep WSL attached while the local Gateway is being used; Ctrl+C detaches."""
import signal
import subprocess
import time
import urllib.request


def main():
    subprocess.run(['systemctl', 'start', 'incus'], check=True)
    subprocess.run(['systemctl', 'restart', 'ai-sandbox-gateway'], check=True)
    for attempt in range(30):
        try:
            with urllib.request.urlopen('http://127.0.0.1:8765/health', timeout=1) as response:
                if response.status == 200:
                    break
        except OSError:
            time.sleep(0.2)
    else:
        raise RuntimeError('Gateway health check failed')
    print('Gateway ready on WSL 127.0.0.1:8765. Keep this command open; Ctrl+C to detach.', flush=True)
    try:
        while True:
            signal.pause()
    except KeyboardInterrupt:
        print('Detached; no instance was deleted.', flush=True)


if __name__ == '__main__':
    main()
