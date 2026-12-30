"""Resolve targets without probing remote servers or guessing a default host."""

import configparser
import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

from pymysql.optionfile import Parser

from .errors import ClientError

SQLITE_HEADER = b"SQLite format 3\x00"
MYSQL_OPTIONS = {
    "host": "host",
    "port": "port",
    "user": "user",
    "password": "password",
    "database": "database",
    "socket": "unix_socket",
    "default-character-set": "charset",
    "ssl-ca": "ssl_ca",
    "ssl-cert": "ssl_cert",
    "ssl-key": "ssl_key",
    "ssl-mode": "ssl_mode",
}


@dataclass
class Target:
    engine: str
    location: str = field(default="", repr=False)
    options: dict = field(default_factory=dict, repr=False)


def read_profiles(path: Path) -> Parser:
    # PyMySQL's parser understands quoted values and does not interpolate `%`.
    cfg = Parser(strict=False)
    try:
        with path.expanduser().open(encoding="utf-8-sig") as file:
            lines = file.readlines()
            if any(line.lstrip().startswith(("!include ", "!includedir ")) for line in lines):
                raise ClientError(f"MySQL !include directives are not supported in {path}; use --my-cnf")
            cfg.read_file(lines, source=str(path))
    except FileNotFoundError:
        pass
    except (OSError, UnicodeError, configparser.Error):
        # ConfigParser errors can contain the actual line, including secrets.
        raise ClientError(f"cannot read MySQL option file {path}") from None
    return cfg


def profile_names(cfg: Parser, *, require_host=False) -> list[str]:
    names = (section[7:] for section in cfg.sections() if section.startswith("client_") and len(section) > 7)
    return sorted(name for name in names if not require_host or mysql_defaults(cfg, name).get("host", "").strip())


def service_names() -> list[str]:
    # Discover only names. libpq owns parsing, precedence and authentication.
    user_file = (Path(os.environ["PGSERVICEFILE"]) if "PGSERVICEFILE" in os.environ
                 else Path.home() / ".pg_service.conf")
    files = [user_file]
    if directory := os.environ.get("PGSYSCONFDIR"):
        files.append(Path(directory) / "pg_service.conf")
    names = set()
    for path in files:
        try:
            with path.open(encoding="utf-8") as file:
                for line in file:
                    match = re.fullmatch(r"\[([^\]\r\n]+)\]", line.strip())
                    if match:
                        names.add(match[1])
        except FileNotFoundError:
            continue
        except (OSError, UnicodeError):
            raise ClientError(f"cannot read PostgreSQL service file {path}") from None
    return sorted(names)


def clickhouse_services():
    path = Path(os.environ.get("CLICKHOUSE_SERVICE_FILE", "~/.clickhouse_service.conf")).expanduser()
    cfg = configparser.ConfigParser(interpolation=None)
    try:
        with path.open(encoding="utf-8-sig") as file:
            cfg.read_file(file)
    except FileNotFoundError:
        pass
    except (OSError, UnicodeError, configparser.Error):
        raise ClientError(f"cannot read ClickHouse service file {path}") from None
    return {name: dict(cfg[name]) for name in sorted(cfg.sections())}


def clickhouse_target(value, options, services=None):
    if services is not None:
        if value not in services:
            raise ClientError("unknown ClickHouse service; use --list-services or a clickhouse:// URI")
        settings = services[value].copy()
    elif value:
        try:
            url = urlsplit(value)
            if not url.hostname or url.fragment or url.query:
                raise ValueError
            settings = {"host": url.hostname, "secure": str(url.scheme == "clickhouses")}
            if url.port is not None:
                settings["port"] = url.port
            if url.username is not None:
                settings["user"] = unquote(url.username)
            if url.password is not None:
                settings["password"] = unquote(url.password)
            if url.path[1:]:
                settings["database"] = unquote(url.path[1:])
        except ValueError:
            raise ClientError("invalid ClickHouse URI") from None
    else:
        settings = {}
    settings.update(options)
    if settings.keys() - {"host", "port", "database", "user", "password", "secure", "cluster"}:
        raise ClientError("unsupported ClickHouse connection option")
    try:
        secure = configparser.ConfigParser.BOOLEAN_STATES[settings.pop("secure", "false").lower()]
        port = int(settings.pop("port", 8443 if secure else 8123))
        if not 1 <= port <= 65535:
            raise ValueError
    except (KeyError, ValueError):
        raise ClientError("invalid ClickHouse secure flag or port") from None
    settings.setdefault("host", "localhost")
    settings.setdefault("user", "default")
    return Target("clickhouse", options=dict(settings, port=port, secure=secure))


def postgres_target(location, options, *, create=False):
    if create or "unix_socket" in options:
        raise ClientError("--create and --socket do not apply to PostgreSQL; use --host for sockets")
    if "database" in options:
        options["dbname"] = options.pop("database")
    return Target("postgres", location, options)


def mysql_defaults(cfg: Parser, profile: str | None = None) -> dict:
    result = {}
    for section in ("client", f"client_{profile}") if profile is not None else ("client",):
        overlay = {}
        if cfg.has_section(section):
            for name, raw in cfg.items(section):
                option = MYSQL_OPTIONS.get(name.lower().replace("_", "-"))
                if option is not None and raw is not None:
                    overlay[option] = cfg.get(section, name)
        overlay_connection(result, overlay)
    return result


def overlay_connection(settings, overlay):
    # A higher-priority TCP endpoint must not silently use a lower-priority socket.
    if ("host" in overlay or "port" in overlay) and "unix_socket" not in overlay:
        settings.pop("unix_socket", None)
    settings.update(overlay)


