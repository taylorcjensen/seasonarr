import unittest
from dataclasses import replace

from test_lifecycle import SEASONS, SPRING, WINTER, Fixture

from seasonarr.sync import run_instance


class Switches(unittest.TestCase):
    def test_protect_even_when_another_tag_allows_removal(self):
        seasons = {**SEASONS, "spring": replace(SEASONS["spring"], delete=False)}
        for tv in (True, False):
            api = Fixture(tv)
            api.parent["tags"] = [4, 5]
            self.assertTrue(run_instance(api, seasons, lambda: SPRING.replace(month=7), False))
            self.assertFalse(api.parent["monitored"])
            self.assertTrue(api.target["hasFile"])

    def test_search_must_be_permitted_by_an_active_tag(self):
        seasons = {**SEASONS, "christmas": replace(SEASONS["christmas"], search=False)}
        for tv in (True, False):
            api = Fixture(tv)
            api.missing()
            api.parent.update(tags=[4, 5], monitored=False)
            self.assertTrue(run_instance(api, seasons, lambda: WINTER, False))
            self.assertTrue(api.parent["monitored"])
            self.assertEqual(len(api.writes), 1)
            self.assertTrue(run_instance(api, seasons, lambda: SPRING, False))
            self.assertEqual(api.writes[-1][1], "command")
