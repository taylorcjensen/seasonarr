import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from test_lifecycle import SEASONS, SPRING, Fixture

from seasonarr.config import Config, ConfigError, load
from seasonarr.report import InstanceResult
from seasonarr.sync import run_instance, sync


def limited(limit, tv=False):
    api = Fixture(tv)
    api.instance = replace(api.instance, max_deletions=limit)
    return api


class Limits(unittest.TestCase):
    def test_config(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "seasonarr.yml"
            base = "seasons: {}\nradarr:\n  test: {base_url: http://lab, api_key: test, max_deletions: "
            path.write_text(base + "0}")
            self.assertEqual(load(root).instances[0].max_deletions, 0)
            for bad in ("-1", "true", "1.5", "null", "[]"):
                path.write_text(base + bad + "}")
                with self.assertRaises(ConfigError):
                    load(root)

    def test_all_or_nothing_and_instance_local(self):
        blocked, allowed = limited(0), limited(1, tv=True)
        allowed.episodes.append(dict(allowed.target, id=10))
        cfg = Config((blocked.instance, allowed.instance), SEASONS)
        with patch("seasonarr.sync.Arr", side_effect=[blocked, allowed]):
            self.assertFalse(sync(cfg, clock=lambda: SPRING))
        self.assertEqual(blocked.writes, [])
        self.assertFalse(allowed.target["hasFile"])

    def test_larger_plan_blocks_even_the_first_file(self):
        api = limited(1)
        items = {i: dict(api.parent, id=i, movieFileId=i) for i in (1, 2)}
        items[3] = dict(api.parent, id=3, tags=[5], monitored=False)
        api.library = lambda: list(items.values())
        api.one = lambda kind, key: (
            items[key] if kind == "movie" else dict(api.file, id=key, movieId=key)
        )
        api.related = lambda *args: []
        for preview in (True, False):
            result = InstanceResult("radarr", "test")
            with patch.object(api, "monitor") as monitor:
                monitor.side_effect = lambda key, enabled: items[key].update(monitored=enabled)
                self.assertFalse(run_instance(api, SEASONS, lambda: SPRING, preview, result))
                self.assertIn("2 files", result.errors[0])
                self.assertEqual([a["action"] for a in result.actions], ["monitor"])
            self.assertEqual(api.writes, [])

    def test_late_change_cannot_expand_plan(self):
        api = limited(0)
        with patch.object(api, "related", side_effect=[[{"movieId": 1}], []]):
            self.assertFalse(run_instance(api, SEASONS, lambda: SPRING, False))
        self.assertTrue(api.target["hasFile"])

    def test_skip_queued_files_in_plan(self):
        api = limited(0)
        api.queue = [{"movieId": 1}]
        self.assertTrue(run_instance(api, SEASONS, lambda: SPRING, False))
        self.assertFalse(api.parent["monitored"])
        self.assertTrue(api.target["hasFile"])
