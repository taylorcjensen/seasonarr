import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_lifecycle import Fixture

from seasonarr.cli import guarded
from seasonarr.config import ConfigError, load
from seasonarr.delivery import DeliveryError
from seasonarr.notify import notify
from seasonarr.report import InstanceResult, SyncReport


class Notifications(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "seasonarr.yml"
        self.base = (
            "radarr:\n  test: {base_url: 'http://lab', api_key: private-value}\n"
            "seasons:\n  christmas: {start: '01-01', end: '12-31'}\nnotifications:\n"
        )
        self.path.write_text(self.base + "  webhook: {url: !secret hook}\n")
        (self.root / "secrets.yml").write_text("hook: https://example.invalid/private\n")
        self.deliver = self.enterContext(patch("seasonarr.notify.deliver"))

    def test_live_only_and_only_on_change(self):
        api = Fixture()
        with patch("seasonarr.sync.Arr", return_value=api):
            self.assertTrue(guarded(self.root))
            api.missing()
            self.assertTrue(guarded(self.root, preview=True))
            self.deliver.assert_not_called()
            self.assertTrue(guarded(self.root))
        self.deliver.assert_called_once()
        kind, settings, summary, message = self.deliver.call_args.args
        self.assertEqual(kind, "webhook")
        self.assertEqual(settings["url"], "https://example.invalid/private")
        self.assertNotIn("private", str(summary) + message)
        self.assertNotIn(api.parent["title"], str(summary) + message)
        self.assertEqual(summary["instances"][0]["actions"], {"search": 1})

    def test_error_even_without_actions_and_delivery_failure(self):
        with patch("seasonarr.sync.Arr", side_effect=OSError("private")):
            self.assertFalse(guarded(self.root))
        self.assertFalse(self.deliver.call_args.args[2]["ok"])
        self.assertNotIn("private", self.deliver.call_args.args[3])
        self.deliver.side_effect = DeliveryError("HTTP 401")
        instance = InstanceResult("radarr", "lab")
        instance.record("delete", size_bytes=4096)
        report = SyncReport(False, instances=[instance])
        notify(load(self.root).notifications, report)
        self.assertFalse(report.ok)
        self.assertIn("HTTP 401", report.errors[0])
        self.assertEqual(self.deliver.call_args.args[2]["instances"][0]["removal_bytes"], 4096)

    def test_all_destinations_and_partial_delivery(self):
        self.path.write_text(self.path.read_text() + (
            "  notifiarr: {api_key: secret-key, channel: '12345'}\n"
            "  discord: {url: https://example.invalid/discord}\n"
            "  ntfy: {url: https://example.invalid/topic, token: token}\n"
            "  apprise: {url: 'json://example.invalid/'}\n"
        ))
        config = load(self.root)
        self.assertNotIn("secret-key", repr(config))
        report = SyncReport(False, errors=["sync aborted"])
        self.deliver.side_effect = [DeliveryError("HTTP 400"), None, None, None, None]
        notify(config.notifications, report)
        self.assertEqual([c.args[0] for c in self.deliver.call_args_list],
                         ["webhook", "notifiarr", "discord", "ntfy", "apprise"])
        self.assertEqual(len(report.errors), 2)
        self.path.write_text(self.path.read_text().replace("12345", "invalid"))
        with self.assertRaises(ConfigError):
            load(self.root)

    def test_invalid_destinations(self):
        for value in ["other: {}", "webhook: {}", "webhook: {url: file:///private}",
                      "webhook: {url: !secret wrong}", "webhook: {url: 'https://a:b@host'}"]:
            self.path.write_text(self.base + "  " + value + "\n")
            with self.assertRaises(ConfigError):
                load(self.root)