def mysql_uri(value: str) -> dict:
    try:
        url = urlsplit(value)
        if url.fragment:
            raise ValueError
        result = {}
        supported = {"socket": "unix_socket", "charset": "charset", "ssl-mode": "ssl_mode"}
        for key, entry in parse_qsl(url.query, keep_blank_values=True, strict_parsing=True):
            if key not in supported:
                raise ClientError("unsupported MySQL URI option (supported: socket, charset, ssl-mode)")
            result[supported[key]] = entry
        result.update({k: v for k, v in {
            "host": url.hostname,
            "port": url.port,
            "user": unquote(url.username) if url.username is not None else None,
            "password": unquote(url.password) if url.password is not None else None,
            "database": unquote(url.path[1:]) if url.path.startswith("/") and url.path[1:] else None,
        }.items() if v is not None})
        return result
    except ValueError:
        raise ClientError("invalid MySQL URI") from None


def apply_tls_mode(settings):
    mode = settings.pop("ssl_mode", "").upper()
    if mode == "DISABLED":
        settings["ssl_disabled"] = True
    elif mode == "REQUIRED":
        settings["ssl"] = {"verify_mode": False}
    elif mode in {"VERIFY_CA", "VERIFY_IDENTITY"}:
        settings["ssl_verify_cert"] = True
        settings["ssl_verify_identity"] = mode == "VERIFY_IDENTITY"
    elif mode not in {"", "PREFERRED"}:
        raise ClientError("unrecognized MySQL ssl-mode")
    elif not mode and settings.get("ssl_ca"):
        settings.update(ssl_verify_cert=True, ssl_verify_identity=True)


def resolve(value: str | None, engine: str | None, config_path: Path, *,
            create: bool = False, overrides: dict | None = None, service: str | None = None) -> Target:
    options = {k: v for k, v in (overrides or {}).items() if v is not None}
    if service is not None:
        if engine == "clickhouse" and value is None and not create:
            return clickhouse_target(service, options, clickhouse_services())
        if not service.strip() or value is not None or engine not in (None, "postgres"):
            raise ClientError("use --service NAME without a positional target or a conflicting --engine")
        return postgres_target("", {"service": service, **options}, create=create)
    scheme = re.match(r"^([a-z][a-z0-9+.-]*)://", value or "", re.IGNORECASE)
    if scheme:
        inferred = {"mysql": "mysql", "postgres": "postgres", "postgresql": "postgres",
                    "clickhouse": "clickhouse", "clickhouses": "clickhouse"}.get(scheme[1].lower())
        if inferred is None or engine not in (None, inferred):
            raise ClientError("unsupported target URI scheme or conflicting --engine")
        engine = inferred
        value = scheme[1].lower() + value[scheme.end(1):]

    if engine == "clickhouse":
        if create:
            raise ClientError("--create is only for SQLite")
        return clickhouse_target(value, options, clickhouse_services() if value and not scheme else None)

    if engine == "postgres":
        if value and not scheme:
            if "/" not in value and value in service_names():
                options["service"] = value
            else:
                options.setdefault("database", value)
        return postgres_target(value if scheme else "", options, create=create)

    profile = None
    # Explicit paths never consult a possibly malformed MySQL config file.
    bare = value is not None and value != ":memory:" and "/" not in value
    cfg = None
    if not scheme and (engine == "mysql" or (engine is None and bare and not create)):
        cfg = read_profiles(config_path)
        if not scheme and value is not None and value in profile_names(cfg):
            profile = value

    if engine is None and bare and not create:
        postgres = value in service_names()
        services = clickhouse_services()
        if sum((profile is not None, postgres, value in services, Path(value).exists())) > 1:
            raise ClientError(f"ambiguous target {value!r}; use --service NAME, --engine mysql NAME, "
                              "--engine clickhouse NAME, or an explicit SQLite path")
        if postgres:
            return postgres_target("", {"service": value, **options})
        if value in services:
            return clickhouse_target(value, options, services)

    if engine == "mysql" or profile is not None:
        if create:
            raise ClientError("--create is only for SQLite")
        if value is not None and profile is None and not scheme:
            raise ClientError("unknown MySQL profile; use --list-profiles or a mysql:// URI")
        # A URI may name an unrelated server: never send it profile credentials.
        settings = mysql_uri(value) if scheme else mysql_defaults(cfg, profile)
        overlay_connection(settings, options)
        if "port" in settings:
            try:
                settings["port"] = int(settings["port"])
                if not 1 <= settings["port"] <= 65535:
                    raise ValueError
            except ValueError:
                raise ClientError("MySQL port must be between 1 and 65535") from None
        apply_tls_mode(settings)
        return Target("mysql", options=settings)

    if value is None:
        raise ClientError("specify a target (SQLite path, database URI, MySQL profile, or service); see --help")
    if options:
        raise ClientError("network connection options do not apply to SQLite")
    if value == ":memory:":
        return Target("sqlite", value)

    path = Path(value).expanduser().resolve()
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            raise ClientError(f"not a regular SQLite file: {path}")
        with path.open("rb") as file:
            header = file.read(len(SQLITE_HEADER))
            if header != SQLITE_HEADER and not (create and not header):
                raise ClientError(f"not a SQLite database: {path}")
    except FileNotFoundError:
        if not create:
            raise ClientError(f"unknown target {value!r}; use --list-profiles, --list-services, or --create for SQLite") from None
    except OSError as exc:
        raise ClientError(f"cannot open SQLite target: {exc}") from None
    # URI mode=rw is a second guard against creating a file after a path race.
    return Target("sqlite", path.as_uri() + ("?mode=rwc" if create else "?mode=rw"))
