"""Synchronize only explicitly tagged library entries."""

import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from .api import ApiError, Arr, positive
from .config import KEEP
from .evidence import approved, confirmed_grab, eligible_episode, proof
from .state import digest, scope

log = logging.getLogger("seasonarr")


def labels(item, tags, seasons):
    if not isinstance(item.get("tags"), list) or any(
        not positive(key) or key not in tags for key in item["tags"]
    ):
        return set()
    assigned = {tags[key] for key in item["tags"]}
    if KEEP in assigned:
        return set()
    return assigned.intersection(seasons)


def identity(item, tv):
    external = item["tvdbId" if tv else "tmdbId"]
    if not positive(external) or not item["path"] or not item["added"]:
        raise ApiError("missing library identity")
    return digest(item["id"], external, item["path"], item["added"])


def file_id(target, tv):
    key = target["episodeFileId" if tv else "movieFileId"]
    if (not positive(key) and not (type(key) is int and key == 0)) or target["hasFile"] is not bool(
        key
    ):
        raise ApiError("inconsistent file metadata; refresh the entry")
    return key


class Entry:
    def __init__(self, api, ledger, seasons, item, matched, now, clock):
        self.api = api
        self.ledger = ledger
        self.source = scope(api.instance)
        self.seasons = seasons
        self.key = item["id"]
        self.identity = identity(item, api.tv)
        self.matched = matched
        self.now = now
        self.clock = clock
        self.active = any(seasons[label].includes(now.date()) for label in matched)
        self.prefix = f"{api.instance.name}: {item['title']!r} ({api.kind} {self.key})"
        self.preview = ledger.preview

    def report(self, message, episode=0):
        suffix = f" episode {episode}" if episode else ""
        log.info("%s%s%s: %s", "[preview] " if self.preview else "", self.prefix, suffix, message)

    def fresh(self, expected=None):
        current = self.api.one(self.api.kind, self.key)
        if (
            identity(current, self.api.tv) != self.identity
            or labels(current, self.api.tags(), self.seasons) != self.matched
            or type(current["monitored"]) is not bool
            or (expected is not None and current["monitored"] is not expected)
            or self.clock().date() != self.now.date()
        ):
            raise ApiError("entry, tags, monitoring or day changed during sync; skipping")
        return current

    def run(self, receipts):
        current = self.fresh()
        if current["monitored"] != self.active:
            self.report("monitor" if self.active else "unmonitor")
            if not self.preview:
                self.api.monitor(self.key, self.active)
                current = self.fresh(self.active)

        if self.api.tv:
            episodes = self.api.related("episode", self.key)
            targets = {x["id"]: x for x in episodes}
            if len(targets) != len(episodes) or any(
                not positive(x["id"]) or x["seriesId"] != self.key for x in episodes
            ):
                raise ApiError("inconsistent episode list")
        else:
            targets = {0: current}

        for episode, receipt in receipts.items():
            if (
                episode not in targets
                or receipt.identity != self.identity
                or not self.matched.intersection(receipt.tags)
            ):
                self.forget(episode)
                continue
            key = file_id(targets[episode], self.api.tv)
            if key:
                self.reconcile(episode, key, receipt)
            elif receipt.file or self.now - datetime.fromisoformat(receipt.created) > timedelta(
                days=7
            ):
                # Do not claim a later download after a file disappears or a grab goes stale.
                self.forget(episode)
            else:
                self.report("waiting for import", episode)

        if not self.active:
            return
        if not self.api.tv and current.get("isAvailable") is not True:
            return
        for episode, target in targets.items():
            if episode in receipts or file_id(target, self.api.tv):
                continue
            if episode and not eligible_episode(target, self.now):
                continue
            self.acquire(episode, target)

    def forget(self, episode):
        self.ledger.forget(self.source, self.key, episode)
        self.report("release ownership; keep any files", episode)

    def reconcile(self, episode, key, receipt):
        file = self.api.one(self.api.file_kind, key)
        stamp = proof(receipt, self.api.history(self.key), self.key, episode, file)
        if not stamp:
            self.forget(episode)
            return
        if receipt.file is None:
            self.report(f"verified import of file {key}", episode)
            receipt = replace(receipt, file=stamp)
            self.ledger.put(self.source, self.key, episode, receipt)
        if self.active:
            return
        if self.api.queued(self.key, episode):
            self.report("keep: download in progress", episode)
            return
        # Re-read evidence, including live authorization, immediately before DELETE.
        history = self.api.history(self.key)
        file = self.api.one(self.api.file_kind, key)
        if episode:
            related = self.api.related("episode", self.key)
            owners = [e for e in related if file_id(e, True) == key]
            if len(owners) != 1 or owners[0]["id"] != episode or owners[0]["seriesId"] != self.key:
                self.report("keep: shared or remapped episode file", episode)
                self.forget(episode)
                return
        current = self.fresh(None if self.preview else False)
        if (
            not episode
            and file_id(current, False) != key
            or proof(receipt, history, self.key, episode, file) != stamp
        ):
            self.forget(episode)
            return
        self.report(f"delete file {key} {file['path']!r}", episode)
        if not self.preview:
            self.api.delete_file(key)
            self.ledger.forget(self.source, self.key, episode)

    def acquire(self, episode, target):
        if self.api.queued(self.key, episode):
            self.report("already queued", episode)
            return
        self.report("search for missing file", episode)
        if self.preview:
            return
        releases = self.api.releases(self.key, episode)
        release = next(
            (r for r in releases if approved(r, self.key, target if episode else None)), None
        )
        if not release:
            self.report("no eligible release", episode)
            return
        history = self.api.history(self.key)
        if self.api.queued(self.key, episode):
            return
        current = self.fresh(True)
        if episode:
            latest = self.api.one("episode", episode)
            if (
                latest["seriesId"] != self.key
                or not eligible_episode(latest, self.now)
                or not approved(release, self.key, latest)
                or file_id(latest, True)
            ):
                return
        elif file_id(current, False) or current.get("isAvailable") is not True:
            return
        self.api.grab(release)
        receipt = confirmed_grab(
            history,
            self.api.history(self.key),
            self.key,
            episode,
            self.identity,
            self.matched,
            release,
            self.now,
        )
        if receipt:
            self.ledger.put(self.source, self.key, episode, receipt)
            self.report("grab confirmed; waiting for import", episode)
        else:
            self.report("grab not attributable; will not delete", episode)


