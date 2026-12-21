import io
import tempfile
import unittest
from contextlib import redirect_stderr
from datetime import date
from pathlib import Path
from unittest.mock import patch

from test_lifecycle import Fixture

from seasonarr.cli import main, run
from seasonarr.config import ConfigError


class DatePreview(unittest.TestCase):
    def test_reject_live_or_invalid_before_connecting(self):
        with patch("seasonarr.sync.Arr") as api, redirect_stderr(io.StringIO()):
            for flags in (
                ["--date", "2027-01-06"],
                ["--preview", "--date", "2027-02-29"],
                ["--preview", "--date", "20270106"],
            ):
                with self.assertRaises(SystemExit):
                    main(["sync", *flags])
            with self.assertRaises(ConfigError):
                run(Path("."), day=date(2027, 1, 6))
            api.assert_not_called()

    def test_calendar_changes_but_library_does_not(self):
        api = Fixture()
        with tempfile.TemporaryDirectory() as tmp, patch("seasonarr.sync.Arr", return_value=api):
            Path(tmp, "seasonarr.yml").write_text(
                "radarr:\n  test: {base_url: 'http://lab', api_key: test}\n"
                "seasons:\n  christmas: {start: '11-15', end: '01-05'}\n"
            )
            for day, cleanup in [("2027-01-05", False), ("2027-01-06", True)]:
                with self.assertLogs("seasonarr", level="INFO") as logs:
                    self.assertEqual(
                        main(["--config-dir", tmp, "sync", "--preview", "--date", day]), 0
                    )
                self.assertEqual("delete file" in str(logs.output), cleanup)
                self.assertEqual(api.writes, [])
