from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from core.application import GeminiMateService
from core.auth_gateway import AuthGateway
from core.mcp_server import http_server


class LocalBypassAuthTests(unittest.TestCase):
    """本机直连免密 + 公网隧道照常验证（单元层）。"""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.env = patch.dict(os.environ, {"GEMINIMATE_HOME": str(Path(self.temporary.name))})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.auth = AuthGateway()
        self.auth.update_config({"entry": "quick", "auth": "bearer", "bearer_token": "bearer-secret-12345"})

    def _check(self, headers, client_ip="127.0.0.1", path="/mcp"):
        _, allowed, code, _ = self.auth.normalize_mcp_request(path, headers, "http://127.0.0.1:28890", client_ip=client_ip)
        return allowed, code

    def test_default_off_keeps_old_behaviour(self):
        self.assertEqual(self._check({"Host": "127.0.0.1:28890"}), (False, 401))

    def test_local_direct_allowed_when_enabled(self):
        self.auth.update_config({"local_bypass_auth": True})
        for host in ("127.0.0.1:28890", "localhost:28890", "[::1]:28890"):
            self.assertEqual(self._check({"Host": host}), (True, 200), host)
        self.assertEqual(self._check({"Host": "[::1]:28890"}, client_ip="::1"), (True, 200))
        self.assertEqual(self._check({"Host": "127.0.0.1:28890", "Origin": "http://localhost:3000"}), (True, 200))
        self.assertTrue(self.auth.public_status()["local_bypass_auth"])

    def test_cloudflared_forwarded_request_still_needs_auth(self):
        self.auth.update_config({"local_bypass_auth": True})
        for extra in (
            {"Host": "abc.trycloudflare.com"},
            {"Host": "127.0.0.1:28890", "Cf-Connecting-Ip": "203.0.113.9"},
            {"Host": "127.0.0.1:28890", "Cf-Ray": "8abc-SJC"},
            {"Host": "127.0.0.1:28890", "X-Forwarded-For": "203.0.113.9"},
            {"Host": "mcp.example.com", "Cf-Connecting-Ip": "203.0.113.9", "Cf-Ray": "8abc"},
        ):
            self.assertEqual(self._check(extra), (False, 401), extra)
        ok = self._check({"Host": "abc.trycloudflare.com", "Cf-Ray": "8abc", "Authorization": "Bearer bearer-secret-12345"})
        self.assertEqual(ok, (True, 200))

    def test_browser_cross_site_and_non_loopback_peer_rejected(self):
        self.auth.update_config({"local_bypass_auth": True})
        self.assertEqual(self._check({"Host": "127.0.0.1:28890", "Origin": "https://evil.example"}), (False, 401))
        self.assertEqual(self._check({"Host": "127.0.0.1:28890", "Origin": "null"}), (False, 401))
        self.assertEqual(self._check({"Host": "127.0.0.1:28890"}, client_ip="192.168.5.10"), (False, 401))
        self.assertEqual(self._check({"Host": "127.0.0.1:28890"}, client_ip=None), (False, 401))

    def test_url_token_mode_and_external_entry(self):
        self.auth.update_config({"local_bypass_auth": True, "auth": "url-token", "url_token": "tok-1234567890ab"})
        self.assertEqual(self._check({"Host": "127.0.0.1:28890"}), (True, 200))
        self.assertEqual(self._check({"Host": "x.trycloudflare.com", "Cf-Ray": "1"}), (False, 403))
        self.assertEqual(self._check({"Host": "x.trycloudflare.com", "Cf-Ray": "1"}, path="/mcp/tok-1234567890ab"), (True, 200))
        self.auth.update_config({"entry": "external", "external_url": "https://gw.example"})
        self.assertEqual(self._check({"Host": "127.0.0.1:28890"}), (False, 403))


class LocalBypassHttpTests(unittest.TestCase):
    """真实 HTTP 服务端到端：本机免密直连通过，模拟隧道转发的请求被拦。"""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        base = Path(self.temporary.name)
        (base / "workspace").mkdir()
        (base / "data").mkdir()
        self.env = patch.dict(os.environ, {"GEMINIMATE_HOME": str(base / "data")})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.service = GeminiMateService(base / "workspace", mcp_port=0)
        self.server = http_server(self.service, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.service.tunnel.set_mcp_port(self.port)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.service.tunnel.stop)
        self.service.auth.update_config({"entry": "quick", "auth": "bearer", "bearer_token": "bearer-secret-12345"})

    def _post(self, headers=None):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {}}).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/mcp",
            data=body,
            headers={"Content-Type": "application/json", **(headers or {})},
            method="POST",
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=3) as resp:
                return resp.status
        except urllib.error.HTTPError as error:
            with error:
                return error.code

    def test_end_to_end(self):
        self.assertEqual(self._post(), 401)
        self.service.auth.update_config({"local_bypass_auth": True})
        self.assertEqual(self._post(), 200)
        self.assertEqual(self._post({"Cf-Connecting-Ip": "203.0.113.9", "Cf-Ray": "8abc"}), 401)
        self.assertEqual(self._post({"Host": "abc.trycloudflare.com"}), 401)
        self.assertEqual(self._post({"Cf-Ray": "8abc", "Authorization": "Bearer bearer-secret-12345"}), 200)


if __name__ == "__main__":
    unittest.main()
