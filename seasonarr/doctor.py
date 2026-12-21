"""Read-only diagnostics. Never report URLs, server payloads or exception text."""

import os
import re
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cronsim import CronSim, CronSimError

from .api import ApiError, Arr
from .config import Config, ConfigError


def _schedule(config, add):
    try:
        zone = ZoneInfo(os.environ["TZ"]) if "TZ" in os.environ else None
    except (ZoneInfoNotFoundError, ValueError, OSError):
        add("TZ", "error", "Set TZ to an installed IANA time zone, e.g. America/Chicago.")
        now = None
    else:
        now = datetime.now(zone)
        add("TZ", "ok", f"{zone or 'system local'}; today is {now.date()}")

    schedule = os.getenv("CRON_SCHEDULE", "0 3 * * *")
    try:
        if len(schedule.split()) != 5:
            raise ValueError
        when = next(CronSim(schedule, now or datetime.now()))
    except (CronSimError, ValueError, StopIteration, OverflowError):
        add("CRON_SCHEDULE", "error", "Use five cron fields with a future run, e.g. 0 3 * * *.")
    else:
        message = f"Next scheduled sync: {when.isoformat()}" if now else "Valid cron expression."
        add("CRON_SCHEDULE", "ok", message)

    if not config.seasons:
        add("seasons", "warning", "No seasons configured; nothing will match.")
    elif now:
        active = []
        valid = True
        for label, window in config.seasons.items():
            try:
                if window.includes(now.date()):
                    active.append(label)
            except ConfigError:
                valid = False
                add(f"seasons.{label}", "error", "Cannot resolve this season; check its dates.")
        if valid:
            add("seasons", "ok", "Active today: " + (", ".join(active) or "none"))


def _hint(error):
    # Match only the client's fixed error markers; never echo arbitrary text.
    match = re.search(r": HTTP (\d{3})$", str(error))
    if match:
        code = match[1]
        if code in ("401", "403"):
            return f"HTTP {code}: check api_key and proxy permissions."
        return f"HTTP {code}: check base_url, URL prefix and proxy (no redirects)."
    if str(error).endswith("JSONDecodeError"):
        return "Expected v3 JSON; check base_url and proxy login pages."
    return "Check base_url, DNS, port, TLS and v3 API response."


def _settings(api, name, add):
    try:
        settings = api.request("GET", "config/mediamanagement")
    except ApiError as error:
        add(name + ".mediamanagement", "warning", "Settings unavailable. " + _hint(error))
        return
    if not isinstance(settings, dict):
        settings = {}

    path = settings.get("recycleBin")
    days = settings.get("recycleBinCleanupDays")
    check = name + ".recycleBin"
    if "recycleBin" not in settings or (path is not None and not isinstance(path, str)):
        add(check, "warning", "Check Recycle Bin in Media Management; setting unknown.")
    elif not path or not path.strip():
        add(check, "warning", "Recycle Bin disabled; off-season deletion may be permanent.")
    elif type(days) is not int or days < 0:
        add(check, "warning", "Recycle Bin configured; check cleanup days in Media Management.")
    else:
        cleanup = f"cleanup after {days} days" if days else "automatic cleanup disabled"
        add(check, "ok", f"Recycle Bin configured; {cleanup}.")

    if api.tv:
        check = name + ".autoUnmonitorPreviouslyDownloadedEpisodes"
        enabled = settings.get("autoUnmonitorPreviouslyDownloadedEpisodes")
        if enabled is True:
            add(
                check,
                "warning",
                "Disable automatic unmonitoring of deleted episodes in Media "
                "Management; Seasonarr won't request unmonitored episodes next season.",
            )
        elif enabled is False:
            add(
                check,
                "ok",
                "Automatic unmonitoring off; only monitored, aired episodes are eligible.",
            )
        else:
            add(
                check,
                "warning",
                "Check automatic unmonitoring of deleted episodes in Media "
                "Management; setting unknown.",
            )


def _instance(instance, seasons, add):
    name = f"{instance.service}.{instance.name}"
    api = Arr(instance)
    try:
        status = api.request("GET", "system/status")
    except ApiError as error:
        add(name, "error", _hint(error))
        return
    app = status.get("appName") if isinstance(status, dict) else None
    if not isinstance(app, str) or app.lower() != instance.service:
        add(name, "error", f"Expected {instance.service}; check instance type and base_url.")
        return
    add(name, "ok", "Connected to expected v3 API.")
    try:
        tags = api.tags()
    except ApiError as error:
        add(name + ".tags", "error", _hint(error))
    else:
        missing = sorted(seasons.keys() - set(tags.values()))
        if missing:
            add(name + ".tags", "warning", "Missing configured tags: " + ", ".join(missing))
        else:
            add(name + ".tags", "ok", "All configured tags present.")
    _settings(api, name, add)


def doctor(config: Config) -> dict:
    checks = []

    def add(name, status, message):
        checks.append({"name": name, "status": status, "message": message})

    _schedule(config, add)
    for instance in config.instances:
        try:
            _instance(instance, config.seasons, add)
        except (OSError, ValueError, RecursionError, OverflowError):
            add(f"{instance.service}.{instance.name}", "error", "Check base_url and API response.")
    return {"ok": not any(c["status"] == "error" for c in checks), "checks": checks}


def format_doctor(result) -> str:
    return "\n".join(f"{c['status'].upper()} {c['name']}: {c['message']}" for c in result["checks"])
