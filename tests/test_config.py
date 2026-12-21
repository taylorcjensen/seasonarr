import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from seasonarr.cli import main
from seasonarr.config import ConfigError, Window, create, load

EXAMPLE = """radarr:
  main:
    base_url: http://Radarr:7878/base/
    api_key: !secret local_key
  movies4k:
    base_url: !env MOVIES_URL
    api_key: !env MOVIES_KEY
seasons:
  special-night:
    start: "10-14"
    end: "12-11"
"""


class Calendar(unittest.TestCase):
    def test_inclusive(self):
        window = Window("10-14", "12-11")
        for month, day, expected in [
            (10, 13, False),
            (10, 14, True),
            (12, 11, True),
            (12, 12, False),
        ]:
            self.assertEqual(window.includes(date(2026, month, day)), expected)

    def test_wraps(self):
        window = Window("11-15", "01-05")
        for month, day, expected in [(11, 14, False), (11, 15, True), (1, 5, True), (1, 6, False)]:
            self.assertEqual(window.includes(date(2026, month, day)), expected)

    def test_one_day(self):
        window = Window("02-29", "02-29")
        self.assertTrue(window.includes(date(2028, 2, 29)))
        self.assertFalse(window.includes(date(2027, 2, 28)))


class Configuration(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.path = self.root / "seasonarr.yml"
        (self.root / "secrets.yml").write_text("local_key: hidden-token")
        env = patch.dict(os.environ, MOVIES_URL="http://movies", MOVIES_KEY="other-token")
        env.start()
        self.addCleanup(env.stop)

    def test_multi_instance_and_no_implicit_defaults(self):
        self.path.write_text(EXAMPLE)
        cfg = load(self.root)
        self.assertEqual(cfg.seasons, {"special-night": Window("10-14", "12-11")})
        self.assertEqual(cfg.instances[0].base_url, "http://radarr:7878/base")
        self.assertEqual(cfg.instances[0].api_key, "hidden-token")
        self.assertEqual(cfg.instances[1].api_key, "other-token")
        self.assertNotIn("token", repr(cfg))

    def test_conflicting_limits_on_default_port_aliases(self):
        for base, alias in [
            ("http://movies", "http://MOVIES:80/"),
            ("https://[::1]/base", "https://[::1]:443/base/"),
            ("http://movies:7878", "http://movies:07878"),
        ]:
            self.path.write_text(EXAMPLE.replace("http://Radarr:7878/base/", alias)
                                 .replace("api_key: !secret", "max_deletions: 0\n    api_key: !secret"))
            with patch.dict(os.environ, MOVIES_URL=base), self.assertRaisesRegex(ConfigError, "duplicate"):
                load(self.root)

    def test_create_once(self):
        create(self.root)
        with self.assertRaises(ConfigError):
            create(self.root)
        with self.assertRaises(ConfigError):
            load(self.root)
        self.path.write_text(self.path.read_text().replace("YOUR_", "TEST_"))
        self.assertEqual(
            set(load(self.root).seasons), {"christmas", "halloween", "thanksgiving", "valentines"}
        )

    def test_fail_closed(self):
        for src, bad in [
            ("10-14", "10-1"),
            ("10-14", "02-30"),
            ("special-night", "special night"),
            ("special-night", "seasonarr-keep"),
            ("local_key", "missing"),
            ("MOVIES_KEY", "UNSET_TEST_KEY"),
            ("special-night:", "special-night: {start: 01-01, end: 02-02}\n  SPECIAL-NIGHT:"),
            ("seasons:", "seasons: {}\nseasons:"),
            ("end:", "stop:"),
            ("http://Radarr:7878/base/", "http://key@hostname"),
            ("http://Radarr:7878/base/", "http://movies/"),
            ("api_key: !secret local_key", "api_key: !unsafe local_key"),
        ]:
            with self.subTest(bad=bad):
                self.path.write_text(EXAMPLE.replace(src, bad))
                with self.assertRaises(ConfigError):
                    load(self.root)

    def test_bad_yaml_does_not_log_credential_or_connect(self):
        self.path.write_text("api_key: [hidden-token")
        with (
            self.assertLogs("seasonarr", level="ERROR") as logs,
            patch("seasonarr.sync.Arr") as api,
        ):
            self.assertEqual(main(["--config-dir", str(self.root), "sync"]), 1)
        api.assert_not_called()
        self.assertNotIn("hidden-token", str(logs.output))
        self.assertFalse((self.root / "state.sqlite3").exists())
