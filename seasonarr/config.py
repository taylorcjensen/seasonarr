"""The YAML file is the entire policy. Never merge defaults into user data."""

import os
import re
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from threading import TIMEOUT_MAX
from urllib.parse import urlsplit

import holidays
import yaml

from .notifiarr import validate_notifiarr

KEEP = "seasonarr-keep"


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Instance:
    service: str
    name: str
    base_url: str
    api_key: str = field(repr=False)
    search_delay_seconds: int = 0
    max_deletions: int | None = None


@dataclass(frozen=True, kw_only=True)
class Season:
    search: bool = True
    delete: bool = True


@dataclass(frozen=True)
class Window(Season):
    start: str
    end: str

    def includes(self, day: date) -> bool:
        md = day.strftime("%m-%d")
        if self.start <= self.end:
            return self.start <= md <= self.end
        return md >= self.start or md <= self.end


@dataclass(frozen=True)
class Windows(Season):
    dates: tuple[Window, ...]

    def includes(self, day: date) -> bool:
        return any(window.includes(day) for window in self.dates)


@dataclass(frozen=True)
class Holiday(Season):
    holiday: str
    country: str
    subdiv: str | None
    language: str
    before: int
    after: int

    @lru_cache(maxsize=512)  # Status may evaluate many days in the same year.
    def occurrence(self, year: int) -> date:
        where = f"{self.holiday!r} in {self.country} ({year})"
        try:
            calendar = holidays.country_holidays(
                self.country,
                subdiv=self.subdiv,
                language=self.language,
                years=year,
                observed=False,
                expand=False,
            )
            matches = [
                day
                for day in calendar
                if day.year == year and self.holiday in calendar.get_list(day)
            ]
        except Exception as exc:
            raise ConfigError(f"cannot resolve holiday {where}; check country and subdiv") from exc
        if self.language not in calendar.supported_languages:
            raise ConfigError(f"unsupported holiday language {self.language!r} for {where}")
        if len(matches) != 1:
            raise ConfigError(f"expected one date for holiday {where}, found {len(matches)}")
        return matches[0]

    def includes(self, day: date) -> bool:
        # Invert the offsets to find all possible holiday dates. Validate every
        # candidate year, even if one occurrence already makes the season active.
        try:
            first = day - timedelta(days=self.after)
            last = day + timedelta(days=self.before)
        except OverflowError as exc:
            raise ConfigError("holiday window outside supported date range") from exc
        dates = [self.occurrence(year) for year in range(first.year, last.year + 1)]
        return any(first <= occurrence <= last for occurrence in dates)


@dataclass(frozen=True)
class Config:
    instances: tuple[Instance, ...]
    seasons: dict[str, Window | Windows | Holiday]

    notifications: dict[str, dict[str, str]] = field(default_factory=dict, repr=False)

    def validate_date(self, day):
        for season in self.seasons.values():
            season.includes(day)


def create(directory: Path):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / "seasonarr.yml"
    try:
        with path.open("x") as stream:
            path.chmod(0o600)
            stream.write(Path(__file__).with_name("default.yml").read_text())
    except FileExistsError:
        raise ConfigError("seasonarr.yml exists; refusing to overwrite it") from None
    return path


class Loader(yaml.SafeLoader):
    # Read scalars as strings, including tag names like 'on' or 'off'.
    yaml_implicit_resolvers = {}

    def construct_mapping(self, node, deep=False):
        result = {}
        for key, value in node.value:
            if not isinstance(key, yaml.ScalarNode) or key.tag != "tag:yaml.org,2002:str":
                raise ConfigError("expected a plain mapping key")
            if key.value in result:
                raise ConfigError(f"duplicate key on line {key.start_mark.line + 1}")
            result[key.value] = self.construct_object(value, deep=deep)
        return result


@dataclass(frozen=True)
class Reference:
    source: str
    name: str


def reference(loader, node):
    return Reference(node.tag, loader.construct_scalar(node))


