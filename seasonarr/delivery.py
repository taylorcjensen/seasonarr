"""Notification transports. Never include destinations or payloads in errors."""

import json
from contextlib import closing
from http.client import HTTPConnection, HTTPSConnection
from urllib.parse import urlsplit


class DeliveryError(Exception):
    """A notification failure safe to report in logs."""


def post(url: str, data: dict | str, headers: dict[str, str] | None = None) -> None:
    """POST JSON or UTF-8 text once; no redirects, retries, or response body processing."""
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
    if kind == "webhook":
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
    else:
        raise DeliveryError("unsupported notification transport")
