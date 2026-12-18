"""Boundary tests run without Incus or elevated permissions."""
import importlib.util
import pathlib
import unittest

path = pathlib.Path(__file__).resolve().parents[1] / 'sandbox/gateway.py'
spec = importlib.util.spec_from_file_location('gateway', path)
gateway = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gateway)


class RequestTests(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(gateway.validate_request({'code': 'print(1)'}),
                         {'code': 'print(1)', 'timeout_seconds': 5})

    def test_rejects_command_or_target_override(self):
        for field in ('instance', 'runtime', 'user', 'command', 'shell', 'session_id'):
            with self.subTest(field=field), self.assertRaises(ValueError):
                gateway.validate_request({'code': 'print(1)', field: 'root'})

    def test_rejects_invalid_timeout(self):
        for value in (True, None, '1', -1, 0, 11, float('nan'), float('inf')):
            with self.subTest(value=value), self.assertRaises(ValueError):
                gateway.validate_request({'code': 'print(1)', 'timeout_seconds': value})

    def test_rejects_bad_code_and_body(self):
        for body in ([], None, {}, {'code': ''}, {'code': 2}, {'code': '中'*8001}):
            with self.subTest(body=str(body)[:60]), self.assertRaises(ValueError):
                gateway.validate_request(body)


if __name__ == '__main__':
    unittest.main()
