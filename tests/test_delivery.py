import json
import unittest
from http.client import BadStatusLine
from unittest.mock import patch

from seasonarr.delivery import DeliveryError, deliver, post

URL = "https://example.invalid:8443/hook/secret?key=private"
SUMMARY = {"count": 1, "changes": ["private"]}
MESSAGE = "Private summary\n@everyone café"


class Webhook(unittest.TestCase):
    def setUp(self):
        self.connection = self.enterContext(patch("seasonarr.delivery.HTTPSConnection"))
        self.client = self.connection.return_value
        self.response = self.client.getresponse.return_value.__enter__.return_value
        self.response.status = 204

    def test_summary_json(self):
        deliver("webhook", {"url": URL}, SUMMARY, MESSAGE)
        self.connection.assert_called_once_with("example.invalid", 8443, timeout=10)
        self.client.request.assert_called_once_with(
            "POST", "/hook/secret?key=private", json.dumps(SUMMARY).encode(),
            {"Content-Type": "application/json"},
        )
        self.response.read.assert_not_called()
        self.client.close.assert_called_once()

    def test_redirect_and_errors(self):
        for status in (302, 307, 401, 500, "secret"):
            with self.subTest(status=status):
                self.response.status = status
                self.client.request.reset_mock()
                with self.assertRaises(DeliveryError) as caught:
                    post(URL, SUMMARY, {"X-Api-Key": "private"})
                self.client.request.assert_called_once()
                self.assertEqual(self.client.request.call_args.args[-1]["X-Api-Key"], "private")
                self.assertNotIn("secret", str(caught.exception))
                self.response.read.assert_not_called()

    def test_safe_failures(self):
        for failure in (TimeoutError(URL), BadStatusLine(MESSAGE)):
            self.client.getresponse.side_effect = failure
            with self.assertRaisesRegex(DeliveryError, "^notification request failed$") as caught:
                post(URL, SUMMARY)
            self.assertIsNone(caught.exception.__context__)
        with self.assertRaises(DeliveryError):
            post("file:///secret", SUMMARY)


class Discord(unittest.TestCase):
    @patch("seasonarr.delivery.post")
    def test_no_mentions(self, send):
        deliver("discord", {"url": URL}, SUMMARY, MESSAGE)
        send.assert_called_once_with(URL, {"content": MESSAGE, "allowed_mentions": {"parse": []}})

    @patch("seasonarr.delivery.post")
    def test_long_message(self, send):
        deliver("discord", {"url": URL}, SUMMARY, "🎥" * 2001)
        content = send.call_args.args[1]["content"]
        self.assertLessEqual(len(content.encode("utf-16-le")), 4000)
        self.assertTrue(content.endswith("🎥…"))


class Ntfy(unittest.TestCase):
    @patch("seasonarr.delivery.HTTPConnection")
    def test_topic_with_optional_token(self, connection):
        client = connection.return_value
        client.getresponse.return_value.__enter__.return_value.status = 200
        settings = {"url": "http://example.invalid/base/my-topic"}
        headers = {"Content-Type": "text/plain; charset=utf-8"}
        for token in (None, "private"):
            if token:
                settings["token"] = token
                headers["Authorization"] = "Bearer private"
            deliver("ntfy", settings, SUMMARY, MESSAGE)
            client.request.assert_called_with("POST", "/base/my-topic", MESSAGE.encode(), headers)
