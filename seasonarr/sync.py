"""Evaluate the calendar against the current library. No previous run is required."""

import logging
import time
from copy import copy
from datetime import UTC, datetime

from .api import ApiError, Arr, positive, rows
from .config import KEEP, ConfigError
from .report import InstanceResult, SyncReport
from .sizes import format_bytes

log = logging.getLogger("seasonarr")


def known_tags(item, tags):
    return isinstance(item.get("tags"), list) and all(
        positive(key) and key in tags for key in item["tags"]
    )


def labels(item, tags, seasons):
    if not known_tags(item, tags):
        return set()
    assigned = {tags[key] for key in item["tags"]}
    if KEEP in assigned:
        return set()
    return assigned.intersection(seasons)


def file_id(target, tv):
    key = target["episodeFileId" if tv else "movieFileId"]
    if type(key) is not int or key < 0 or target["hasFile"] is not bool(key):
        raise ApiError("inconsistent file metadata; refresh the entry")
    return key


def eligible_episode(episode, now):
    return (
        episode.get("monitored") is True
        and episode.get("airDateUtc")
        and datetime.fromisoformat(episode["airDateUtc"]) <= now
        and not file_id(episode, True)
    )


def episode_name(episode):
    season, number = episode.get("seasonNumber"), episode.get("episodeNumber")
    title = episode.get("title")
    if all(type(n) is int and n >= 0 for n in (season, number)):
        name = f"S{season:02d}E{number:02d}"
    else:
        name = f"episode ID {episode['id']}"
    return f"{name} {title!r}" if isinstance(title, str) and title.strip() else name


class SearchPacer:
    def __init__(self, delay):
        self.delay = delay
        self.pending = False

    def wait(self):
        if not self.pending or not self.delay:
            return False
        time.sleep(self.delay)
        self.pending = False
        return True


