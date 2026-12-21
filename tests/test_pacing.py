import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, call, patch

from test_lifecycle import SEASONS, WINTER, Fixture

from seasonarr.config import ConfigError, load
from seasonarr.sync import run_instance


class Pacing(unittest.TestCase):
    def test_instance_setting(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "seasonarr.yml"
            base = """seasons: {}
radarr:
  main: {base_url: http://movies, api_key: fake}
sonarr:
  tv:
    base_url: http://tv
    api_key: fake
    search_delay_seconds: """
            path.write_text(base + "4")
            self.assertEqual([i.search_delay_seconds for i in load(root).instances], [0, 4])
            for bad in ("-1", "1.5", "true", "", "[]", "!env TEST", "4\n    unknown: 1"):
                path.write_text(base + bad)
                with self.subTest(bad=bad), self.assertRaises(ConfigError):
                    load(root)

    def setUp(self):
        self.sleep = self.enterContext(patch("seasonarr.sync.time.sleep"))

    def library(self, tv=False, delay=4):
        api = Fixture(tv)
        api.instance = replace(api.instance, search_delay_seconds=delay)
        api.missing()
        self.items = {i: dict(api.parent, id=i) for i in (1, 2, 3)}
        self.queue = {i: [] for i in self.items}
        self.episodes = {i: [dict(api.target, seriesId=i, id=i)] for i in self.items}
        api.library = lambda: list(self.items.values())
        api.one = lambda kind, key: self.items[key].copy()
        related = {"queue/details": self.queue, "episode": self.episodes}
        api.related = lambda path, key: related[path][key]
        api.search = Mock(wraps=api.search)
        return api

    def run_sync(self, api, preview=False):
        return run_instance(api, SEASONS, lambda: WINTER, preview)

    def test_between_commands_only_and_reset_each_run(self):
        api = self.library()
        self.queue[2].append({"movieId": 2})
        events = Mock()
        events.attach_mock(api.search, "search")
        events.attach_mock(self.sleep, "sleep")
        self.assertTrue(self.run_sync(api))
        self.assertTrue(self.run_sync(api))
        self.assertEqual(events.mock_calls, [call.search([1]), call.sleep(4), call.search([3])] * 2)

    def test_preview_and_zero_never_wait(self):
        api = self.library()
        self.assertTrue(self.run_sync(api, preview=True))
        self.assertEqual(api.writes, [])
        api = self.library(delay=0)
        self.assertTrue(self.run_sync(api))
        self.assertEqual(api.search.call_args_list, [call([1]), call([2]), call([3])])
        self.sleep.assert_not_called()

    def test_recheck_movie_and_continue_without_second_wait(self):
        for change in ({"isAvailable": False}, {"hasFile": True, "movieFileId": 9}, {"tags": []}):
            with self.subTest(change=change):
                api = self.library()
                self.sleep.reset_mock()
                self.sleep.side_effect = lambda _, data=change: self.items[2].update(data)
                self.assertEqual(self.run_sync(api), "tags" not in change)
                self.assertEqual(api.search.call_args_list, [call([1]), call([3])])
                self.sleep.assert_called_once_with(4)

    def test_rebuild_episode_batch_after_wait(self):
        api = self.library(tv=True, delay=7)
        self.episodes[2].append(dict(self.episodes[2][0], id=10))

        def during_wait(seconds):
            self.queue[2].append({"episodeId": 2})
            self.episodes[2][1]["monitored"] = False
            self.episodes[2].append(dict(self.episodes[2][0], id=11))
            self.queue[3].append({})

        self.sleep.side_effect = during_wait
        self.assertTrue(self.run_sync(api))
        self.assertEqual(api.search.call_args_list, [call([1]), call([11])])
        self.sleep.assert_called_once_with(7)
