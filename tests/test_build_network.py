import json
import os
import socket
import ssl
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from scripts import vscode_build as build


class BuildNetworkTests(unittest.TestCase):
    def test_accepts_user_port_without_assuming_other_ports(self):
        for value in ["17891", "127.0.0.1:17891", "http://127.0.0.1:17891"]:
            self.assertEqual(build.proxy_url(value), "http://127.0.0.1:17891")
        for value in ["socks5://127.0.0.1:17891", "http://user:password@127.0.0.1:17891", "http://localhost:99999"]:
            with self.assertRaises(build.BuildError): build.proxy_url(value)

    def test_project_proxy_reaches_child_process_environment(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(build, "ROOT", Path(tmp)), patch.dict(os.environ, {}, clear=True), patch.object(build.urllib.request, "install_opener"):
            path = Path(tmp) / ".local-data/build-network.json"; path.parent.mkdir(); path.write_text(json.dumps({"proxy": "127.0.0.1:17891"}), encoding="utf-8")
            build.configure_proxy()
            for key in ["HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"]:
                self.assertEqual(os.environ[key], "http://127.0.0.1:17891")
            build.configure_proxy("127.0.0.1:18000")
            self.assertEqual(os.environ["https_proxy"], "http://127.0.0.1:18000")
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["proxy"], "127.0.0.1:17891")

    def test_distinguishes_network_causes(self):
        cases = [(socket.gaierror(-2, "name not known"), "DNS"),
                 (ConnectionRefusedError(61, "refused"), "连接被拒绝"),
                 (TimeoutError("timed out"), "超时"),
                 (ssl.SSLCertVerificationError(1, "verify failed"), "证书")]
        for reason, expected in cases:
            with self.subTest(expected=expected):
                self.assertIn(expected, build.network_error(urllib.error.URLError(reason)))
        error = urllib.error.HTTPError("https://api.github.com", 403, "Forbidden", {"X-RateLimit-Remaining": "0"}, None)
        self.assertIn("限流", build.network_error(error))
        error.close()

    def test_fetch_preserves_specific_error(self):
        error = urllib.error.URLError(ConnectionRefusedError(61, "refused"))
        with patch.object(build.urllib.request, "urlopen", side_effect=error):
            with self.assertRaisesRegex(build.BuildError, "连接被拒绝"):
                build.fetch_bytes("https://api.github.com", timeout=1)
