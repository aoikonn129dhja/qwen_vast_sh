"""Run the diagnosis script against local HTTP fixtures."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "comfy_diagnose.sh"


@unittest.skipUnless(sys.platform == "linux", "Linux /proc required")
class DiagnoseTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        self.root = self.workspace / ".qwen_runtime"
        (self.root / "state/registered").mkdir(parents=True)
        (self.root / "logs").mkdir()

    def serve(self, requests):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):
                pass
        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_port

    def run_script(self, gateway_port):
        environment = {key: value for key, value in os.environ.items()
                       if key not in ("COMFY_DIR", "PYTHON", "COMFY_LOG", "MODEL_ID", "RUNTIME_ROOT")}
        environment.update(WORKSPACE=str(self.workspace), COMFY_PORT=str(gateway_port))
        result = subprocess.run(["bash", str(SCRIPT)], env=environment, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return result.stdout

    def test_active_model_is_checked_without_waking_the_gateway(self):
        gateway, backend = [], []
        gateway_port, port = self.serve(gateway), self.serve(backend)
        (self.root / "state/registered/model-b.json").write_text(
            json.dumps({"runtime_type": "comfyui", "port": port}, indent=2), encoding="utf-8")
        (self.root / "state/active_model").write_text("model-b\n", encoding="utf-8")
        (self.root / "logs/model-b.log").write_text("secret prompt\nTraceback (most recent call last)\n", encoding="utf-8")
        output = self.run_script(gateway_port)
        self.assertIn("model-b", output)
        self.assertIn("[内部正常]", output)
        self.assertIn("Python例外", output)
        self.assertNotIn("secret prompt", output)
        self.assertEqual(gateway, ["/runtime/healthz"])
        self.assertIn("/system_stats", backend)

    def test_missing_setup_is_reported(self):
        self.assertIn("登録済みモデルがありません", self.run_script(self.serve([])))


if __name__ == "__main__":
    unittest.main()
