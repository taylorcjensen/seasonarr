"""Run the same API paths in preview and live mode against a mutable library."""

import tempfile
import unittest
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from seasonarr.api import Arr
from seasonarr.cli import run
from seasonarr.config import Config, ConfigError, Instance, Window
from seasonarr.sync import sync

WINTER = datetime(2026, 12, 25, tzinfo=UTC)
SPRING = datetime(2027, 3, 1, tzinfo=UTC)
SEASONS = {"christmas": Window("11-15", "01-05"), "spring": Window("03-01", "04-01")}


class Fixture(Arr):
    def __init__(self, tv=False):
        super().__init__(Instance("sonarr" if tv else "radarr", "example", "http://lab", "fake"))
        self.parent = dict(
            id=1,
            title="Test",
            tags=[4],
            path="/library/Test",
            monitored=True,
            added="2026-01-01",
            tvdbId=20,
            tmdbId=30,
        )
        self.episodes = [dict(id=9, seriesId=1, monitored=True, airDateUtc="2026-02-01T12:00:00Z")]
        self.target = self.episodes[0] if tv else self.parent
        self.target.update(hasFile=True, isAvailable=True, episodeFileId=8, movieFileId=8)
        self.file = {"id": 8, self.parent_key: 1, "path": "/library/Test/test.mkv"}
        self.queue = []
        self.writes = []
        self.before_delete_check = None

    def missing(self):
        self.target.update(hasFile=False, movieFileId=0, episodeFileId=0)

    def request(self, method, path, body=None, **query):
        return deepcopy(self.response(method, path, body, query))

    def response(self, method, path, body, query):
        if method != "GET":
            if self.before_write:
                self.before_write()
            self.writes.append((method, path, body))
        if path == "system/status":
            return {"appName": self.instance.service.title()}
        if path == "tag":
            return [
                {"label": label, "id": key}
                for key, label in [
                    (4, "Christmas"),
                    (5, "spring"),
                    (6, "seasonarr-keep"),
                    (7, "other"),
                ]
            ]
        if path == self.kind:
            return [self.parent]
        if path == self.kind + "/1":
            return self.parent
        if path == self.kind + "/editor" and method == "PUT":
            assert body[self.parent_key + "s"] == [1]
            self.parent["monitored"] = body["monitored"]
            return []
        if path == "episode":
            if query == {"episodeFileId": 8}:
                return [e for e in self.episodes if e["episodeFileId"] == 8]
            assert query == {"seriesId": 1}
            return self.episodes
        if path == "queue/details":
            assert query == {self.parent_key: 1}
            return self.queue
        if path == "command" and method == "POST":
            return {"id": 123, "status": "queued"}
        if path == self.file_kind + "/8":
            if method == "GET":
                if self.before_delete_check:
                    self.before_delete_check()
                return self.file
            if method == "DELETE":
                self.missing()
                return {}
        raise AssertionError((method, path, query))