def run_instance(api, ledger, seasons, clock):
    source = scope(api.instance)
    receipts = ledger.receipts(source)
    tags = api.tags()
    library = api.library()
    keys = {item["id"] for item in library}
    if len(keys) != len(library) or not all(map(positive, keys)):
        raise ApiError("invalid library")
    managed = {item["id"]: labels(item, tags, seasons) for item in library}
    by_parent = {}
    for (key, episode), receipt in receipts.items():
        if managed.get(key):
            by_parent.setdefault(key, {})[episode] = receipt
        else:
            ledger.forget(source, key, episode)
            log.info(
                "%s%s: release ownership of %s %s; no media changes",
                "[preview] " if ledger.preview else "",
                api.instance.name,
                api.kind,
                key,
            )
    success = True
    count = 0
    for item in library:
        key = item["id"]
        if not managed[key]:
            continue
        count += 1
        try:
            entry = Entry(api, ledger, seasons, item, managed[key], clock(), clock)
            entry.run(by_parent.get(key, {}))
        except ApiError as e:
            log.error("%s %s: %s", api.kind, key, e)
            success = False
    log.info("%s.%s: %d matching entries", api.instance.service, api.instance.name, count)
    return success


def sync(
    config, ledger, service=None, clock=lambda: datetime.now(UTC).astimezone(), before_write=None
):
    instances = [
        Arr(i, before_write) for i in config.instances if not service or service == i.service
    ]
    if not instances:
        raise ApiError("no configured instances for selected service")
    for api in instances:
        api.check()
    ledger.retire_instances({scope(i) for i in config.instances})
    success = True
    for api in instances:
        if not run_instance(api, ledger, config.seasons, clock):
            success = False
    return success
