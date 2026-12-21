import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from seasonarr.config import ConfigError, load
from seasonarr.sync import sync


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

    def test_moving_holiday(self):
        spec = "holiday: Thanksgiving Day, country: US, before: 1, after: 2"
        season = self.parse(spec)
        for day, active in [(24, False), (25, True), (26, True), (28, True), (29, False)]:
            self.assertEqual(season.includes(date(2026, 11, day)), active)
        self.assertFalse(season.includes(date(2027, 11, 28)))
        self.assertEqual(season, self.parse(spec))

    def test_year_boundaries_and_no_observed_day(self):
        new_year = self.parse("holiday: New Year's Day, country: US, before: 1")
        self.assertTrue(new_year.includes(date(2026, 12, 31)))
        self.assertFalse(new_year.includes(date(2023, 1, 2)))
        christmas = self.parse("holiday: Christmas Day, country: US, after: 7")
        self.assertTrue(christmas.includes(date(2027, 1, 1)))
        self.assertFalse(christmas.includes(date(2027, 1, 2)))

    def test_localized_subdivision(self):
        season = self.parse("holiday: Heilige Drei Könige, country: DE, subdiv: BY, language: de")
        self.assertTrue(season.includes(date(2026, 1, 6)))

    def test_unresolved_or_ambiguous_never_inactive(self):
        for spec in (
            "holiday: Thanksgiving, country: US",
            "holiday: thanksgiving day, country: US",
            "holiday: National Day, country: CN",
            "holiday: Christmas Day, country: ZZ",
            "holiday: Christmas Day, country: US, subdiv: ZZ",
            "holiday: Christmas Day, country: US, language: zz",
        ):
            with self.subTest(spec=spec), self.assertRaises(ConfigError):
                self.parse(spec).includes(date(2026, 5, 1))

    def test_resolution_uses_requested_year_only(self):
        spec = "holiday: Juneteenth National Independence Day, country: US"
        self.assertTrue(self.parse(spec).includes(date(2021, 6, 19)))
        with self.assertRaises(ConfigError):
            self.parse(spec).includes(date(2020, 6, 19))
        with self.assertRaises(ConfigError):
            self.parse(spec + ", after: 1").includes(date(2021, 1, 1))

    def test_unresolved_prevents_all_writes(self):
        with tempfile.TemporaryDirectory() as directory, patch("seasonarr.sync.Arr") as api:
            root = Path(directory)
            (root / "seasonarr.yml").write_text(
                "radarr: {main: {base_url: http://localhost, api_key: dummy}}\n"
                "seasons:\n  good: {start: 10-01, end: 11-02}\n"
                "  bad: {country: US, holiday: Unknown Day}\n"
            )
            with self.assertRaises(ConfigError):
                sync(load(root))
            api.assert_not_called()

    def test_invalid_holiday_spec(self):
        for spec in (
            "holiday: Christmas Day",
            "holiday: [], country: US",
            "holiday: Christmas Day, country: US, before: -1",
            "holiday: Christmas Day, country: US, after: 367",
            "holiday: Christmas Day, country: US, after: 1.5",
            "holiday: Christmas Day, country: US, start: 01-01, end: 02-01",
        ):
            with self.subTest(spec=spec), self.assertRaises(ConfigError):
                self.parse(spec)

    def test_season_flags(self):
        for spec in (
            "start: 01-01, end: 01-01",
            "dates: [{start: 01-01, end: 01-01}]",
            "holiday: New Year's Day, country: US",
        ):
            with self.subTest(spec=spec):
                default = self.parse(spec)
                self.assertIs(default.search, True)
                self.assertIs(default.delete, True)
                self.assertEqual(default, self.parse(spec + ", search: true, delete: true"))
                self.assertIs(self.parse(spec + ", search: false").search, False)
                keep = self.parse(spec + ", delete: false")
                self.assertIs(keep.search, True)
                self.assertIs(keep.delete, False)
                self.assertTrue(keep.includes(date(2027, 1, 1)))

    def test_invalid_flags(self):
        for spec in (
            "start: 01-01, end: 02-01, delete: yes",
            "start: 01-01, end: 02-01, search: 0",
            "start: 01-01, end: 02-01, delete: []",
            "dates: [{start: 01-01, end: 02-01, search: false}]",
        ):
            with self.subTest(spec=spec), self.assertRaises(ConfigError):
                self.parse(spec)
