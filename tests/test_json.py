import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from unittest.mock import patch

from test_lifecycle import Fixture

from seasonarr.api import ApiError
from seasonarr.cli import main


class JsonOutput(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name, "seasonarr.yml")
        self.path.write_text(
            "radarr:\n  test: {base_url: 'http://lab', api_key: private-value}\n"
            "seasons:\n  christmas: {start: '11-15', end: '01-05'}\n"
        )
        self.api = Fixture()

    def invoke(self, *args, expected=0):
        with patch("seasonarr.sync.Arr", return_value=self.api), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["--config-dir", str(self.path.parent), *args, "--json"]), expected)
        self.assertNotIn("private-value", out.getvalue())
        self.assertNotIn("/library/", out.getvalue())
        return json.loads(out.getvalue())

    def test_status_and_doctor(self):
        with patch("seasonarr.status.Arr", return_value=self.api):
            report = self.invoke("status", "christmas")
            self.assertEqual(report["instances"][0]["items"][0]["title"], "Test")
        with patch("seasonarr.cli.doctor", return_value={"ok": True, "checks": []}):
            self.assertTrue(self.invoke("doctor")["ok"])
        self.assertEqual(self.api.writes, [])

    def test_preview(self):
        report = self.invoke("sync", "--preview", "--date", "2027-01-06")
        self.assertTrue(report["preview"])
        self.assertTrue(report["ok"])
        self.assertEqual(report["date"], "2027-01-06")
        app = report["instances"][0]
        self.assertEqual(app["matched"], 1)
        self.assertEqual([row["action"] for row in app["actions"]], ["unmonitor", "delete"])
        self.assertEqual(app["actions"][1]["file_id"], 8)
        self.assertEqual(self.api.writes, [])

    def test_live_failure_does_not_report_successful_deletion(self):
        other = "04-01" if date.today().month != 4 else "05-01"
        self.path.write_text(self.path.read_text().replace("11-15", other).replace("01-05", other))
        with patch.object(self.api, "delete_file", side_effect=ApiError("HTTP 401")):
            report = self.invoke("sync", expected=1)
        self.assertFalse(report["preview"])
        self.assertFalse(report["ok"])
        app = report["instances"][0]
        self.assertTrue(app["errors"])
        self.assertEqual([row["action"] for row in app["actions"]], ["unmonitor"])

    def test_bad_config(self):
        self.path.write_text("api_key: [private-value")
        report = self.invoke("sync", expected=1)
        self.assertFalse(report["ok"])
        self.assertTrue(report["errors"])
