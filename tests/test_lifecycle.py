"""Exercise the client paths and persisted state against in-memory v3 responses."""

import tempfile
import unittest
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from seasonarr.api import Arr
from seasonarr.config import Config, Instance, Window
from seasonarr.state import ledger, scope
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
            monitored=False,
            added="2026-01-01",
            tvdbId=20,
            tmdbId=30,
        )
        self.part = (
            dict(
                id=9,
                episodeNumber=2,
                seasonNumber=1,
                seriesId=1,
                monitored=True,
                airDateUtc="2026-02-01T12:00:00Z",
            )
            if tv
            else self.parent
        )
        self.part.update(hasFile=False, isAvailable=True, episodeFileId=0, movieFileId=0)
        self.history_rows = []
        self.queue = []
        self.writes = []
        self.extra = []
        self.release = dict(
            guid="private-query",
            indexerId=2,
            indexer="test",
            approved=True,
            downloadAllowed=True,
            rejected=False,
            temporarilyRejected=False,
            rejections=[],
            mappedMovieId=1,
            mappedSeriesId=1,
            fullSeason=False,
            mappedSeasonNumber=1,
            mappedEpisodeNumbers=[2],
        )
        self.source = "InteractiveSearch"
        self.target = {"seriesId": 1, "episodeId": 9} if tv else {"movieId": 1}

    def request(self, method, path, body=None, **query):
        return deepcopy(self.response(method, path, body, query))

    def response(self, method, path, body, query):
        if method != "GET":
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
            assert query == {"seriesId": 1}
            return [self.part, *self.extra]
        if path == "episode/9":
            return self.part
        if path == "queue/details":
            return self.queue
        if path == "history/" + self.kind:
            return self.history_rows
        if path == "release" and method == "GET":
            assert query == ({"episodeId": 9} if self.tv else {"movieId": 1})
            return [self.release]
        if path == "release" and method == "POST":
            assert body == {"guid": "private-query", "indexerId": 2}
            self.history_rows.append(
                dict(
                    id=11,
                    date=WINTER.isoformat(),
                    eventType="grabbed",
                    downloadId="demo",
                    data={"guid": body["guid"], "indexer": "test", "releaseSource": self.source},
                    **self.target,
                )
            )
            return body
        if path == self.file_kind + "/8":
            if method == "GET":
                return self.file
            if method == "DELETE":
                self.part.update(hasFile=False, movieFileId=0, episodeFileId=0)
                return {}
        raise AssertionError((method, path, query))

    def imported(self):
        self.part.update(hasFile=True, movieFileId=8, episodeFileId=8)
        self.file = dict(
            id=8,
            size=123,
            path="/library/Test/test.mkv",
            dateAdded=WINTER.isoformat(),
            **{self.parent_key: 1},
        )
        self.history_rows.append(
            dict(
                id=12,
                eventType="downloadFolderImported",
                downloadId="demo",
                data={"FileId": "8", "size": "123", "importedPath": self.file["path"]},
                **self.target,
            )
        )


