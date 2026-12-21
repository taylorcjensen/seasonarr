"""Notification transports. Never include destinations or payloads in errors."""

import json
import subprocess
import sys
from contextlib import closing
from http.client import HTTPConnection, HTTPSConnection
from urllib.parse import urlsplit


class DeliveryError(Exception):
    """A notification failure safe to report in logs."""


def post(url: str, data: dict | str, headers: dict[str, str] | None = None, *, receipt=False):
    """POST once; no redirects or retries. Read a bounded receipt only if requested."""
    try:
        target = urlsplit(url)
        if not target.hostname or target.username is not None:
            raise ValueError
        connection = {"http": HTTPConnection, "https": HTTPSConnection}[target.scheme]
        path = target.path or "/"
        if target.query:
            path += "?" + target.query
        if isinstance(data, str):
            body = data.encode()
            content_type = "text/plain; charset=utf-8"
        else:
            body = json.dumps(data, allow_nan=False).encode()
            content_type = "application/json"
        with closing(connection(target.hostname, target.port, timeout=10)) as client:
            client.request(
                "POST",
                path,
                body,
                {"Content-Type": content_type, **(headers or {})},
            )
            with client.getresponse() as response:
                status = response.status
                if type(status) is int and 200 <= status < 300:
                    if receipt:
                        body = json.loads(response.read(65536))
                        if not isinstance(body, dict):
                            raise DeliveryError("invalid receipt")
                        return body
                    return
                if type(status) is int and 300 <= status < 600:
                    raise DeliveryError(f"HTTP {status}")
    except DeliveryError:
        raise
    except Exception:
        # URL parsing, serialization and malformed replies can all expose secrets.
        pass
    raise DeliveryError("notification request failed")


def deliver(kind: str, settings: dict[str, str], summary: dict, message: str) -> None:
    if kind == "notifiarr":
        from functools import partial

        from .notifiarr import send_notifiarr

        try:
            send_notifiarr(settings, message, partial(post, receipt=True))
        except (RuntimeError, ValueError) as exc:
            raise DeliveryError(str(exc)) from None
    elif kind == "webhook":
        post(settings["url"], summary)
    elif kind == "discord":
        # Bound Discord content even for non-BMP characters; never split a surrogate pair.
        encoded = message.encode("utf-16-le", errors="replace")
        if len(encoded) > 4000:
            message = encoded[:3998].decode("utf-16-le", errors="ignore") + "…"
        post(settings["url"], {"content": message, "allowed_mentions": {"parse": []}})
    elif kind == "ntfy":
        token = settings.get("token")
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        post(settings["url"], message, headers)
    elif kind == "apprise":
        # Keep plugin logs, warnings and credentials out of Seasonarr's process,
        # environment and command line. Bound even a non-cooperative plugin.
        try:
            result = subprocess.run(
                [sys.executable, "-I", __file__],
                input=json.dumps([settings["url"], message]).encode(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env={"HOME": "/nonexistent", "NETRC": "/dev/null"},
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError):
            pass
        else:
            if result.returncode == 0:
                return
        raise DeliveryError("Apprise delivery failed")
    else:
        raise DeliveryError("unsupported notification transport")


def _apprise(url: str, message: str) -> bool:
    from apprise import Apprise, AppriseAsset

    # Instantiate exactly one service URL, not a CLI configuration or plugin directory.
    asset = AppriseAsset(
        secure_logging=True, allow_templates=False, result_log_disk_size=0, plugin_paths=[]
    )
    service = Apprise.instantiate(url, asset=asset)
    if service is None:
        return False
    sender = Apprise(asset=asset)
    return bool(sender.add(service) and sender.notify(body=message))


if __name__ == "__main__":
    sys.exit(0 if _apprise(*json.load(sys.stdin.buffer)) else 1)
