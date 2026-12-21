import unittest
from unittest.mock import Mock, call

from seasonarr.api import ApiError, Arr
from seasonarr.config import Instance, Window
from seasonarr.sync import run_instance

SEASONS = {label: Window("11-15", "01-05") for label in ("winter", "new-year")}
WINTER = {"id": 1, "label": "Winter"}
NEW_YEAR = {"id": 2, "label": "new-year"}
POST = call("POST", "tag", {"label": "new-year"})


def client(*responses, service="radarr"):
    api = Arr(Instance(service, "example", "http://lab", "fake"))
    api.request = Mock(side_effect=responses)
    return api


class Tags(unittest.TestCase):
    def test_preview_reports_only_missing_tags(self):
        api = client([WINTER], [])
        with self.assertLogs("seasonarr", level="INFO") as logs:
            self.assertTrue(run_instance(api, SEASONS, None, True))
        self.assertIn("[preview] radarr.example: create tag 'new-year'", logs.output[0])
        self.assertNotIn("winter", str(logs.output).lower())
        self.assertEqual(api.request.call_args_list, [call("GET", "tag"), call("GET", "movie")])

    def test_no_automatic_creation_with_dangling_ids(self):
        for service in ("radarr", "sonarr"):
            library = [{"id": 10, "tags": [2]}, {"id": 11, "tags": [1, 2]}]
            api = client([WINTER], library, [WINTER], library, service=service)
            for _ in range(2):
                with self.assertRaisesRegex(ApiError, "unknown library tag"):
                    run_instance(api, SEASONS, None, False)
            self.assertTrue(all(c.args[0] == "GET" for c in api.request.call_args_list))

    def test_create_once_with_untagged_items(self):
        for service in ("radarr", "sonarr"):
            library = [{"id": 10, "tags": []}]
            both = [WINTER, NEW_YEAR]
            api = client([WINTER], library, [WINTER], NEW_YEAR, both, both, library, service=service)
            self.assertTrue(run_instance(api, SEASONS, None, False))
            self.assertTrue(run_instance(api, SEASONS, None, False))
            writes = [c for c in api.request.call_args_list if c.args[0] != "GET"]
            self.assertEqual(writes, [POST])

    def test_create_all_missing_tags_with_empty_library(self):
        api = client([], [], [], NEW_YEAR, [NEW_YEAR], WINTER, [NEW_YEAR, WINTER])
        self.assertTrue(run_instance(api, SEASONS, None, False))
        writes = [c for c in api.request.call_args_list if c.args[0] != "GET"]
        self.assertEqual(writes, [POST, call("POST", "tag", {"label": "winter"})])

    def test_concurrent_creation_before_post_or_during_readback(self):
        both = [WINTER, NEW_YEAR]
        for responses, writes in [
            (([WINTER], [], both), []),
            (([], [], [], NEW_YEAR, both), [POST]),
        ]:
            api = client(*responses)
            self.assertTrue(run_instance(api, SEASONS, None, False))
            self.assertEqual([c for c in api.request.call_args_list if c.args[0] != "GET"], writes)

    def test_bad_post_response_stops_before_library_actions(self):
        for response in (None, [], {"id": True, "label": "new-year"}, WINTER):
            with self.subTest(response=response):
                api = client([WINTER], [{"id": 10, "tags": [1]}], [WINTER], response)
                with self.assertRaisesRegex(ApiError, "invalid tag creation response"):
                    run_instance(api, SEASONS, None, False)
                self.assertEqual(api.request.call_args, POST)

    def test_reject_changed_or_ambiguous_readback(self):
        for tags in (
            [WINTER],
            [NEW_YEAR],
            [WINTER, {"id": 3, "label": "new-year"}],
            [WINTER, NEW_YEAR, {"id": 3, "label": "NEW-YEAR"}],
        ):
            with self.subTest(tags=tags):
                api = client([WINTER], [{"id": 10, "tags": [1]}], [WINTER], NEW_YEAR, tags)
                with self.assertRaises(ApiError):
                    run_instance(api, SEASONS, None, False)
                self.assertEqual(api.request.call_args, call("GET", "tag"))