for tag in ("!env", "!secret"):
    Loader.add_constructor(tag, reference)


def mapping(value, where):
    if not isinstance(value, dict):
        raise ConfigError(f"{where}: expected a mapping")
    return value


def read_yaml(path):
    try:
        return mapping(yaml.load(path.read_text(), Loader=Loader), path.name)
    except (OSError, UnicodeError, RecursionError, yaml.YAMLError) as e:
        # YAML exception strings can include the line containing the API key.
        mark = getattr(e, "problem_mark", None)
        line = f" at line {mark.line + 1}" if mark else ""
        raise ConfigError(f"cannot read or parse {path.name}{line}") from None


def month_day(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{2}-[0-9]{2}", value):
        try:
            date.fromisoformat("2000-" + value)
            return value
        except ValueError:
            pass
    raise ConfigError("expected a valid MM-DD date")


def window(spec, name):
    if mapping(spec, name).keys() != {"start", "end"}:
        raise ConfigError(f"{name}: specify only start and end")
    return Window(month_day(spec["start"]), month_day(spec["end"]))


def offset(value, name):
    if isinstance(value, str) and re.fullmatch(r"0|[1-9][0-9]{0,2}", value) and int(value) <= 366:
        return int(value)
    raise ConfigError(f"{name}: expected a day count from 0 to 366")


def flag(value, where):
    if isinstance(value, str) and value.lower() in ("true", "false"):
        return value.lower() == "true"
    raise ConfigError(f"{where}: expected true or false")


def season(spec, name):
    dates = {key: value for key, value in spec.items() if key not in {"search", "delete"}}
    return replace(
        calendar(dates, name),
        search=flag(spec.get("search", "true"), f"{name}.search"),
        delete=flag(spec.get("delete", "true"), f"{name}.delete"),
    )


def calendar(spec, name):
    if "holiday" in spec:
        if spec.keys() - {"holiday", "country", "subdiv", "language", "before", "after"}:
            raise ConfigError(f"{name}: unexpected holiday field")
        for key in {"holiday", "country"} | (spec.keys() & {"subdiv", "language"}):
            value = spec.get(key)
            if not isinstance(value, str) or not value.strip():
                raise ConfigError(f"{name}: expected a nonempty {key}")
        if not re.fullmatch("[A-Z]{2}", spec["country"]):
            raise ConfigError(f"{name}: expected a two-letter country code")
        return Holiday(
            spec["holiday"],
            spec["country"],
            spec.get("subdiv"),
            spec.get("language", "en_US"),
            offset(spec.get("before", "0"), name),
            offset(spec.get("after", "0"), name),
        )
    if spec.keys() == {"dates"}:
        dates = spec["dates"]
        if not isinstance(dates, list) or not dates:
            raise ConfigError(f"{name}: dates must be a nonempty list of windows")
        return Windows(tuple(window(item, name) for item in dates))
    return window(spec, name)


def normalize_url(url):
    try:
        parts = urlsplit(url)
        if (
            parts.scheme in ("http", "https")
            and parts.hostname
            and parts.username is None
            and not parts.query
            and not parts.fragment
            and parts.port != 0
            and not re.search(r"[\s\\?#]", url)
        ):
            host = parts.hostname
            if ":" in host:
                host = f"[{host}]"
            default_port = 443 if parts.scheme == "https" else 80
            if parts.port not in (None, default_port):
                host += f":{parts.port}"
            return parts._replace(netloc=host).geturl().rstrip("/")
    except ValueError:
        pass
    raise ConfigError("base_url must be an HTTP(S) URL without credentials, query or fragment")


def count(value, where):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]+", value):
        raise ConfigError(f"{where}: expected a nonnegative integer")
    try:
        return int(value)
    except ValueError:
        raise ConfigError(f"{where}: too large") from None


