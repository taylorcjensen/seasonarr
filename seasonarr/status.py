"""Read-only snapshot of the calendar and tagged libraries."""

from datetime import UTC, datetime, timedelta

from .api import ApiError, Arr, positive
from .config import KEEP, ConfigError
from .sizes import format_bytes
from .sync import eligible_episode, file_id


def calendar(window, today):
    result = {"active": None, "next_change": None, "error": None}
    try:
        result["active"] = window.includes(today)
        # Scan real local dates, including the longest gap between leap days.
        for offset in range(1, 8 * 366 + 1):
            day = today + timedelta(days=offset)
            if window.includes(day) != result["active"]:
                result["next_change"] = day.isoformat()
                break
    except ConfigError:
        result["error"] = "cannot evaluate calendar"
    return result


def details(api, item, matched, excluded, seasons, now):
    key = item["id"]
    if not isinstance(item["title"], str) or type(item["monitored"]) is not bool:
        raise ApiError("invalid library entry")
    if api.tv:
        episodes = api.related("episode", key)
        if any(e["seriesId"] != key for e in episodes):
            raise ApiError("invalid episode list")
        files = len({file_id(e, True) for e in episodes} - {0})
        missing = sum(1 for e in episodes if eligible_episode(e, now))
    else:
        files = int(bool(file_id(item, False)))
        missing = 1 - files
    active = sorted(tag for tag in matched if seasons[tag]["active"])
    if excluded:
        reason = f"excluded by {KEEP}"
    elif any(seasons[tag]["active"] is None for tag in matched):
        reason = "calendar unavailable"
    elif active:
        reason = "in season"
        if not any(seasons[tag]["search"] for tag in active):
            reason += "; searches disabled"
        elif not api.tv and missing and item.get("isAvailable") is False:
            reason += "; not yet available"
    else:
        protected = sorted(tag for tag in matched if not seasons[tag]["delete"])
        reason = "off season"
        if protected:
            reason += "; deletion disabled by " + ", ".join(protected)
    return {
        "id": key,
        "title": item["title"],
        "monitored": item["monitored"],
        "files": files,
        "missing": missing,
        "queued": bool(api.related("queue/details", key)),
        "excluded": excluded,
        "active_seasons": active,
        "reason": reason,
    }


def storage(item, tv):
    # Sonarr sums EpisodeFiles by series (not episode links); Radarr exposes
    # its file total on the movie itself. No per-file requests are needed.
    if not tv and item.get("hasFile") is False:
        return 0
    stats = item.get("statistics") if tv else item
    size = stats.get("sizeOnDisk") if isinstance(stats, dict) else None
    return size if type(size) is int and size >= 0 else None


def add_size(row, size):
    total = row["size_bytes"]
    row["size_bytes"] = None if total is None or size is None else total + size


def snapshot(api, seasons, season, now):
    api.check()
    tags = api.tags()
    counts = {}
    items = []
    seen = set()
    for item in api.library():
        key = item["id"]
        if not positive(key) or key in seen or not isinstance(item["tags"], list):
            raise ApiError("invalid library")
        seen.add(key)
        assigned = {tags[t] for t in item["tags"]}
        matched = assigned.intersection(seasons)
        excluded = KEEP in assigned
        size = storage(item, api.tv)
        for tag in matched:
            count = counts.setdefault(tag, {"total": 0, "excluded": 0, "size_bytes": 0})
            add_size(count, size)
            count["total"] += 1
            count["excluded"] += int(excluded)
        if season in matched:
            items.append(dict(details(api, item, matched, excluded, seasons, now), size_bytes=size))
    return counts, items


def status(config, season=None) -> dict:
    if season is not None:
        season = season.lower()
        if season not in config.seasons:
            raise ConfigError("unknown season; choose a configured tag")
    now = datetime.now(UTC).astimezone()
    seasons = {}
    for tag, window in config.seasons.items():
        seasons[tag] = dict(
            calendar(window, now.date()), search=window.search, delete=window.delete,
            movies=0, series=0, excluded=0, size_bytes=0,
        )
    ok = not any(row["error"] for row in seasons.values())
    instances = []
    for instance in config.instances:
        row = dict(service=instance.service, name=instance.name, connected=False, error=None)
        instances.append(row)
        try:
            api = Arr(instance)
            counts, items = snapshot(api, seasons, season, now)
        except (ApiError, OSError, KeyError, TypeError, ValueError, AttributeError) as e:
            # Only the client's sanitized errors are safe to display.
            row["error"] = str(e) if isinstance(e, ApiError) else "invalid API response"
            for summary in seasons.values():
                summary["size_bytes"] = None
            ok = False
            continue
        row.update(connected=True, counts=counts)
        if season is not None:
            row["items"] = items
        for tag, count in counts.items():
            seasons[tag]["series" if api.tv else "movies"] += count["total"]
            seasons[tag]["excluded"] += count["excluded"]
            add_size(seasons[tag], count["size_bytes"])
    return dict(
        ok=ok, date=now.date().isoformat(), season=season, instances=instances, seasons=seasons
    )


def format_status(result) -> str:
    lines = [f"Seasonarr status · {result['date']}"]
    for instance in result["instances"]:
        state = "connected" if instance["connected"] else f"error: {instance['error']}"
        lines.append(f"{instance['service']}.{instance['name']}: {state}")
    if not result["ok"]:
        lines.append("Incomplete status: counts cover connected instances only.")
    for tag, row in result["seasons"].items():
        size = row["size_bytes"]
        footprint = "size unknown" if size is None else format_bytes(size)
        state = {True: "active", False: "inactive", None: "unknown"}[row["active"]]
        change = "no upcoming change"
        if row["next_change"]:
            action = "inactive from" if row["active"] else "active from"
            change = f"{action} {row['next_change']}"
        noun = "movie" if row["movies"] == 1 else "movies"
        lines.append(
            f"{tag}: {state}, {row['error'] or change} · {row['movies']} {noun}, "
            f"{row['series']} series ({row['excluded']} excluded) · {footprint}"
        )
    if result["season"] is not None:
        lines.append(f"\n{result['season']} (series missing = aired, monitored episodes)")
        for instance in result["instances"]:
            for item in instance.get("items", []):
                tags = ", ".join(item["active_seasons"]) or "none"
                noun = "file" if item["files"] == 1 else "files"
                lines.append(
                    f"{instance['service']}.{instance['name']} · {item['title']!r}: "
                    f"{'monitored' if item['monitored'] else 'unmonitored'}, "
                    f"{item['files']} {noun}, {item['missing']} missing, "
                    f"{'queued' if item['queued'] else 'not queued'}, active tags: {tags}, "
                    f"{item['reason']}"
                )
    return "\n".join(lines)