class Lifecycle(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.api = Fixture()

    def run_at(self, now, preview=False, seasons=None):
        cfg = Config((self.api.instance,), SEASONS if seasons is None else seasons)
        with patch("seasonarr.sync.Arr", return_value=self.api), ledger(self.root, preview) as db:
            return sync(cfg, db, clock=lambda: now)

    def receipts(self):
        with ledger(self.root, True) as db:
            return db.receipts(scope(self.api.instance))

    def acquire(self):
        self.assertTrue(self.run_at(WINTER))
        self.assertEqual(self.api.writes[-1][0], "POST")
        self.api.imported()
        self.assertTrue(self.run_at(WINTER))
        self.assertTrue(next(iter(self.receipts().values())).file)
        self.assertNotIn("private-query", repr(self.receipts()))
        self.api.writes.clear()

    def lifecycle(self):
        self.acquire()
        with self.assertLogs("seasonarr", level="INFO") as output:
            self.assertTrue(self.run_at(SPRING, preview=True))
        self.assertIn("delete file 8", str(output.output))
        self.assertFalse(self.api.writes)
        self.assertTrue(self.receipts())
        self.assertTrue(self.run_at(SPRING))
        self.assertEqual(
            [w[:2] for w in self.api.writes],
            [("PUT", self.api.kind + "/editor"), ("DELETE", self.api.file_kind + "/8")],
        )
        self.assertFalse(self.receipts())
        self.assertFalse(self.api.part["hasFile"])
        self.assertEqual(self.api.parent["tags"], [4])
        self.api.writes.clear()
        self.run_at(SPRING)
        self.assertFalse(self.api.writes)

    def test_radarr_cycle(self):
        self.lifecycle()

    def test_sonarr_cycle(self):
        self.api = Fixture(True)
        self.lifecycle()
        self.assertTrue(self.api.part["monitored"])

    def test_new_preview_creates_no_state(self):
        self.run_at(WINTER, True)
        self.assertFalse(self.api.writes)
        self.assertFalse(list(self.root.iterdir()))

    def test_untagged_unrelated_or_keep(self):
        for tags in [[], [7], [4, 6], [4, 99]]:
            self.api.parent["tags"] = tags
            self.run_at(WINTER)
            self.assertFalse(self.api.writes)

    def test_removing_tag_forgets_even_if_readded(self):
        self.acquire()
        self.api.parent["tags"] = []
        self.run_at(SPRING)
        self.assertFalse(self.api.writes)
        self.assertFalse(self.receipts())
        self.api.parent["tags"] = [4]
        self.run_at(SPRING)
        self.assertTrue(self.api.part["hasFile"])

    def test_removed_season_forgets(self):
        self.acquire()
        self.run_at(SPRING, seasons={})
        self.assertFalse(self.receipts())
        self.assertFalse(self.api.writes)

    def test_overlap(self):
        self.acquire()
        self.api.parent["tags"].append(5)
        self.run_at(SPRING)
        self.assertFalse(self.api.writes)
        self.assertTrue(self.receipts())

    def test_existing_file_never_owned(self):
        self.api.imported()
        self.run_at(WINTER)
        self.run_at(SPRING)
        self.assertTrue(self.api.part["hasFile"])
        self.assertFalse(self.receipts())

    def test_replacement(self):
        self.acquire()
        self.api.file["dateAdded"] = SPRING.isoformat()
        self.run_at(SPRING)
        self.assertTrue(self.api.part["hasFile"])
        self.assertFalse(self.receipts())

    def test_missing_database(self):
        self.acquire()
        (self.root / "state.sqlite3").unlink()
        self.run_at(SPRING)
        self.assertTrue(self.api.part["hasFile"])

    def test_missing_history(self):
        self.acquire()
        self.api.history_rows.clear()
        self.run_at(SPRING)
        self.assertTrue(self.api.part["hasFile"])

    def test_unrelated_import_before_first_observation(self):
        self.run_at(WINTER)
        self.api.imported()
        self.api.history_rows[-1]["downloadId"] = "someone else"
        self.run_at(SPRING)
        self.assertTrue(self.api.part["hasFile"])

    def test_pending_does_not_repeat_search(self):
        self.run_at(WINTER)
        self.api.writes.clear()
        self.run_at(WINTER)
        self.assertFalse(self.api.writes)

    def test_cannot_claim_rss_grab(self):
        self.api.source = "Rss"
        self.run_at(WINTER)
        self.assertFalse(self.receipts())

    def test_queue_blocks_removal(self):
        self.acquire()
        self.api.queue.append({"movieId": 1})
        self.run_at(SPRING)
        self.assertTrue(self.api.part["hasFile"])

    def test_mismatched_mapping_rejected(self):
        self.api.release["mappedMovieId"] = 2
        self.run_at(WINTER)
        self.assertNotIn("POST", [w[0] for w in self.api.writes])

    def test_sonarr_pack_and_shared_file(self):
        self.api = Fixture(True)
        self.api.release["fullSeason"] = True
        self.run_at(WINTER)
        self.assertFalse(self.receipts())
        self.api.release["fullSeason"] = False
        self.acquire()
        self.api.extra.append(dict(self.api.part, id=10))
        self.run_at(SPRING)
        self.assertTrue(self.api.part["hasFile"])

    def test_tag_removed_immediately_before_delete(self):
        self.acquire()
        original = self.api.history

        def concurrent_change(key):
            if not self.api.parent["monitored"]:
                self.api.parent["tags"] = []
            return original(key)

        with (
            patch.object(self.api, "history", side_effect=concurrent_change),
            self.assertLogs("seasonarr", level="ERROR"),
        ):
            self.assertFalse(self.run_at(SPRING))
        self.assertTrue(self.api.part["hasFile"])
