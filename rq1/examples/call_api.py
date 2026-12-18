"""Unprivileged controller example. All submitted code runs through HTTP."""
import argparse
import importlib.util
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('client', ROOT/'sandbox/client.py')
client = importlib.util.module_from_spec(spec)
spec.loader.exec_module(client)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', required=True, choices=['container', 'vm'])
    parser.add_argument('--file', type=pathlib.Path)
    parser.add_argument('--token-file', type=pathlib.Path)
    args = parser.parse_args()
    path = args.token_file or pathlib.Path.home()/'.config/ai-sandbox'/f'{args.runtime}.token'
    code = args.file.read_text(encoding='utf-8') if args.file else 'print("Hello from AI Agent Sandbox")'
    result = client.execute_python(code, token=path.read_text().strip())
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
