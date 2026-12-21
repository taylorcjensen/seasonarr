"""Command line and single-process scheduler."""

import argparse
import fcntl
import json
import logging
import os
import signal
import time
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cronsim import CronSim, CronSimError

from .api import ApiError
from .config import ConfigError, create, load
from .doctor import doctor, format_doctor
from .notify import notify
from .report import SyncReport
from .status import format_status, status
from .sync import sync

log = logging.getLogger("seasonarr")


def parse(argv):
    parser = argparse.ArgumentParser(prog="seasonarr")
    parser.add_argument(
        "--config-dir",
        type=Path,
        default=Path(os.getenv("SEASONARR_CONFIG_DIR", ".")),
        help="directory containing seasonarr.yml",
    )
    sub = parser.add_subparsers(dest="action", required=True)
    config = sub.add_parser("config", help="create or validate the YAML file")
    config.add_argument("command", choices=["create", "validate"])
    check = sub.add_parser("doctor", help="check the schedule, connections, tags and app settings")
    summary = sub.add_parser("status", help="show seasons, next changes and tagged titles")
    summary.add_argument("season", nargs="?", help="show details for this tag")
    once = sub.add_parser("sync", help="apply the current schedule once")
    once.add_argument("service", nargs="?", choices=["radarr", "sonarr"])
    once.add_argument(
        "--preview", action="store_true", help="show planned changes without making them"
    )
    once.add_argument("--verbose", action="store_true", help="include episode IDs in the log")
    once.add_argument("--date", metavar="YYYY-MM-DD", help="preview the calendar at local noon")
    for command in (once, check, summary):
        command.add_argument("--json", action="store_true", help="write one JSON object to stdout")
    sub.add_parser("serve", help="run on startup and on CRON_SCHEDULE")
    args = parser.parse_args(argv)
    if args.action == "sync" and args.date is not None:
        if not args.preview:
            parser.error("--date requires --preview")
        try:
            day = date.fromisoformat(args.date)
            if day.isoformat() != args.date:
                raise ValueError
        except ValueError:
            parser.error("--date must be a valid YYYY-MM-DD")
        args.date = day
    return args


def run(directory, service=None, preview=False, day=None, report=None, *, config=None):
    if day is not None and not preview:
        raise ConfigError("--date requires --preview")
    # Lock the directory for this run, without creating any files.
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ConfigError("another sync is already running") from None
        config = config or load(directory)
        # A rolling image upgrade must not silently change v0.1's deletion policy.
        # Only check the legacy filename. Never open, update or create it.
        if not preview and (directory / "state.sqlite3").exists():
            raise ConfigError(
                "Upgrading from v0.1: out-of-season tags now delete existing files. "
                "Review sync --preview, then move state.sqlite3 out of the config directory."
            )

        def check_config():
            if preview or load(directory) != config:
                raise ConfigError("write blocked: preview or configuration changed during sync")

        if day is not None:
            when = datetime.combine(day, datetime.min.time()).replace(hour=12).astimezone()
            log.info("Preview for %s using the current library and queue", when.isoformat())
            return sync(config, service, preview=True, clock=lambda: when,
                        before_write=check_config, report=report)
        return sync(config, service, preview=preview, before_write=check_config, report=report)
    finally:
        os.close(fd)


def guarded(directory, service=None, preview=False, day=None, as_json=False):
    report = SyncReport(preview)
    config = None
    try:
        config = load(directory)
        run(directory, service, preview, day, report, config=config)
    except (ConfigError, ApiError) as e:
        report.errors.append(str(e))
    except (OSError, KeyError, TypeError, ValueError, AttributeError, OverflowError) as e:
        report.errors.append(f"{type(e).__name__}: check configuration and API responses; stopped")
    if config is not None:
        notify(config.notifications, report)
    for reason in report.errors:
        log.error("%s", reason)
    if as_json:
        print(json.dumps(report.data()))
    return report.ok


def serve(directory, zone):
    schedule = os.getenv("CRON_SCHEDULE", "0 3 * * *")
    if len(schedule.split()) != 5:
        raise ConfigError("CRON_SCHEDULE requires five fields")
    try:
        next(CronSim(schedule, datetime.now(zone)))
    except StopIteration:
        raise ConfigError("CRON_SCHEDULE has no future run") from None
    if not (directory / "seasonarr.yml").exists():
        log.info("Created %s. Edit it, then restart or wait for the next run.", create(directory))
    else:
        guarded(directory)
    while True:
        now = datetime.now(zone)
        when = next(CronSim(schedule, now))
        log.info("Next sync: %s", when.isoformat())
        time.sleep(max(0, when.timestamp() - time.time()))
        guarded(directory)


def main(argv=None):
    os.umask(0o077)
    args = parse(argv)
    logging.basicConfig(
        level=logging.DEBUG if getattr(args, "verbose", False) else logging.INFO,
        format="%(levelname)s %(message)s",
    )
    directory = args.config_dir
    as_json = getattr(args, "json", False)
    try:
        if args.action == "config":
            if args.command == "create":
                log.info("Created %s", create(directory))
            else:
                config = load(directory)
                config.validate_date(date.today())
                log.info(
                    "Valid: %d instance(s), %d season(s)",
                    len(config.instances),
                    len(config.seasons),
                )
            return 0
        if args.action == "doctor":
            result = doctor(load(directory))
            print(json.dumps(result) if as_json else format_doctor(result))
            return 0 if result["ok"] else 1
        zone = ZoneInfo(os.environ["TZ"]) if "TZ" in os.environ else None
        time.tzset()
        if args.action == "status":
            result = status(load(directory), args.season)
            print(json.dumps(result) if as_json else format_status(result))
            return 0 if result["ok"] else 1
        if args.action == "serve":
            signal.signal(signal.SIGTERM, lambda *_: exit_cleanly())
            serve(directory, zone)
        return 0 if guarded(directory, args.service, args.preview, args.date, as_json) else 1
    except ConfigError as e:
        error = str(e)
    except (ZoneInfoNotFoundError, CronSimError, ValueError, OSError) as e:
        error = f"{type(e).__name__}: check TZ, CRON_SCHEDULE and config directory permissions"
    log.error("%s", error)
    if as_json:
        print(json.dumps({"ok": False, "errors": [error]}))
    return 1


def exit_cleanly():
    raise SystemExit(0)
