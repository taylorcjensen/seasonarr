import unittest
from unittest.mock import patch

from test_lifecycle import SEASONS, SPRING, Fixture

from seasonarr.api import ApiError
from seasonarr.report import InstanceResult
from seasonarr.sync import run_instance


class Sizes(unittest.TestCase):
    def test_count_shared_file_once(self):
        api = Fixture(tv=True)
        api.episodes.append(dict(api.target, id=11))
        api.file["size"] = 2048
        for preview in (True, False):
            result = InstanceResult("sonarr", "test")
            self.assertTrue(run_instance(api, SEASONS, lambda: SPRING, preview, result))
            self.assertEqual(result.removal_bytes, 2048)
            self.assertIn("2.0 KiB", result.totals(preview))
            self.assertEqual(len(result.removals), 1)

    def test_no_guesses_or_false_success(self):
        api = Fixture()
        result = InstanceResult("radarr", "test")
        self.assertTrue(run_instance(api, SEASONS, lambda: SPRING, True, result))
        self.assertIsNone(result.removal_bytes)
        result = InstanceResult("radarr", "test")
        with patch.object(api, "delete_file", side_effect=ApiError("failed")):
            self.assertFalse(run_instance(api, SEASONS, lambda: SPRING, False, result))
        self.assertEqual(result.removal_bytes, 0)
        self.assertEqual(result.removals, [])
