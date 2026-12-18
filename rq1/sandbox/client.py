"""Agent-side tool: has a scoped token, never Incus administrative access."""
import json
import urllib.request


def execute_python(code, *, token, timeout_seconds=5,
                   base_url='http://127.0.0.1:8765'):
    request = urllib.request.Request(
        base_url + '/v1/execute', method='POST',
        data=json.dumps({'code': code, 'timeout_seconds': timeout_seconds}).encode(),
        headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'},
    )
    with urllib.request.urlopen(request, timeout=timeout_seconds+20) as response:
        return json.load(response)