class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.api = Fixture()

    def run_at(self, now, preview=False, seasons=None):
        cfg = Config((self.api.instance,), SEASONS if seasons is None else seasons)
        with patch("seasonarr.sync.Arr", return_value=self.api):
            return sync(cfg, preview=preview, clock=lambda: now)

    def test_existing_movie_removed_first_run_then_returns(self):
        self.assertTrue(self.run_at(SPRING))
        self.assertEqual(
            self.api.writes,
            [
                ("PUT", "movie/editor", {"movieIds": [1], "monitored": False}),
                ("DELETE", "moviefile/8", None),
            ],
        )
        self.assertEqual(self.api.parent["tags"], [4])
        self.api.writes.clear()
        self.assertTrue(self.run_at(SPRING))
        self.assertEqual(self.api.writes, [])
        self.assertTrue(self.run_at(WINTER.replace(year=2027)))
        self.assertEqual(
            self.api.writes,
            [
                ("PUT", "movie/editor", {"movieIds": [1], "monitored": True}),
                ("POST", "command", {"name": "MoviesSearch", "movieIds": [1]}),
            ],
        )

    def test_late_import_removed_even_if_unmonitored(self):
        self.api.parent["monitored"] = False
        self.assertTrue(self.run_at(SPRING))
        self.assertEqual(self.api.writes, [("DELETE", "moviefile/8", None)])

    def test_preview_shows_deletion_without_writes(self):
        for tv in (True, False):
            self.api = Fixture(tv)
            with self.assertLogs("seasonarr", level="INFO") as output:
                self.assertTrue(self.run_at(SPRING, preview=True))
            self.assertIn("unmonitor", str(output.output))
            self.assertIn("delete file 8", str(output.output))
            self.assertEqual(self.api.writes, [])

    def test_no_matching_tag_or_keep_override(self):
        for tags in ([], [7], [4, 6], [4, 99], None):
            self.api.parent["tags"] = tags
            self.assertTrue(self.run_at(SPRING))
        self.api.parent["tags"] = [4]
        self.assertTrue(self.run_at(SPRING, seasons={}))
        self.assertEqual(self.api.writes, [])

    def test_any_active_tag_wins(self):
        self.api.parent["tags"] = [4, 5, 7]
        self.assertTrue(self.run_at(SPRING))
        self.assertTrue(self.run_at(WINTER))
        self.assertEqual(self.api.writes, [])

    def test_no_search_for_unavailable_or_queued_movie(self):
        self.api.missing()
        self.api.parent["isAvailable"] = False
        self.assertTrue(self.run_at(WINTER))
        self.api.parent["isAvailable"] = True
        self.api.queue = [{"movieId": 1}]
        self.assertTrue(self.run_at(WINTER))
        self.assertEqual(self.api.writes, [])

    def test_wait_for_download_before_removing(self):
        self.api.queue = [{"movieId": 1}]
        self.assertTrue(self.run_at(SPRING))
        self.assertTrue(self.api.target["hasFile"])
        self.api.queue = []
        self.assertTrue(self.run_at(SPRING))
        self.assertFalse(self.api.target["hasFile"])

    def test_change_before_delete_aborts(self):
        for change in [
            dict(tags=[]),
            dict(tags=[4, 5]),
            dict(tags=[4, 6]),
            dict(path="/other"),
            dict(movieFileId=55),
            dict(monitored=True),
            dict(tmdbId=90),
        ]:
            with self.subTest(change=change), self.assertLogs("seasonarr", level="ERROR"):
                self.api = Fixture()
                self.api.before_delete_check = lambda change=change: self.api.parent.update(change)
                self.assertFalse(self.run_at(SPRING))
                self.assertTrue(self.api.target["hasFile"])

    def test_different_parent_never_deleted(self):
        for tv in (True, False):
            self.api = Fixture(tv)
            self.api.file[self.api.parent_key] = 42
            with self.assertLogs("seasonarr", level="ERROR"):
                self.assertFalse(self.run_at(SPRING))
            self.assertTrue(self.api.target["hasFile"])

    def test_tv_removes_shared_file_once(self):
        self.api = Fixture(True)
        self.api.episodes.append(dict(self.api.target, id=10))
        self.assertTrue(self.run_at(SPRING))
        self.assertEqual(
            self.api.writes,
            [
                ("PUT", "series/editor", {"seriesIds": [1], "monitored": False}),
                ("DELETE", "episodefile/8", None),
            ],
        )

    def test_changed_episode_mapping(self):
        self.api = Fixture(True)
        self.api.before_delete_check = lambda: self.api.target.update(seriesId=2)
        with self.assertLogs("seasonarr", level="ERROR"):
            self.assertFalse(self.run_at(SPRING))
        self.assertTrue(self.api.target["hasFile"])

    def test_tv_search_only_missing_aired_monitored_not_queued(self):
        self.api = Fixture(True)
        self.api.missing()
        self.api.episodes.extend(
            [
                dict(self.api.target, id=10, monitored=False),
                dict(self.api.target, id=11, airDateUtc="2030-01-01T00:00:00Z"),
                dict(self.api.target, id=12, episodeFileId=11, hasFile=True),
                dict(self.api.target, id=13),
            ]
        )
        self.api.queue = [{"episodeId": 13}]
        self.assertTrue(self.run_at(WINTER, preview=True))
        self.assertEqual(self.api.writes, [])
        self.assertTrue(self.run_at(WINTER))
        self.assertEqual(
            self.api.writes, [("POST", "command", {"name": "EpisodeSearch", "episodeIds": [9]})]
        )

    def test_unknown_queue_mapping_blocks_tv_remove_and_search(self):
        self.api = Fixture(True)
        self.api.queue = [{"seriesId": 1}]
        self.api.parent["monitored"] = False
        self.assertTrue(self.run_at(SPRING))
        self.api.missing()
        self.api.parent["monitored"] = True
        self.assertTrue(self.run_at(WINTER))
        self.assertEqual(self.api.writes, [])

    def test_legacy_auto_upgrade_cannot_silently_delete_existing_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "seasonarr.yml").write_text(
                "radarr:\n  test: {base_url: 'http://lab', api_key: test}\nseasons: {}\n"
            )
            legacy = root / "state.sqlite3"
            legacy.write_bytes(b"not a database")
            with patch("seasonarr.sync.Arr", return_value=self.api):
                self.assertTrue(run(root, preview=True))
                with self.assertRaisesRegex(ConfigError, "Upgrading"):
                    run(root)
            self.assertEqual(legacy.read_bytes(), b"not a database")
            self.assertEqual(self.api.writes, [])

    def test_cli_needs_no_writable_state_and_rechecks_config(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "seasonarr.yml"
            path.write_text(
                "radarr:\n  test: {base_url: 'http://lab', api_key: test}\nseasons:\n  christmas: {start: '01-01', end: '12-31'}\n"
            )

            def client(instance, before_write):
                self.api.before_write = before_write
                return self.api

            self.api.missing()
            with patch("seasonarr.sync.Arr", side_effect=client):
                self.assertTrue(run(root, preview=True))
                self.assertTrue(run(root))
                self.assertEqual(list(root.iterdir()), [path])
                path.write_text(path.read_text().replace("christmas:", "spring:"))
                with self.assertRaises(ConfigError):
                    self.api.before_write()
