"""The YAML file is the entire policy. Never merge defaults into user data."""

import os
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from threading import TIMEOUT_MAX
from urllib.parse import urlsplit

import yaml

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


@dataclass(frozen=True)
class Window:
    start: str
    end: str

    def includes(self, day: date) -> bool:
        md = day.strftime("%m-%d")
        if self.start <= self.end:
            return self.start <= md <= self.end
        return md >= self.start or md <= self.end


@dataclass(frozen=True)
class Windows:
    dates: tuple[Window, ...]

    def includes(self, day: date) -> bool:
        return any(window.includes(day) for window in self.dates)


@dataclass(frozen=True)
class Config:
    instances: tuple[Instance, ...]
    seasons: dict[str, Window | Windows]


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


def season(spec, name):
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
            return parts._replace(netloc=parts.netloc.lower()).geturl().rstrip("/")
    except ValueError:
        pass
    raise ConfigError("base_url must be an HTTP(S) URL without credentials, query or fragment")


def load(directory: Path) -> Config:
    raw = read_yaml(directory / "seasonarr.yml")
    if raw.keys() - {"radarr", "sonarr", "seasons"}:
        raise ConfigError("unknown section; use radarr, sonarr and seasons")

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
            if mapping(spec, where).keys() - {"search_delay_seconds"} != {"base_url", "api_key"}:
                raise ConfigError(
                    f"{where}: specify base_url, api_key and optional search_delay_seconds"
                )
            delay = spec.get("search_delay_seconds", "0")
            if not isinstance(delay, str) or not re.fullmatch(r"[0-9]+", delay):
                raise ConfigError(f"{where}.search_delay_seconds: expected a nonnegative integer")
            try:
                seconds = int(delay)
            except ValueError:
                raise ConfigError(f"{where}.search_delay_seconds: too large") from None
            if seconds > TIMEOUT_MAX:
                raise ConfigError(f"{where}.search_delay_seconds: too large")
            url = normalize_url(resolve(spec["base_url"], f"{where}.base_url"))
            if any(i.base_url == url for i in instances):
                raise ConfigError("duplicate instance URL")
            key = resolve(spec["api_key"], f"{where}.api_key")
            instances.append(Instance(service, name, url, key, seconds))
    if not instances:
        raise ConfigError("configure at least one Radarr or Sonarr instance")
    return Config(tuple(instances), seasons)
