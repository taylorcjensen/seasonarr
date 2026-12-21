import tempfile
import unittest
from datetime import date
from pathlib import Path

from seasonarr.config import ConfigError, load


class Seasons(unittest.TestCase):
    def parse(self, spec):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "seasonarr.yml").write_text(
                "radarr: {main: {base_url: http://localhost, api_key: dummy}}\n"
                f"seasons: {{test: {{{spec}}}}}\n"
            )
            return load(root).seasons["test"]

    def test_multiple_windows(self):
        season = self.parse("dates: [{start: 12-25, end: 01-01}, {start: 07-04, end: 07-04}]")
        self.assertTrue(season.includes(date(2027, 1, 1)))
        self.assertFalse(season.includes(date(2027, 1, 2)))
        self.assertTrue(season.includes(date(2027, 7, 4)))

    def test_invalid_windows(self):
        for spec in (
            "dates: []",
            "dates: bad",
            "dates: [bad]",
            "dates: [{start: 01-01, end: 02-30}]",
            "dates: [{start: 01-01, end: 02-01, extra: true}]",
            "start: 01-01, end: 02-01, dates: [{start: 04-01, end: 05-01}]",
        ):
            with self.subTest(spec=spec), self.assertRaises(ConfigError):
                self.parse(spec)
