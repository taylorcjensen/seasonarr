import json
import unittest
from datetime import date
from unittest.mock import Mock, patch

from seasonarr.api import ApiError, Arr
from seasonarr.config import KEEP, Config, ConfigError, Instance, Window
from seasonarr.sizes import format_bytes
from seasonarr.status import calendar, format_status, status


class Status(unittest.TestCase):
    def setUp(self):
        self.config = Config(
            tuple(Instance(s, "main", "http://private", "secret") for s in ("radarr", "sonarr")),
            {"winter": Window("01-01", "12-31"), "other": Window("01-01", "12-31")},
        )
        self.movie = dict(
            id=1, title="Snow", monitored=False, tags=[1, 2, 3], hasFile=False, movieFileId=0
        )
        self.show = dict(id=2, title="Ice", monitored=True, tags=[1, 2])
        self.calls = []
        self.down = False
        self.enterContext(patch.object(Arr, "request", autospec=True, side_effect=self.request))

    def request(self, api, method, path, **query):
        self.assertEqual(method, "GET")
        self.calls.append(path)
        if self.down and not api.tv:
            raise ApiError("GET system/status: HTTP 503")
        if path == "system/status":
            return {"appName": api.instance.service}
        if path == "tag":
            return [dict(id=1, label="Winter"), dict(id=2, label="other"), dict(id=3, label=KEEP)]
        if path == "movie":
            return [self.movie, dict(id=9, tags=[])]
        if path == "series":
            return [self.show]
        if path == "queue/details":
            self.assertEqual(query, {api.parent_key: 2 if api.tv else 1})
            return [{}] if api.tv else []
        if path == "episode":
            self.assertEqual(query, {"seriesId": 2})
            base = dict(seriesId=2, monitored=True, airDateUtc="2000-01-01T00:00:00Z")
            return [
                dict(base, id=i, hasFile=bool(f), episodeFileId=f, monitored=i != 4)
                for i, f in enumerate([5, 5, 0, 0], 1)
            ]
        self.fail(path)

    def test_summary(self):
        result = status(self.config)
        self.assertTrue(result["ok"])
        self.assertEqual(
            self.calls, ["system/status", "tag", "movie", "system/status", "tag", "series"]
        )
        for row in result["seasons"].values():
            self.assertEqual((row["movies"], row["series"], row["excluded"]), (1, 1, 1))
        self.assertIn("radarr.main: connected", format_status(result))

    def test_drill(self):
        result = status(self.config, "WINTER")
        movie, show = [row["items"][0] for row in result["instances"]]
        self.assertTrue(movie["excluded"])
        self.assertFalse(movie["queued"])
        self.assertEqual((movie["files"], movie["missing"]), (0, 1))
        self.assertEqual((show["files"], show["missing"]), (1, 1))
        self.assertTrue(show["queued"])
        self.assertEqual(show["active_seasons"], ["other", "winter"])
        human = format_status(result)
        self.assertIn("'Snow': unmonitored", human)
        self.assertIn("excluded by seasonarr-keep", human)
        self.assertIn("'Ice': monitored", human)

    def test_drill_explains_policy_switches(self):
        for tag in self.config.seasons:
            self.config.seasons[tag] = Window("01-01", "12-31", search=False)
        self.assertIn("searches disabled", format_status(status(self.config, "winter")))
        for tag in self.config.seasons:
            self.config.seasons[tag] = Mock(search=True, delete=tag != "other")
            self.config.seasons[tag].includes.return_value = False
        self.assertIn("deletion disabled by other", format_status(status(self.config, "winter")))

    def test_storage_counts_shared_file_once_per_tag(self):
        self.movie.update(hasFile=True, movieFileId=5, sizeOnDisk=512)
        self.show.update(statistics={"sizeOnDisk": 1024, "episodeFileCount": 2})
        result = status(self.config, "winter")
        for row in result["seasons"].values():
            self.assertEqual(row["size_bytes"], 1536)
        self.assertEqual(result["instances"][1]["items"][0]["size_bytes"], 1024)
        self.assertIn("1.5 KiB", format_status(result))
        self.assertEqual(format_bytes(0), "0 B")
        self.assertEqual(format_bytes(1024**3), "1.0 GiB")

    def test_unknown_storage(self):
        self.show.update(statistics={"sizeOnDisk": 1024})
        self.movie.update(hasFile=True, movieFileId=5)
        for size in (None, -1, True, "1024"):
            self.movie["sizeOnDisk"] = size
            result = status(self.config)
            self.assertIsNone(result["seasons"]["winter"]["size_bytes"])
            self.assertIn("size unknown", format_status(result))

    def test_partial_outage(self):
        self.show.update(statistics={"sizeOnDisk": 1024})
        self.down = True
        result = status(self.config, "winter")
        self.assertFalse(result["ok"])
        self.assertIsNone(result["seasons"]["winter"]["size_bytes"])
        self.assertIn("HTTP 503", format_status(result))
        self.assertEqual(result["seasons"]["winter"]["series"], 1)
        self.assertNotIn("secret", json.dumps(result))
        self.assertNotIn("private", json.dumps(result))

    def test_calendar(self):
        leap = Window("02-29", "02-29")
        self.assertEqual(calendar(leap, date(2096, 3, 1))["next_change"], "2104-02-29")
        winter = Window("11-01", "01-01")
        self.assertEqual(calendar(winter, date(2026, 12, 31))["next_change"], "2027-01-02")
        bad = Mock(search=True, delete=True)
        bad.includes.side_effect = [True, ConfigError("secret")]
        self.config.seasons["other"] = bad
        result = status(self.config)
        self.assertFalse(result["ok"])
        self.assertTrue(result["seasons"]["other"]["active"])
        self.assertNotIn("secret", format_status(result))

    def test_unknown_season(self):
        with self.assertRaises(ConfigError):
            status(self.config, "unknown")
        self.assertEqual(self.calls, [])