class Entry:
    def __init__(self, api, seasons, item, matched, clock, preview, pacer, result):
        self.result = result
        self.planning = False
        self.allowed_files = None
        self.api = api
        self.seasons = seasons
        self.key = item["id"]
        self.original = item
        self.matched = matched
        self.clock = clock
        self.now = clock()
        active = [seasons[t] for t in matched if seasons[t].includes(self.now.date())]
        self.active = bool(active)
        self.allow_search = any(window.search for window in active)
        self.allow_delete = all(seasons[t].delete for t in matched)
        self.preview = preview
        self.pacer = pacer
        self.prefix = f"{api.instance.name}: {item['title']!r}"
        if not api.tv:
            self.prefix += f" ({api.kind} {self.key})"

    def report(self, message, episodes=None):
        if self.planning:
            return
        prefix = ("[preview] " if self.preview else "") + self.prefix
        if episodes:
            message += ": " + ", ".join(map(episode_name, episodes))
            ids = [e["id"] for e in episodes]
            log.debug("%s: series ID %s, episode IDs %s", prefix, self.key, ids)
        log.info("%s: %s", prefix, message)

    def fresh(self, expected=None):
        current = self.api.one(self.api.kind, self.key)
        fields = ("tvdbId" if self.api.tv else "tmdbId", "path", "added")
        if (
            any(not current.get(k) or current[k] != self.original.get(k) for k in fields)
            or labels(current, self.api.tags(), self.seasons) != self.matched
            or type(current["monitored"]) is not bool
            or (expected is not None and current["monitored"] is not expected)
            or self.clock().date() != self.now.date()
        ):
            raise ApiError("entry, tags, monitoring or day changed during sync; skipping")
        return current

    def run(self):
        current = self.fresh()
        if current["monitored"] != self.active:
            action = "monitor" if self.active else "unmonitor"
            if not self.preview:
                self.api.monitor(self.key, self.active)
            self.result.record(action, id=self.key, title=self.original["title"])
            self.report(action)
            if not self.preview:
                current = self.fresh(self.active)

        if not (self.allow_search if self.active else self.allow_delete):
            return

        if not self.api.tv:
            key = file_id(current, False)
            if not self.active and key:
                self.remove(key, None)
            elif self.active and not key and current.get("isAvailable") is True:
                self.search()
            return

        if self.active:
            self.search()
            return

        # Two episodes can refer to the same file. Delete that file only once.
        files = {}
        for episode in self.episodes():
            if key := file_id(episode, True):
                files.setdefault(key, set()).add(episode["id"])
        for key, owners in files.items():
            self.remove(key, owners)

    def episodes(self):
        episodes = self.api.related("episode", self.key)
        if len({e["id"] for e in episodes}) != len(episodes) or any(
            not positive(e["id"]) or e["seriesId"] != self.key for e in episodes
        ):
            raise ApiError("inconsistent episode list")
        return episodes

    def search_targets(self):
        queue = self.api.related("queue/details", self.key)
        # An unknown episode mapping can be a season pack.
        queued = {q.get("episodeId") for q in queue}
        if queued and (not self.api.tv or not all(map(positive, queued))):
            self.report("already queued")
            return
        if self.api.tv:
            now = self.clock()
            missing = [
                e
                for e in self.episodes()
                if e["id"] not in queued and eligible_episode(e, now)
            ]
            if not missing:
                return
            self.fresh(None if self.preview else True)
            return missing
        current = self.fresh(None if self.preview else True)
        if not file_id(current, False) and current.get("isAvailable") is True:
            return [current]

    def search(self):
        targets = self.search_targets()
        # Only wait for a real candidate, then discard all pre-wait checks.
        if targets and not self.preview and self.pacer.wait():
            targets = self.search_targets()
        if not targets:
            return
        ids = [target["id"] for target in targets]
        if not self.preview:
            self.pacer.pending = True
            self.api.search(ids)
        episodes = [episode_name(e) for e in targets] if self.api.tv else []
        self.result.record("search", id=self.key, title=self.original["title"], episodes=episodes)
        if self.api.tv:
            self.report("search for missing episodes", targets)
        else:
            self.report("search for missing file")

    def remove(self, key, owners):
        # File IDs come from the current movie or episode list, never from history.
        file = self.api.one(self.api.file_kind, key)
        if file.get(self.api.parent_key) != self.key or not file.get("path"):
            raise ApiError("file does not match this entry; skipping")
        linked = None
        if self.api.tv:
            linked = rows(self.api.request("GET", "episode", episodeFileId=key))
            if {e["id"] for e in linked} != owners or any(
                e.get("seriesId") != self.key or file_id(e, True) != key for e in linked
            ):
                raise ApiError("episode mapping changed; skipping")
        queue = self.api.related("queue/details", self.key)
        if any(
            not owners or not positive(q.get("episodeId")) or q["episodeId"] in owners
            for q in queue
        ):
            self.report(f"keep file {key}: download in progress")
            return
        current = self.fresh(None if self.preview else False)
        if not self.api.tv and file_id(current, False) != key:
            raise ApiError("movie file changed; skipping")
        if self.allowed_files is not None and (self.key, key) not in self.allowed_files:
            raise ApiError("new removal outside the deletion plan; skipping")
        size = file.get("size")
        if type(size) is not int or size < 0:
            size = None
        if not self.preview:
            self.api.delete_file(key)
        self.result.record(
            "delete", id=self.key, title=self.original["title"], file_id=key, size_bytes=size,
            episodes=[episode_name(e) for e in linked or []],
        )
        amount = "size unknown" if size is None else format_bytes(size)
        self.report(f"delete file {key} ({amount}) {file['path']!r}", linked)


def ensure_tags(api, seasons, tags, preview, result):
    missing = sorted(seasons.keys() - tags.values())
    if not missing:
        return
    instance = f"{api.instance.service}.{api.instance.name}"
    if preview:
        for label in missing:
            result.record("create_tag", tag=label)
            log.info("[preview] %s: create tag %r", instance, label)
        return

    # Another client may have created a tag while we were reading the library.
    current = api.tags()
    if not tags.items() <= current.items():
        raise ApiError("tags changed during sync; skipping")
    for label in missing:
        if label in current.values():
            continue
        key = api.create_tag(label)
        # Both services can return an existing tag on a concurrent create.
        verified = api.tags()
        if verified.get(key) != label or not current.items() <= verified.items():
            raise ApiError("tag creation could not be verified; skipping")
        result.record("create_tag", tag=label)
        log.info("%s: ensured tag %r", instance, label)
        current = verified


