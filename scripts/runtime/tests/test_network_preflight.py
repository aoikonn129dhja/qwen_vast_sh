import hashlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import network_preflight


class NetworkPreflightTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[3] / "tmp"
        root.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=root)
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "model.safetensors"
        self.expected = hashlib.sha256(b"model").hexdigest()
        space = mock.patch.object(network_preflight, "enough_space", return_value=True)
        self.space = space.start()
        self.addCleanup(mock.patch.stopall)
        self.files = [("https://huggingface.co/example/model", self.path, self.expected)]

    def check_space(self, free_gb, missing_gb, torch_installed=True, partial=0):
        mock.patch.stopall()
        gb = network_preflight.GB
        if partial:
            self.path.with_name(self.path.name + ".part").write_bytes(b"x" * partial)
        missing = [("https://huggingface.co/example/model", self.path)] if missing_gb else []
        with mock.patch.object(network_preflight, "remote_size", return_value=missing_gb * gb), \
                mock.patch.object(network_preflight.importlib.util, "find_spec",
                                  return_value=object() if torch_installed else None), \
                mock.patch.dict(network_preflight.os.environ, {"WORKSPACE": self.temp.name}), \
                mock.patch.object(network_preflight.shutil, "disk_usage",
                                  return_value=mock.Mock(free=free_gb * gb)):
            return network_preflight.enough_space(missing)

    def test_rerun_with_all_models_needs_little_space(self):
        self.assertTrue(self.check_space(free_gb=5, missing_gb=0))

    def test_space_covers_missing_models_and_new_environment(self):
        self.assertFalse(self.check_space(free_gb=20, missing_gb=20))
        self.assertTrue(self.check_space(free_gb=22, missing_gb=20))
        self.assertFalse(self.check_space(free_gb=22, missing_gb=20, torch_installed=False))

    def test_unknown_size_does_not_stop_setup(self):
        mock.patch.stopall()
        with mock.patch.object(network_preflight, "remote_size", side_effect=OSError):
            self.assertTrue(network_preflight.enough_space([(self.files[0][0], self.path)]))

    def test_insufficient_space_stops_before_speed_test(self):
        self.space.return_value = False
        with mock.patch.object(network_preflight, "speed_probe") as probe:
            self.assertEqual(network_preflight.preflight(self.files, 10, 8, False, False), 1)
        probe.assert_not_called()

    def test_probe_reads_only_requested_bytes(self):
        class Response(io.BytesIO):
            def close(self):
                self.bytes_read = self.tell()
                super().close()

        response = Response(b"x" * 100)
        with mock.patch.object(network_preflight.urllib.request, "urlopen", return_value=response) as opened:
            with mock.patch.object(network_preflight.time, "monotonic", side_effect=[0, 1, 2]):
                self.assertEqual(network_preflight.speed_probe(self.files[0][0], 10),
                                 10 / network_preflight.MIB / 2)
        self.assertEqual(opened.call_args.args[0].get_header("Range"), "bytes=0-9")
        self.assertEqual(response.bytes_read, 10)

    def test_verified_file_skips_network(self):
        self.path.write_bytes(b"model")
        before = self.path.stat().st_mtime_ns
        with mock.patch.object(network_preflight, "speed_probe") as probe:
            self.assertEqual(network_preflight.preflight(self.files, 10, 8 * network_preflight.MIB,
                                                         False, False), 0)
        probe.assert_not_called()
        self.assertEqual(self.path.stat().st_mtime_ns, before)

    def test_bad_existing_file_stops_before_network_and_is_preserved(self):
        self.path.write_bytes(b"wrong")
        with mock.patch.object(network_preflight, "speed_probe") as probe:
            with self.assertRaisesRegex(RuntimeError, "Existing model SHA-256 differs"):
                network_preflight.preflight(self.files, 10, 8 * network_preflight.MIB,
                                            False, False)
        probe.assert_not_called()
        self.assertEqual(self.path.read_bytes(), b"wrong")

    def test_slow_host_stops_noninteractive_and_override_continues(self):
        with mock.patch.object(network_preflight, "speed_probe", return_value=2.0) as probe:
            self.assertEqual(network_preflight.preflight(self.files, 10, 8 * network_preflight.MIB,
                                                         False, False), 2)
            self.assertEqual(network_preflight.preflight(self.files, 10, 8 * network_preflight.MIB,
                                                         True, False), 0)
        self.assertEqual(probe.call_count, 2)
        self.assertFalse(self.path.exists())

    def test_slow_host_interactive_confirmation(self):
        self.assertTrue(network_preflight.allow_download(2, 10, False, True, lambda _: "y"))
        self.assertFalse(network_preflight.allow_download(2, 10, False, True, lambda _: "n"))

    def test_probe_failure_warns_and_continues(self):
        with mock.patch.object(network_preflight, "speed_probe", side_effect=OSError("offline")):
            self.assertEqual(network_preflight.preflight(self.files, 10, 8 * network_preflight.MIB,
                                                         False, False), 0)


if __name__ == "__main__":
    unittest.main()
