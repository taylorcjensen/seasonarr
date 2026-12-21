import unittest

from test_lifecycle import SEASONS, SPRING, WINTER, Fixture

from seasonarr.sync import run_instance


class EpisodeNames(unittest.TestCase):
    def setUp(self):
        self.api = Fixture(tv=True)
        self.api.target.update(seasonNumber=0, episodeNumber=2, title="The Special")

    def test_search_names_only_eligible_episodes_and_escapes_titles(self):
        self.api.missing()
        self.api.episodes.extend(
            [
                dict(self.api.target, id=10, episodeNumber=3, title="Snow\nERROR\x1b"),
                dict(self.api.target, id=11, episodeNumber=4, title="Queued"),
            ]
        )
        self.api.queue = [{"episodeId": 11}]
        with self.assertLogs("seasonarr", level="DEBUG") as logs:
            self.assertTrue(run_instance(self.api, SEASONS, lambda: WINTER, False))
        info = next(line for line in logs.output if "search for" in line)
        self.assertIn("'Test': search for missing episodes: S00E02 'The Special'", info)
        self.assertIn(r"S00E03 'Snow\nERROR\x1b'", info)
        self.assertNotIn("Queued", info)
        self.assertNotIn("ID", info)
        debug = next(line for line in logs.output if line.startswith("DEBUG:"))
        self.assertIn("series ID 1, episode IDs [9, 10]", debug)
        self.assertEqual(self.api.writes[0][2]["episodeIds"], [9, 10])

    def test_preview_shared_delete_with_partial_metadata(self):
        self.api.episodes.extend(
            [
                dict(self.api.target, id=10, episodeNumber=3, title=None),
                dict(self.api.target, id=11, seasonNumber=False, title=" "),
            ]
        )
        with self.assertLogs("seasonarr") as logs:
            self.assertTrue(run_instance(self.api, SEASONS, lambda: SPRING, True))
        deletes = [line for line in logs.output if "delete file" in line]
        self.assertEqual(len(deletes), 1)
        self.assertIn("[preview] example: 'Test': delete file 8", deletes[0])
        self.assertIn("S00E02 'The Special', S00E03, episode ID 11", deletes[0])
        self.assertEqual(self.api.writes, [])