def cleanup_plan(entries, result, limit):
    """Use the normal read-only checks. A later change can shrink but never expand the plan."""
    plan = InstanceResult(result.service, result.name)
    for entry in entries:
        if entry.active or not entry.allow_delete:
            continue
        probe = copy(entry)
        probe.preview = probe.planning = True
        probe.result = plan
        probe.run()
    if len(plan.removals) > limit:
        raise ApiError(f"{plan.totals(True)} exceeds max_deletions={limit}")
    return {(row["id"], row["file_id"]) for row in plan.removals}


def run_instance(api, seasons, clock, preview, result=None):
    result = result or InstanceResult(api.instance.service, api.instance.name)
    tags = api.tags()
    library = api.library()
    keys = {item["id"] for item in library}
    if len(keys) != len(library) or not all(map(positive, keys)):
        raise ApiError("invalid library")
    # A new ID could match a stale reference, silently enrolling a title next run.
    if seasons.keys() - tags.values() and not all(known_tags(item, tags) for item in library):
        raise ApiError("unknown library tag references; refresh tags before automatic creation")
    ensure_tags(api, seasons, tags, preview, result)
    pacer = SearchPacer(api.instance.search_delay_seconds)
    entries = [
        Entry(api, seasons, item, matched, clock, preview, pacer, result)
        for item in library
        if (matched := labels(item, tags, seasons))
    ]
    result.matched = len(entries)
    limit = api.instance.max_deletions
    if limit is not None:
        try:
            allowed = cleanup_plan(entries, result, limit)
        except ApiError as exc:
            reason = f"all off-season cleanup skipped: {exc}"
            result.errors.append(reason)
            log.error("%s.%s: %s", result.service, result.name, reason)
            entries = [entry for entry in entries if entry.active]
        else:
            for entry in entries:
                entry.allowed_files = allowed
    for entry in entries:
        try:
            entry.run()
        except ApiError as e:
            reason = f"{api.kind} {entry.key}: {e}"
            result.errors.append(reason)
            log.error("%s.%s: %s", result.service, result.name, reason)
    log.info(
        "%s.%s: %d matching %s; %s",
        result.service, result.name, result.matched,
        "entry" if result.matched == 1 else "entries", result.totals(preview),
    )
    return not result.errors


def sync(
    config,
    service=None,
    *,
    preview=False,
    clock=lambda: datetime.now(UTC).astimezone(),
    before_write=None,
    report=None,
):
    report = report or SyncReport(preview)
    day = clock().date()
    report.date = day.isoformat()
    # Resolve every season for this run before any writes, even for overlapping tags.
    config.validate_date(day)

    def checked_clock():
        now = clock()
        if now.date() != day:
            raise ConfigError("calendar day changed; run sync again")
        return now

    instances = [i for i in config.instances if not service or service == i.service]
    if not instances:
        raise ApiError("no configured instances for selected service")
    for instance in instances:
        result = InstanceResult(instance.service, instance.name)
        report.instances.append(result)
        try:
            api = Arr(instance, before_write)
            api.check()
            run_instance(api, config.seasons, checked_clock, preview, result)
        except (
            ApiError,
            OSError,
            TypeError,
            ValueError,
            KeyError,
            AttributeError,
            OverflowError,
        ) as exc:
            # Never log raw API responses or credentials. Configuration changes
            # still abort the entire run, including all remaining instances.
            reason = str(exc) if isinstance(exc, ApiError) else type(exc).__name__
            log.error("%s.%s: %s; skipping instance", instance.service, instance.name, reason)
            result.errors.append(reason)
    return report.ok