# Each destination has required and optional settings.
DESTINATIONS = {
    "notifiarr": ({"api_key", "channel"}, set()),
    "apprise": ({"url"}, set()),
    "ntfy": ({"url"}, {"token"}),
    "discord": ({"url"}, set()),
    "webhook": ({"url"}, set()),
}


def notifications(raw, resolve):
    result = {}
    for kind, spec in mapping(raw, "notifications").items():
        if kind not in DESTINATIONS:
            raise ConfigError("unknown notification destination")
        required, optional = DESTINATIONS[kind]
        where = f"notifications.{kind}"
        if mapping(spec, where).keys() - optional != required:
            raise ConfigError(f"{where}: check required and optional settings")
        settings = {key: resolve(value, f"{where}.{key}") for key, value in spec.items()}
        if kind == "notifiarr":
            try:
                validate_notifiarr(settings)
            except ValueError as e:
                raise ConfigError(f"{where}: {e}") from None
            result[kind] = settings
            continue
        url = settings["url"]
        if kind == "apprise":
            if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://\S+$", url):
                raise ConfigError(f"{where}: expected a service URL")
            result[kind] = settings
            continue
        try:
            parts = urlsplit(url)
            valid = (
                parts.scheme in {"http", "https"}
                and parts.hostname and parts.username is None and parts.port != 0
                and not re.search(r"[\s\\#]", url)
            )
        except ValueError:
            valid = False
        if not valid:
            raise ConfigError(f"{where}: invalid URL")
        result[kind] = settings
    return result


def load(directory: Path) -> Config:
    raw = read_yaml(directory / "seasonarr.yml")
    if raw.keys() - {"radarr", "sonarr", "seasons", "notifications"}:
        raise ConfigError("unknown section; use radarr, sonarr, seasons and notifications")

    secrets = None

    def resolve(value, where):
        nonlocal secrets
        if isinstance(value, Reference):
            if value.source == "!env":
                value = os.environ.get(value.name)
            else:
                if secrets is None:
                    secrets = read_yaml(directory / "secrets.yml")
                value = secrets.get(value.name)
        if (
            not isinstance(value, str)
            or not value
            or not value.isascii()
            or not value.isprintable()
            or value != value.strip()
            or value.startswith("YOUR_")
        ):
            raise ConfigError(f"{where}: missing, placeholder or invalid value")
        return value

    seasons = {}
    for label, spec in mapping(raw.get("seasons"), "seasons").items():
        name = label.lower()
        if not re.fullmatch("[a-zA-Z0-9-]+", label) or name == KEEP or name in seasons:
            raise ConfigError("invalid, reserved or duplicate tag in seasons")
        seasons[name] = season(mapping(spec, name), name)

    instances = []
    for service in ("radarr", "sonarr"):
        for name, spec in mapping(raw.get(service, {}), service).items():
            if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
                raise ConfigError(f"{service}: invalid instance name")
            where = f"{service}.{name}"
            optional = {"search_delay_seconds", "max_deletions"}
            if mapping(spec, where).keys() - optional != {"base_url", "api_key"}:
                raise ConfigError(
                    f"{where}: specify base_url, api_key and optional search_delay_seconds, max_deletions"
                )
            limit = None
            if "max_deletions" in spec:
                limit = count(spec["max_deletions"], f"{where}.max_deletions")
            seconds = count(spec.get("search_delay_seconds", "0"), f"{where}.search_delay_seconds")
            if seconds > TIMEOUT_MAX:
                raise ConfigError(f"{where}.search_delay_seconds: too large")
            url = normalize_url(resolve(spec["base_url"], f"{where}.base_url"))
            if any(i.base_url == url for i in instances):
                raise ConfigError("duplicate instance URL")
            key = resolve(spec["api_key"], f"{where}.api_key")
            instances.append(Instance(service, name, url, key, seconds, limit))
    if not instances:
        raise ConfigError("configure at least one Radarr or Sonarr instance")
    return Config(tuple(instances), seasons, notifications(raw.get("notifications", {}), resolve))
