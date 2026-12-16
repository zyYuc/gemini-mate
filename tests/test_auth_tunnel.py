from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest.mock import patch

from core.application import GeminiMateService
from core.auth_gateway import AuthConfigError
from core.mcp_server import http_server
from core.tunnel_manager import TunnelError


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class AuthAndTunnelTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.workspace = self.base / "workspace"
        self.workspace.mkdir()
        self.data = self.base / "data"
        self.data.mkdir()
        self.env = patch.dict(os.environ, {"GEMINIMATE_HOME": str(self.data)})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.service = GeminiMateService(self.workspace, mcp_port=0)
        self.server = http_server(self.service, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.service.tunnel.set_mcp_port(self.port)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.service.tunnel.stop)

    def _post_mcp(self, path: str, headers: dict[str, str] | None = None) -> tuple[int, dict]:
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {}}).encode("utf-8")
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=body,
            headers={"Content-Type": "application/json", **(headers or {})},
            method="POST",
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=3) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.loads(error.read().decode("utf-8"))

    def test_url_token_and_bearer_and_basic_auth_enforcement(self):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.service.auth.update_config({"entry": "external", "auth": "url-token", "external_url": "https://example.invalid", "url_token": "tok-1234567890ab"})
        for wk in (
            "/.well-known/oauth-authorization-server",
            "/.well-known/oauth-protected-resource",
            "/.well-known/oauth-protected-resource/mcp/tok-1234567890ab",
        ):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                opener.open(f"http://127.0.0.1:{self.port}{wk}", timeout=3)
            self.assertEqual(ctx.exception.code, 404)
            ctx.exception.close()

        code_missing, _ = self._post_mcp("/mcp")
        code_wrong, _ = self._post_mcp("/mcp/wrong-token")
        code_ok, body_ok = self._post_mcp("/mcp/tok-1234567890ab")
        self.assertEqual(code_missing, 403)
        self.assertEqual(code_wrong, 403)
        self.assertEqual(code_ok, 200)
        self.assertEqual(body_ok["result"], {})

        self.service.auth.update_config({"entry": "external", "auth": "bearer", "external_url": "https://example.invalid", "bearer_token": "bearer-secret-12345"})
        code_unauth, _ = self._post_mcp("/mcp")
        code_bad, _ = self._post_mcp("/mcp", {"Authorization": "Bearer wrong"})
        code_good, _ = self._post_mcp("/mcp", {"Authorization": "Bearer bearer-secret-12345"})
        self.assertEqual(code_unauth, 401)
        self.assertEqual(code_bad, 401)
        self.assertEqual(code_good, 200)

        self.service.auth.update_config({
            "entry": "external",
            "auth": "basic",
            "external_url": "https://example.invalid",
            "basic_username": "alice",
            "basic_password": "password-123",
        })
        bad_basic = base64.b64encode(b"alice:wrong").decode("ascii")
        good_basic = base64.b64encode(b"alice:password-123").decode("ascii")
        self.assertEqual(self._post_mcp("/mcp")[0], 401)
        self.assertEqual(self._post_mcp("/mcp", {"Authorization": f"Basic {bad_basic}"})[0], 401)
        self.assertEqual(self._post_mcp("/mcp", {"Authorization": f"Basic {good_basic}"})[0], 200)

    def test_oauth_pkce_full_flow(self):
        self.service.auth.update_config({
            "entry": "external",
            "auth": "oauth",
            "external_url": f"http://127.0.0.1:{self.port}",
            "oauth_password": "oauth-pass-987",
        })
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        base = f"http://127.0.0.1:{self.port}"

        with opener.open(f"{base}/.well-known/oauth-authorization-server", timeout=3) as resp:
            meta = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(meta["authorization_endpoint"], f"{base}/oauth/authorize")

        reg_req = urllib.request.Request(
            f"{base}/oauth/register",
            data=json.dumps({
                "client_name": "Test Client",
                "redirect_uris": ["http://127.0.0.1:49999/cb"],
                "token_endpoint_auth_method": "none",
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(reg_req, timeout=3) as resp:
            client = json.loads(resp.read().decode("utf-8"))

        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
        form = urllib.parse.urlencode({
            "client_id": client["client_id"],
            "redirect_uri": "http://127.0.0.1:49999/cb",
            "response_type": "code",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "xyz",
            "resource": base,
            "password": "oauth-pass-987",
        }).encode("utf-8")
        auth_req = urllib.request.Request(f"{base}/oauth/authorize", data=form, method="POST")
        try:
            opener.open(auth_req, timeout=3)
            self.fail("预期返回 302 重定向")
        except urllib.error.HTTPError as redirect:
            with redirect:
                self.assertEqual(redirect.code, 302)
                location = redirect.headers["Location"]
        code = urllib.parse.parse_qs(urllib.parse.urlsplit(location).query)["code"][0]

        tok_req = urllib.request.Request(
            f"{base}/oauth/token",
            data=urllib.parse.urlencode({
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": "http://127.0.0.1:49999/cb",
                "client_id": client["client_id"],
                "code_verifier": verifier,
            }).encode("utf-8"),
            method="POST",
        )
        with opener.open(tok_req, timeout=3) as resp:
            token_data = json.loads(resp.read().decode("utf-8"))
        access_token = token_data["access_token"]

        self.assertEqual(self._post_mcp("/mcp")[0], 401)
        status, body = self._post_mcp("/mcp", {"Authorization": f"Bearer {access_token}"})
        self.assertEqual(status, 200)
        self.assertEqual(body["result"], {})

    def test_public_tunnel_blocks_missing_credentials_and_cleans_child_pid(self):
        self.service.auth.update_config({"entry": "quick", "auth": "basic", "clear_basic_password": True})
        with self.assertRaises(AuthConfigError):
            self.service.tunnel.start()

        mock_cf = self.base / "mock_cloudflared.py"
        mock_cf.write_text(
            "#!/usr/bin/env python3\n"
            "import signal, sys, time\n"
            "print('INF +-------------------------------------------+', flush=True)\n"
            "print('INF |  https://demo-unit-test.trycloudflare.com  |', flush=True)\n"
            "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
            "while True:\n"
            "    time.sleep(0.2)\n",
            encoding="utf-8",
        )
        mock_cf.chmod(0o755)

        self.service.auth.update_config({"entry": "quick", "auth": "bearer", "bearer_token": "tunnel-secret-9999"})
        with patch.dict(os.environ, {"GEMINIMATE_CLOUDFLARED_BIN": str(mock_cf)}):
            self.service.tunnel.start()
            url = self.service.tunnel.wait_for_url(timeout=3.0)
            self.assertEqual(url, "https://demo-unit-test.trycloudflare.com")
            status = self.service.tunnel.status()
            pid = status["pid"]
            self.assertTrue(status["running"])
            self.assertIsNotNone(pid)
            stopped = self.service.tunnel.stop()
            self.assertFalse(stopped["running"])
            time.sleep(0.15)
            if os.name != "nt":
                with self.assertRaises(OSError):
                    os.kill(pid, 0)

    def test_tunnel_mode_switching_never_deadlocks_and_normalizes_host(self):
        from core.http_console import create_console_server

        console = create_console_server(self.service, "127.0.0.1", 0, mcp_port=self.port)
        threading.Thread(target=console.serve_forever, daemon=True).start()
        self.addCleanup(console.shutdown)
        self.addCleanup(console.server_close)
        cport = console.server_address[1]
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def post_tunnel(payload: dict) -> tuple[int, dict]:
            req = urllib.request.Request(
                f"http://127.0.0.1:{cport}/api/tunnel",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with opener.open(req, timeout=3) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as err:
                with err:
                    return err.code, json.loads(err.read().decode("utf-8"))

        self.service.auth.update_config({"enabled": True, "entry": "quick", "auth": "url-token"})
        for entry, auth in (("named", "basic"), ("external", "oauth"), ("quick", "bearer")):
            code, res = post_tunnel({"action": "update", "entry": entry, "auth": auth})
            self.assertEqual(code, 200, res)
            self.assertEqual(res["tunnel"]["entry"], entry)

        code, res = post_tunnel({"action": "update", "entry": "external", "auth": "bearer", "external_url": "mcp.example.com"})
        self.assertEqual(code, 200)
        self.assertEqual(res["tunnel"]["external_url"], "https://mcp.example.com")

        code, res = post_tunnel({"action": "start", "entry": "named", "auth": "basic", "clear_basic_password": True})
        self.assertEqual(code, 400)
        self.assertIn("error", res)

        # local 模式 connection_snippet 不附带 url-token 且 ping 返回真实本机毫秒延迟
        post_tunnel({"action": "update", "entry": "local", "auth": "url-token"})
        local_snip = self.service.auth.connection_snippet(f"http://127.0.0.1:{self.port}")
        self.assertEqual(local_snip["auth"], "none")
        self.assertEqual(local_snip["endpoint"], f"http://127.0.0.1:{self.port}/mcp")

        code, ping_local = post_tunnel({"action": "ping"})
        self.assertEqual(code, 200)
        lat = ping_local["tunnel"]["latency"]
        self.assertTrue(lat["local_ok"])
        self.assertIsInstance(lat["local_ms"], (int, float))

        # external 模式开启后可同时测出公网链路延迟（此处用本机 loopback 模拟外部网关）
        code, _ = post_tunnel({
            "action": "start",
            "entry": "external",
            "auth": "bearer",
            "external_url": f"http://127.0.0.1:{self.port}",
            "bearer_token": "ext-probe-secret-123",
        })
        self.assertEqual(code, 200)
        code, ping_ext = post_tunnel({"action": "ping"})
        self.assertEqual(code, 200)
        lat2 = ping_ext["tunnel"]["latency"]
        self.assertTrue(lat2["public_ok"])
        self.assertIsInstance(lat2["public_ms"], (int, float))

        # 注入已失效本地代理端口环境变量时，_measure_endpoint 应自动忽略死代理并测通本地可达地址
        with patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:1", "HTTPS_PROXY": "http://127.0.0.1:1"}):
            ok, ms, err = self.service.tunnel._measure_endpoint(
                f"http://127.0.0.1:{self.port}/.well-known/mcp.json",
                None,
                {"Accept": "application/json"},
                {200},
                bypass_proxy=False,
                timeout=3.0,
            )
            self.assertTrue(ok, err)
            self.assertIsInstance(ms, (int, float))
            # 确认不可达错误文案会转化为简短中文提示而非原始 <urlopen error>
            self.assertEqual(self.service.tunnel._friendly_ping_error("<urlopen error [Errno 61] Connection refused>"), "连接被拒绝")

    def test_quick_tunnel_auto_retries_first_transient_failure_and_sanitizes_errors(self):
        from core.http_console import create_console_server

        count_file = self.base / "cf_calls.txt"
        mock_retry_cf = self.base / "mock_retry_cf.py"
        mock_retry_cf.write_text(
            "#!/usr/bin/env python3\n"
            "import pathlib, signal, sys, time\n"
            f"cf = pathlib.Path({str(count_file)!r})\n"
            "n = int(cf.read_text()) + 1 if cf.exists() else 1\n"
            "cf.write_text(str(n))\n"
            "print('2026-12-15T08:00:00Z INF Thank you for trying Cloudflare Tunnel. Doing so, without a Cloudflare account, is a quick way to experiment and try it out. However, be aware that these account-less Tunnels have no uptime guarantee and are subject to Terms of Use.', flush=True)\n"
            "print('2026-12-15T08:00:00Z INF Requesting new quick Tunnel on trycloudflare.com...', flush=True)\n"
            "if n == 1:\n"
            "    print('2026-12-15T08:00:00Z ERR failed to request quick Tunnel: Post \"https://api.trycloudflare.com/tunnel\": EOF', flush=True)\n"
            "    sys.exit(1)\n"
            "print('2026-12-15T08:00:01Z INF |  https://retry-ok.trycloudflare.com  |', flush=True)\n"
            "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
            "while True:\n"
            "    time.sleep(0.2)\n",
            encoding="utf-8",
        )
        mock_retry_cf.chmod(0o755)

        self.service.auth.update_config({"entry": "quick", "auth": "url-token"})
        with patch.dict(os.environ, {"GEMINIMATE_CLOUDFLARED_BIN": str(mock_retry_cf)}):
            st = self.service.tunnel.start()
            self.assertTrue(st["running"])
            self.assertEqual(st["public_url"], "https://retry-ok.trycloudflare.com")
            self.assertEqual(count_file.read_text(), "2")
            self.service.tunnel.stop()

        mock_429_cf = self.base / "mock_429_cf.py"
        mock_429_cf.write_text(
            "#!/usr/bin/env python3\n"
            "import sys\n"
            "print('2026-12-15T08:00:00Z INF Thank you for trying Cloudflare Tunnel. Doing so, without a Cloudflare account, is a quick way to experiment and try it out. However, be aware that these account-less Tunnels have no uptime guarantee and are subject to Terms of Use.', flush=True)\n"
            "print('2026-12-15T08:00:00Z INF Requesting new quick Tunnel on trycloudflare.com...', flush=True)\n"
            "print('quick tunnel provisioning failed with status 429: error code: 1015', flush=True)\n"
            "sys.exit(1)\n",
            encoding="utf-8",
        )
        mock_429_cf.chmod(0o755)

        console = create_console_server(self.service, "127.0.0.1", 0, mcp_port=self.port)
        threading.Thread(target=console.serve_forever, daemon=True).start()
        self.addCleanup(console.shutdown)
        self.addCleanup(console.server_close)
        cport = console.server_address[1]
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        with patch.dict(os.environ, {"GEMINIMATE_CLOUDFLARED_BIN": str(mock_429_cf)}):
            with self.assertRaises(TunnelError) as ctx:
                self.service.tunnel.start()
            msg = str(ctx.exception)
            self.assertLess(len(msg), 90)
            self.assertIn("429", msg)
            self.assertNotIn("Thank you for trying Cloudflare Tunnel", msg)
            self.assertNotIn("1 分钟", msg)
            self.assertIn("切换节点", msg)

            req = urllib.request.Request(
                f"http://127.0.0.1:{cport}/api/tunnel",
                data=json.dumps({"action": "start", "entry": "quick", "auth": "url-token"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as http_ctx:
                opener.open(req, timeout=10)
            with http_ctx.exception:
                self.assertEqual(http_ctx.exception.code, 400)
                payload = json.loads(http_ctx.exception.read().decode("utf-8"))
                self.assertLess(len(payload["error"]), 90)
                self.assertIn("429", payload["error"])
                self.assertNotIn("Thank you for trying", payload["error"])
                self.assertNotIn("1 分钟", payload["error"])
                self.assertIn("切换节点", payload["error"])

    def test_measure_endpoint_sends_non_urllib_user_agent(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        seen_uas: list[str] = []

        class _StrictUAHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                ua = self.headers.get("User-Agent", "")
                seen_uas.append(ua)
                if not ua or ua.lower().startswith("python-urllib"):
                    self.send_response(403)
                    self.end_headers()
                    self.wfile.write(b'{"error_code":1010,"error_name":"browser_signature_banned"}')
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"jsonrpc":"2.0","id":1,"result":{}}')

            def log_message(self, format, *args):
                return

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _StrictUAHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        self.addCleanup(srv.server_close)
        port = srv.server_address[1]

        ok, ms, err = self.service.tunnel._measure_endpoint(
            f"http://127.0.0.1:{port}/mcp",
            b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{}}',
            {"Content-Type": "application/json", "Accept": "application/json"},
            {200},
            bypass_proxy=True,
            timeout=3.0,
        )
        self.assertTrue(ok, err)
        self.assertIsInstance(ms, (int, float))
        self.assertEqual(seen_uas, ["GeminiMate/1.0"])

        _, _, probe_hdrs, _ = self.service.auth.internal_probe_request(f"http://127.0.0.1:{port}")
        self.assertEqual(probe_hdrs.get("User-Agent"), "GeminiMate/1.0")

    def test_oauth_clients_persist_across_restart_and_accept_mcp_resource(self):
        self.service.auth.update_config({
            "entry": "external",
            "auth": "oauth",
            "external_url": f"http://127.0.0.1:{self.port}",
            "oauth_password": "oauth-pass-987",
        })
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        base = f"http://127.0.0.1:{self.port}"
        reg_req = urllib.request.Request(
            f"{base}/oauth/register",
            data=json.dumps({
                "client_name": "Restart Client",
                "redirect_uris": ["http://127.0.0.1:49999/cb"],
                "token_endpoint_auth_method": "none",
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(reg_req, timeout=3) as resp:
            client = json.loads(resp.read().decode("utf-8"))

        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
        form = urllib.parse.urlencode({
            "client_id": client["client_id"],
            "redirect_uri": "http://127.0.0.1:49999/cb",
            "response_type": "code",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": f"{base}/mcp",
            "password": "oauth-pass-987",
        }).encode("utf-8")
        auth_req = urllib.request.Request(f"{base}/oauth/authorize", data=form, method="POST")
        with self.assertRaises(urllib.error.HTTPError) as redirect:
            opener.open(auth_req, timeout=3)
        self.assertEqual(redirect.exception.code, 302)
        location = redirect.exception.headers["Location"]
        redirect.exception.close()
        code = urllib.parse.parse_qs(urllib.parse.urlsplit(location).query)["code"][0]

        tok_req = urllib.request.Request(
            f"{base}/oauth/token",
            data=urllib.parse.urlencode({
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": "http://127.0.0.1:49999/cb",
                "client_id": client["client_id"],
                "code_verifier": verifier,
                "resource": f"{base}/mcp",
            }).encode("utf-8"),
            method="POST",
        )
        with opener.open(tok_req, timeout=3) as resp:
            access_token = json.loads(resp.read().decode("utf-8"))["access_token"]

        restarted_service = GeminiMateService(self.workspace, mcp_port=0)
        self.addCleanup(restarted_service.shutdown)
        restarted_server = http_server(restarted_service, "127.0.0.1", 0)
        threading.Thread(target=restarted_server.serve_forever, daemon=True).start()
        self.addCleanup(restarted_server.shutdown)
        self.addCleanup(restarted_server.server_close)
        restarted_port = restarted_server.server_address[1]

        ping_req = urllib.request.Request(
            f"http://127.0.0.1:{restarted_port}/mcp",
            data=json.dumps({"jsonrpc": "2.0", "id": 9, "method": "ping", "params": {}}).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {access_token}",
                "X-Forwarded-Host": f"127.0.0.1:{self.port}",
            },
            method="POST",
        )
        with opener.open(ping_req, timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(json.loads(resp.read().decode("utf-8"))["result"], {})

    def test_mcp_http_distinguishes_missing_empty_and_oversized_request_bodies(self):
        import http.client

        for label, headers, body, expected_code in (
            ("missing_length", {"Content-Type": "application/json"}, b"", 411),
            ("unsupported_te", {"Content-Type": "application/json", "Transfer-Encoding": "gzip"}, b"", 411),
            ("chunked_empty", {"Content-Type": "application/json", "Transfer-Encoding": "chunked"}, b"0\r\n\r\n", 400),
            ("empty", {"Content-Type": "application/json", "Content-Length": "0"}, b"", 400),
            ("too_large", {"Content-Type": "application/json", "Content-Length": str(3_000_000)}, b"", 413),
        ):
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
            conn.putrequest("POST", "/mcp")
            for key, value in headers.items():
                conn.putheader(key, value)
            conn.endheaders(body)
            resp = conn.getresponse()
            resp.read()
            conn.close()
            with self.subTest(label=label):
                self.assertEqual(resp.status, expected_code)

        # Transfer-Encoding: chunked 合法 JSON-RPC 请求可正常解析返回 200
        ping_bytes = json.dumps({"jsonrpc": "2.0", "id": 11, "method": "ping", "params": {}}).encode("utf-8")
        chunk_body = f"{len(ping_bytes):x}\r\n".encode("ascii") + ping_bytes + b"\r\n0\r\n\r\n"
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        conn.putrequest("POST", "/mcp")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Transfer-Encoding", "chunked")
        conn.endheaders(chunk_body)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        conn.close()
        self.assertEqual(resp.status, 200)
        self.assertEqual(json.loads(raw)["result"], {})

        # OPTIONS 预检返回 204
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        conn.request("OPTIONS", "/mcp")
        opt_resp = conn.getresponse()
        opt_resp.read()
        conn.close()
        self.assertEqual(opt_resp.status, 204)


if __name__ == "__main__":
    unittest.main()
