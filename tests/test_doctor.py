import os
import unittest
from unittest.mock import Mock, patch

from seasonarr.api import ApiError, Arr
from seasonarr.config import Config, ConfigError, Instance, Window
from seasonarr.doctor import doctor, format_doctor


class DoctorTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, TZ="UTC", CRON_SCHEDULE="0 3 * * *"))
        self.instances = (
            Instance("radarr", "movies", "https://private.invalid", "secret-key"),
            Instance("sonarr", "tv", "https://other.invalid", "secret-key"),
        )
        self.config = Config(self.instances, {"winter": Window("12-01", "01-31")})
        self.responses = {
            service: {
                "system/status": {"appName": service.title()},
                "tag": [{"label": "Winter", "id": 1}],
                "config/mediamanagement": {"recycleBin": "/private", "recycleBinCleanupDays": 7},
            }
            for service in ("radarr", "sonarr")
        }
        self.tv = self.responses["sonarr"]["config/mediamanagement"]
        self.tv["autoUnmonitorPreviouslyDownloadedEpisodes"] = False
        self.calls = []

        def request(api, method, path):
            self.assertEqual(method, "GET")
            self.calls.append((api.instance.service, path))
            response = self.responses[api.instance.service][path]
            if isinstance(response, Exception):
                raise response
            return response

        self.enterContext(patch.object(Arr, "request", request))

    def run_doctor(self, ok):
        result = doctor(self.config)
        self.assertIs(result["ok"], ok, result)
        output = format_doctor(result)
        for value in (repr(result), output):
            self.assertNotIn("private", value)
            self.assertNotIn("secret-key", value)
        return output

    def test_healthy_read_only(self):
        output = self.run_doctor(True)
        self.assertNotIn("WARNING", output)
        self.assertIn("Next scheduled sync", output)
        self.assertIn("UTC", output)
        self.assertIn("cleanup after 7 days", output)
        self.assertIn("Automatic unmonitoring off", output)
        self.assertCountEqual(
            self.calls, [(s, p) for s in self.responses for p in self.responses[s]]
        )

    def test_advisories_do_not_fail(self):
        self.responses["radarr"]["tag"] = []
        self.responses["radarr"]["config/mediamanagement"]["recycleBin"] = None
        self.tv.update(autoUnmonitorPreviouslyDownloadedEpisodes=True, recycleBinCleanupDays=0)
        output = self.run_doctor(True)
        self.assertIn("WARNING radarr.movies.tags: Missing configured tags: winter", output)
        self.assertIn("may be permanent", output)
        self.assertIn("automatic cleanup disabled", output)
        self.assertIn("won't request unmonitored episodes", output)

    def test_unknown_settings_not_reported_as_safe(self):
        self.responses["radarr"]["config/mediamanagement"] = ApiError("private: HTTP 403")
        self.tv.clear()
        output = self.run_doctor(True)
        self.assertIn("WARNING radarr.movies.mediamanagement", output)
        self.assertIn("WARNING sonarr.tv.recycleBin", output)
        self.assertIn("WARNING sonarr.tv.autoUnmonitorPreviouslyDownloadedEpisodes", output)

    def test_errors_are_actionable_and_isolated(self):
        for response, hint in (
            (ApiError("GET system/status: HTTP 401"), "api_key"),
            (ApiError("private secret-key"), "DNS"),
            ({"appName": "Sonarr"}, "Expected radarr"),
            ({"appName": []}, "Expected radarr"),
        ):
            with self.subTest(hint=hint):
                self.calls.clear()
                self.responses["radarr"]["system/status"] = response
                output = self.run_doctor(False)
                self.assertIn(hint, output)
                self.assertNotIn(("radarr", "tag"), self.calls)
                self.assertIn("OK sonarr.tv.tags", output)

    def test_invalid_tags_fail_but_settings_still_checked(self):
        self.responses["radarr"]["tag"] = [{"label": "private"}]
        output = self.run_doctor(False)
        self.assertIn("ERROR radarr.movies.tags", output)
        self.assertIn("OK radarr.movies.recycleBin", output)

    def test_invalid_environment(self):
        os.environ.update(TZ="private/invalid", CRON_SCHEDULE="0 0 31 2 *")
        output = self.run_doctor(False)
        self.assertIn("ERROR TZ", output)
        self.assertIn("ERROR CRON_SCHEDULE", output)
        self.assertIn("OK sonarr.tv", output)
        os.environ["CRON_SCHEDULE"] = "* * * * * *"
        self.assertIn("ERROR CRON_SCHEDULE", self.run_doctor(False))

    def test_invalid_season(self):
        self.config.seasons["winter"] = Mock()
        self.config.seasons["winter"].includes.side_effect = ConfigError("private")
        output = self.run_doctor(False)
        self.assertIn("ERROR seasons.winter", output)
        self.assertIn("OK radarr.movies", output)
