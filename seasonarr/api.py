"""Small, v3-only client. Never forward an API key through a redirect."""

import json
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .config import Instance


class ApiError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def rows(data):
    if not isinstance(data, list) or not all(isinstance(x, dict) for x in data):
        raise ApiError("expected an array of resources")
    return data


def positive(value):
    return type(value) is int and value > 0


class Arr:
    def __init__(self, instance: Instance, before_write=None):
        self.instance = instance
        self.before_write = before_write
        self.tv = instance.service == "sonarr"
        self.kind = "series" if self.tv else "movie"
        self.file_kind = "episodefile" if self.tv else "moviefile"
        self.parent_key = self.kind + "Id"
        self.opener = build_opener(NoRedirect())

    def request(self, method, path, body=None, **query):
        if method != "GET" and self.before_write is not None:
            self.before_write()
        url = self.instance.base_url + "/api/v3/" + path
        if query:
            url += "?" + urlencode(query)
        headers = {"X-Api-Key": self.instance.api_key, "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        try:
            with self.opener.open(
                Request(
                    url,
                    json.dumps(body).encode() if body is not None else None,
                    headers,
                    method=method,
                ),
                timeout=30,
            ) as response:
                payload = response.read()
                if not payload and method in ("PUT", "DELETE"):
                    return None
                return json.loads(payload)
        except HTTPError as e:
            raise ApiError(f"{method} {path}: HTTP {e.code}") from None
        except (OSError, ValueError, HTTPException) as e:
            # Response bodies, redirects and URLs may contain secrets.
            raise ApiError(f"{method} {path}: {type(e).__name__}") from None

    def check(self):
        status = self.request("GET", "system/status")
        if (
            not isinstance(status, dict)
            or status.get("appName", "").lower() != self.instance.service
        ):
            raise ApiError("unexpected application at base_url")

    def tags(self):
        tags = {}
        for tag in rows(self.request("GET", "tag")):
            label = tag.get("label")
            key = tag.get("id")
            if not positive(key) or key in tags or not isinstance(label, str) or not label:
                raise ApiError("invalid tag list")
            tags[key] = label.lower()
        if len(set(tags.values())) != len(tags):
            raise ApiError("ambiguous tag labels")
        return tags

    def create_tag(self, label):
        tag = self.request("POST", "tag", {"label": label})
        if (
            not isinstance(tag, dict)
            or not positive(tag.get("id"))
            or not isinstance(tag.get("label"), str)
            or tag["label"].lower() != label
        ):
            raise ApiError("invalid tag creation response")
        return tag["id"]

    def library(self):
        return rows(self.request("GET", self.kind))

    def one(self, kind, key):
        if not positive(key):
            raise ApiError("invalid resource id")
        data = self.request("GET", f"{kind}/{key}")
        if not isinstance(data, dict) or data.get("id") != key:
            raise ApiError(f"invalid {kind} response")
        return data

    def monitor(self, key, enabled):
        self.request(
            "PUT", self.kind + "/editor", {self.parent_key + "s": [key], "monitored": enabled}
        )

    def related(self, path, key):
        return rows(self.request("GET", path, **{self.parent_key: key}))

    def search(self, ids):
        if not ids or not all(map(positive, ids)):
            raise ApiError("invalid search target")
        command = (
            {"name": "EpisodeSearch", "episodeIds": ids}
            if self.tv
            else {"name": "MoviesSearch", "movieIds": ids}
        )
        self.request("POST", "command", command)

    def delete_file(self, key):
        if not positive(key):
            raise ApiError("invalid file id")
        self.request("DELETE", f"{self.file_kind}/{key}")
