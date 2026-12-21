import unittest
from unittest.mock import Mock, patch

from seasonarr.delivery import DeliveryError, deliver

from seasonarr.notifiarr import send_notifiarr


class Notifiarr(unittest.TestCase):
    settings = {"api_key": "fake-key", "channel": "735481457153277994"}

    @patch("seasonarr.delivery.HTTPSConnection")
    def test_receipt(self, client):
        response = client.return_value.getresponse.return_value.__enter__.return_value
        response.status = 200
        response.read.return_value = b'{"result": "success"}'
        deliver("notifiarr", self.settings, {}, "test")
        response.read.return_value = b'{"result": "error"}'
        with self.assertRaises(DeliveryError):
            deliver("notifiarr", self.settings, {}, "test")

    def test_passthrough(self):
        post = Mock(return_value={"result": "success"})
        send_notifiarr(self.settings, "Added\nThe Snowman ☃", post)
        post.assert_called_once_with(
            "https://notifiarr.com/api/v1/notification/passthrough/fake-key",
            {
                "notification": {"name": "Seasonarr", "update": False},
                "discord": {
                    "text": {"title": "Seasonarr", "description": "Added\nThe Snowman ☃"},
                    "ids": {"channel": 735481457153277994},
                },
            },
        )

    def test_description_limit(self):
        post = Mock(return_value=None)
        send_notifiarr(self.settings, "x" * 5000, post)
        self.assertEqual(post.call_args.args[1]["discord"]["text"]["description"], "x" * 4096)

    def test_bad_settings_do_not_post(self):
        post = Mock()
        for channel in ("", "0", "-1", "１２", "#movies", str(2**64)):
            with self.subTest(channel=channel), self.assertRaises(ValueError):
                send_notifiarr(dict(self.settings, channel=channel), "test", post)
        for key in ("", "../fake-key", "fake-key?query"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                send_notifiarr(dict(self.settings, api_key=key), "test", post)
        post.assert_not_called()

    def test_failures_hide_secrets(self):
        for post in (
            Mock(side_effect=OSError("URL containing fake-key")),
            Mock(return_value={"result": "error", "reason": "invalid fake-key"}),
        ):
            with self.assertRaises(RuntimeError) as caught:
                send_notifiarr(self.settings, "test", post)
            self.assertNotIn("fake-key", str(caught.exception))
            self.assertTrue(caught.exception.__suppress_context__ or not caught.exception.__context__)
