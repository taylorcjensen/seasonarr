import unittest
from unittest.mock import patch

from test_lifecycle import SEASONS, SPRING, Fixture

from seasonarr.api import ApiError
from seasonarr.config import Config, ConfigError
from seasonarr.sync import sync


class Isolation(unittest.TestCase):
    def test_one_bad_instance_does_not_stop_others(self):
        for failure in ("check", "library"):
            broken, working = Fixture(), Fixture(tv=True)
            cfg = Config((broken.instance, working.instance), SEASONS)
            with (
                patch("seasonarr.sync.Arr", side_effect=[broken, working]),
                patch.object(broken, failure, side_effect=ApiError("HTTP 401")),
                self.assertLogs("seasonarr", level="ERROR") as logs,
            ):
                self.assertFalse(sync(cfg, clock=lambda: SPRING))
            self.assertIn("radarr.example", str(logs.output))
            self.assertEqual(broken.writes, [])
            self.assertFalse(working.target["hasFile"])

    def test_config_change_still_aborts_everywhere(self):
        first, last = Fixture(), Fixture(tv=True)
        cfg = Config((first.instance, last.instance), SEASONS)
        with (
            patch("seasonarr.sync.Arr", side_effect=[first, last]),
            patch.object(first, "check", side_effect=ConfigError("config changed")),
            self.assertRaises(ConfigError),
        ):
            sync(cfg, clock=lambda: SPRING)
        self.assertEqual(last.writes, [])
