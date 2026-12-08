"""Engine settings with independent feature TOML and legacy environment fallbacks."""

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, FrozenSet, Mapping, Optional, Tuple
from urllib.parse import urlsplit

from kisara.bot.features import FEATURES
from kisara.shared.news import (
    DEFAULT_NEWS_API_URL, NEWS_PROVIDER_60S, NEWS_PROVIDERS, valid_news_api_url,
)
from .export import ExportConfig

from .feature_files import (
    ConfigurationError, boolean, engine_config_root, groups, load_feature,
    percent, string, words,
)


DEFAULT_ENGINE = "onebot"
DEFAULT_ONEBOT_WS_URL = "ws://napcat:3001"
SUPPORTED_ENGINES = ("onebot", "official", "telegram")
DEFAULT_TELEGRAM_API_BASE_URL = "https://api.telegram.org"


@dataclass(frozen=True)
class GroupOverride:
    """Validated overrides for one allowed group."""

    chat: Mapping[str, object] = field(default_factory=dict)
    tarot_spread_rate: Optional[int] = None


@dataclass(frozen=True)
class Settings:
    """Runtime settings shared by the selected protocol adapter."""

    engine: str
    instance_id: str
    allowed_users: FrozenSet[str]
    groups_enabled: bool
    allowed_groups: FrozenSet[str]
    onebot_ws_url: Optional[str] = None
    onebot_access_token: Optional[str] = None
    app_id: Optional[str] = None
    app_secret: Optional[str] = None
    chat_enabled: bool = True
    chat_bot_name: str = "Kisara"
    chat_sender_name: str = "you"
    chat_library: str = "cute"
    chat_trigger_rate: int = 30
    chat_similarity_rate: int = 60
    chat_ignored_phrases: FrozenSet[str] = frozenset()
    chat_banned_users: FrozenSet[str] = frozenset()
    chat_always_reply_users: FrozenSet[str] = frozenset()
    chat_reply_to_mentions: bool = True
    tarot_enabled: bool = True
    tarot_spread_rate: int = 5
    tarot_image_dir: str = "data/kisara/tarotCards"
    saucenao_key: str = ""
    music_api_url: str = ""
    tianapi_key: str = ""
    news_push_groups: FrozenSet[str] = frozenset()
    news_push_hour: int = 10
    news_push_minute: int = 30
    news_cache_days: int = 7
    news_cache_dir: str = "data/daily-news"
    news_font_paths: Tuple[str, ...] = ()
    state_dir: str = "data/kisara"
    admin_users: FrozenSet[str] = frozenset()
    group_overrides: Mapping[str, GroupOverride] = field(default_factory=dict)
    news_push_users: FrozenSet[str] = frozenset()

    telegram_token: Optional[str] = None
    ping_enabled: bool = True
    help_enabled: bool = True
    music_enabled: bool = True
    news_enabled: bool = True
    news_push_enabled: bool = True
    telegram_message_log_enabled: bool = False
    telegram_api_base_url: str = DEFAULT_TELEGRAM_API_BASE_URL
    telegram_local_mode: bool = False
    public_features: FrozenSet[str] = frozenset()
    news_push_retry_seconds: int = 60
    export_video: ExportConfig = field(default_factory=ExportConfig)
    news_provider: str = NEWS_PROVIDER_60S
    news_api_url: str = DEFAULT_NEWS_API_URL

    @property
    def config_root(self) -> Path:
        """Use the selected engine's root for every configuration entrypoint."""
        return engine_config_root(self.engine)

    @classmethod
    def from_environment(cls) -> "Settings":
        """Resolve the selected engine namespace, then validate runtime settings."""

        engine = os.environ.get("KISARA_ENGINE", DEFAULT_ENGINE).strip().lower()
        if engine not in SUPPORTED_ENGINES:
            supported = ", ".join(SUPPORTED_ENGINES)
            raise ConfigurationError(
                "Unknown KISARA_ENGINE {!r}. Choose one of: {}.".format(
                    engine, supported
                )
            )

        config_root = engine_config_root(engine)
        environment = _engine_environment(os.environ, engine)
        public_features = _read_public_features(environment, engine)
        instance_id = environment.get("KISARA_INSTANCE_ID", "personal").strip()
        if not instance_id:
            raise ConfigurationError("KISARA_INSTANCE_ID must not be empty.")

        allowed_users = _read_csv("KISARA_ALLOWED_USERS", environment=environment)
        admin_users = _read_csv("KISARA_ADMIN_USERS", environment=environment)
        if not admin_users.issubset(allowed_users):
            raise ConfigurationError("KISARA_ADMIN_USERS must be allowed users.")
        groups_enabled = _read_bool(
            "KISARA_GROUPS_ENABLED", default=False, environment=environment,
        )
        allowed_groups = _read_csv("KISARA_ALLOWED_GROUPS", environment=environment)
        group_overrides = (
            _read_group_overrides(allowed_groups, config_root, environment=environment)
            if engine != "telegram" else {}
        )
        chat_file = load_feature("chat", config_root) if engine != "telegram" else {}
        tarot_file = load_feature("tarot", config_root) if engine != "telegram" else {}
        news_file = load_feature("news", config_root)
        source_file = load_feature("source", config_root) if engine != "telegram" else {}
        music_file = load_feature("music", config_root)
        love_file = load_feature("love", config_root) if engine != "telegram" else {}
        if engine != "telegram":
            chat_options = {
                "chat_enabled": boolean(chat_file, "enabled",
                                        lambda: _read_bool("KISARA_CHAT_ENABLED", True, environment=environment), "chat"),
                "chat_bot_name": string(chat_file, "bot_name",
                                        lambda: environment.get("KISARA_CHAT_BOT_NAME", "Kisara").strip(), "chat"),
                "chat_sender_name": string(chat_file, "sender_name",
                                           lambda: environment.get("KISARA_CHAT_SENDER_NAME", "you").strip(), "chat"),
                "chat_library": string(chat_file, "library",
                                       lambda: environment.get("KISARA_CHAT_LIBRARY", "cute").strip(), "chat").lower(),
                "chat_trigger_rate": percent(chat_file, "trigger_rate",
                                             lambda: _read_percent("KISARA_CHAT_TRIGGER_RATE", 30, environment=environment), "chat"),
                "chat_similarity_rate": percent(chat_file, "similarity_rate",
                                                lambda: _read_percent("KISARA_CHAT_SIMILARITY_RATE", 60, environment=environment), "chat"),
                "chat_ignored_phrases": words(chat_file, "ignored_phrases",
                                              lambda: _read_csv("KISARA_CHAT_IGNORED_PHRASES", environment=environment), "chat"),
                "chat_banned_users": words(chat_file, "banned_users",
                                           lambda: _read_csv("KISARA_CHAT_BANNED_USERS", environment=environment), "chat"),
                "chat_always_reply_users": words(chat_file, "always_reply_users",
                                                 lambda: _read_csv("KISARA_CHAT_ALWAYS_REPLY_USERS", environment=environment), "chat"),
                "chat_reply_to_mentions": boolean(chat_file, "reply_to_mentions",
                                                  lambda: _read_bool("KISARA_CHAT_REPLY_TO_MENTIONS", True, environment=environment), "chat"),
            }
            if not chat_options["chat_bot_name"] or not chat_options["chat_sender_name"]:
                raise ConfigurationError("Chat display names must not be empty.")
            if chat_options["chat_library"] not in {"cute", "tsundere", "mixed"}:
                raise ConfigurationError(
                    "KISARA_CHAT_LIBRARY must be cute, tsundere, or mixed."
                )
            tarot_options = {
                "tarot_enabled": boolean(tarot_file, "enabled",
                                         lambda: _read_bool("KISARA_TAROT_ENABLED", True, environment=environment), "tarot"),
                "tarot_spread_rate": percent(tarot_file, "spread_rate",
                                            lambda: _read_percent("KISARA_TAROT_SPREAD_RATE", 5, environment=environment), "tarot"),
                "tarot_image_dir": string(tarot_file, "image_dir",
                                          lambda: environment.get(
                                              "KISARA_TAROT_IMAGE_DIR", "data/kisara/tarotCards"
                                          ).strip(), "tarot"),
            }
        else:
            chat_options = {"chat_enabled": False}
            tarot_options = {"tarot_enabled": False}
        public_options = {
            "saucenao_key": string(source_file, "api_key",
                                   lambda: environment.get("SAUCENAO_API_KEY", "").strip() if engine != "telegram" else "",
                                   "source", allow_empty=True),
            "music_api_url": string(music_file, "api_url",
                                    lambda: environment.get("KISARA_MUSIC_API_URL", "").strip(),
                                    "music", allow_empty=True),
            "tianapi_key": string(love_file, "api_key",
                                  lambda: environment.get("TIANAPI_KEY", "").strip() if engine != "telegram" else "",
                                  "love", allow_empty=True),
        }
        music_api_url = public_options["music_api_url"]
        if music_api_url and not music_api_url.startswith(("http://", "https://")):
            raise ConfigurationError("KISARA_MUSIC_API_URL must be an HTTP URL.")
        feature_options = {
            "public_features": public_features,
            "ping_enabled": boolean(
                load_feature("ping", config_root), "enabled",
                lambda: _read_bool("KISARA_PING_ENABLED", True, environment=environment),
                "ping",
            ),
            "help_enabled": boolean(
                load_feature("help", config_root), "enabled",
                lambda: _read_bool("KISARA_HELP_ENABLED", True, environment=environment),
                "help",
            ),
            "music_enabled": boolean(
                music_file, "enabled",
                lambda: _read_bool("KISARA_MUSIC_ENABLED", True, environment=environment),
                "music",
            ),
            "news_enabled": boolean(
                news_file, "enabled",
                lambda: _read_bool("KISARA_NEWS_ENABLED", True, environment=environment),
                "news",
            ),
            "news_push_enabled": boolean(
                news_file, "push_enabled",
                lambda: _read_bool("KISARA_NEWS_PUSH_ENABLED", True, environment=environment),
                "news",
            ),
        }
        news_push_groups = words(news_file, "push_groups",
                                 lambda: _read_csv("KISARA_NEWS_PUSH_GROUPS", environment=environment), "news")
        news_push_users = words(news_file, "push_users",
                                lambda: _read_csv("KISARA_NEWS_PUSH_USERS", environment=environment), "news")
        if engine != "telegram" and any(not user.isascii() or not user.isdecimal() or user.startswith("0")
               for user in news_push_users):
            raise ConfigurationError("news.push_users must contain positive canonical decimal QQ numbers.")
        if not news_push_users.issubset(allowed_users):
            raise ConfigurationError("News push users must be in KISARA_ALLOWED_USERS.")
        if news_push_groups and not groups_enabled:
            raise ConfigurationError("News push requires KISARA_GROUPS_ENABLED=true.")
        if (news_push_groups or news_push_users) and engine not in {"onebot", "telegram"}:
            raise ConfigurationError("Scheduled news push requires the OneBot engine.")
        if engine == "telegram":
            if any(not _canonical_id(user, negative=False) for user in allowed_users | news_push_users):
                raise ConfigurationError("Telegram users must be positive canonical decimal IDs.")
            if any(not _canonical_id(group, negative=True) for group in allowed_groups | news_push_groups):
                raise ConfigurationError("Telegram groups must be negative canonical decimal IDs.")
        if not news_push_groups.issubset(allowed_groups):
            raise ConfigurationError("News push groups must be in KISARA_ALLOWED_GROUPS.")
        news_time = string(news_file, "push_time",
                           lambda: environment.get("KISARA_NEWS_PUSH_TIME", "10:30").strip(), "news")
        news_push_hour, news_push_minute = _parse_clock_time(news_time, "news.push_time")
        if "push_retry_seconds" in news_file:
            news_push_retry_seconds = news_file["push_retry_seconds"]
        else:
            try:
                news_push_retry_seconds = int(environment.get("KISARA_NEWS_PUSH_RETRY_SECONDS", "60"))
            except ValueError as error:
                raise ConfigurationError("news.push_retry_seconds must be a positive integer.") from error
        if type(news_push_retry_seconds) is not int or news_push_retry_seconds <= 0:
            raise ConfigurationError("news.push_retry_seconds must be a positive integer.")
        news_cache_days = news_file.get("cache_days", 7)
        if type(news_cache_days) is not int or not 1 <= news_cache_days <= 3650:
            raise ConfigurationError("news.cache_days must be an integer from 1 to 3650.")
        news_cache_dir = string(
            news_file, "cache_dir",
            lambda: environment.get("KISARA_NEWS_CACHE_DIR", "data/daily-news").strip(),
            "news",
        )
        font_paths = news_file.get("font_paths", [])
        if not isinstance(font_paths, list) or any(
            not isinstance(path, str) or not path.strip() for path in font_paths
        ):
            raise ConfigurationError("news.font_paths must be a list of nonempty font paths.")
        news_font_paths = tuple(path.strip() for path in font_paths)
        news_provider = string(news_file, "provider", lambda: NEWS_PROVIDER_60S, "news")
        if news_provider not in NEWS_PROVIDERS:
            raise ConfigurationError("news.provider must be one of: {}.".format(", ".join(NEWS_PROVIDERS)))
        news_api_url = string(news_file, "api_url", lambda: DEFAULT_NEWS_API_URL, "news")
        if not valid_news_api_url(news_api_url):
            raise ConfigurationError("news.api_url must be an absolute HTTP(S) endpoint without credentials, query or fragment.")
        group_overrides = _merge_feature_group_overrides(
            group_overrides, chat_file, tarot_file, allowed_groups
        )
        state_dir = environment.get("KISARA_STATE_DIR", "data/kisara").strip()
        if not state_dir:
            raise ConfigurationError("KISARA_STATE_DIR must not be empty.")
        news_options = {
            "news_push_groups": news_push_groups,
            "news_push_users": news_push_users,
            "news_push_hour": news_push_hour,
            "news_push_minute": news_push_minute,
            "news_push_retry_seconds": news_push_retry_seconds,
            "news_cache_days": news_cache_days,
            "news_cache_dir": news_cache_dir,
            "news_font_paths": news_font_paths,
            "news_provider": news_provider,
            "news_api_url": news_api_url,
            "state_dir": state_dir,
            "admin_users": admin_users,
            "group_overrides": group_overrides,
        }

        if engine == "onebot":
            onebot_ws_url = (
                environment.get("ONEBOT_WS_URL", DEFAULT_ONEBOT_WS_URL).strip()
            )
            if not onebot_ws_url.startswith(("ws://", "wss://")):
                raise ConfigurationError(
                    "ONEBOT_WS_URL must start with ws:// or wss://."
                )
            onebot_access_token = _read_required(
                ("ONEBOT_ACCESS_TOKEN",), "ONEBOT_ACCESS_TOKEN", environment=environment,
            )
            return cls(
                engine=engine,
                instance_id=instance_id,
                allowed_users=allowed_users,
                groups_enabled=groups_enabled,
                allowed_groups=allowed_groups,
                onebot_ws_url=onebot_ws_url,
                onebot_access_token=onebot_access_token,
                export_video=ExportConfig.load(config_root, environment),
                **chat_options,
                **tarot_options,
                **public_options,
                **news_options,
                **feature_options,
            )

        if engine == "telegram":
            api_base_url = environment.get(
                "TELEGRAM_API_BASE_URL", DEFAULT_TELEGRAM_API_BASE_URL,
            ).strip().rstrip("/")
            try:
                endpoint = urlsplit(api_base_url)
                valid_endpoint = (
                    endpoint.scheme in {"http", "https"} and endpoint.hostname
                    and not any(character.isspace() or ord(character) < 32 for character in api_base_url)
                    and "@" not in endpoint.netloc
                    and not endpoint.username and not endpoint.password
                    and not endpoint.query and not endpoint.fragment
                    and endpoint.port != 0
                )
            except ValueError:
                valid_endpoint = False
            if not valid_endpoint:
                raise ConfigurationError(
                    "TELEGRAM_API_BASE_URL must be an HTTP(S) server URL without credentials, query or fragment."
                )
            local_mode = _read_bool("TELEGRAM_LOCAL_MODE", False, environment)
            if local_mode and endpoint.hostname.lower() == "api.telegram.org":
                raise ConfigurationError("TELEGRAM_LOCAL_MODE requires a local Bot API server endpoint.")
            return cls(
                engine=engine, instance_id=instance_id, allowed_users=allowed_users,
                groups_enabled=groups_enabled, allowed_groups=allowed_groups,
                telegram_api_base_url=api_base_url, telegram_local_mode=local_mode,
                telegram_message_log_enabled=_read_bool(
                    "TELEGRAM_MESSAGE_LOG_ENABLED", default=False, environment=environment,
                ),
                telegram_token=_read_required(
                    ("TELEGRAM_BOT_TOKEN",), "TELEGRAM_BOT_TOKEN", environment=environment,
                ),
                **chat_options, **tarot_options, **public_options, **news_options,
                **feature_options,
            )

        app_id = _read_required(("AppID", "APP_ID"), "AppID", environment=environment)
        app_secret = _read_required(("AppSecret", "APP_SECRET"), "AppSecret", environment=environment)
        return cls(
            engine=engine,
            instance_id=instance_id,
            allowed_users=allowed_users,
            groups_enabled=groups_enabled,
            allowed_groups=allowed_groups,
            app_id=app_id,
            app_secret=app_secret,
            **chat_options,
            **tarot_options,
            **public_options,
            **news_options,
            **feature_options,
        )


def _engine_environment(source: Mapping[str, str], engine: str) -> Mapping[str, str]:
    """Copy deployment aliases into runtime fields without changing the process."""
    environment = dict(source)
    suffixes = (
        "INSTANCE_ID", "ALLOWED_USERS", "ADMIN_USERS", "GROUPS_ENABLED", "PUBLIC_FEATURE",
        "ALLOWED_GROUPS", "PING_ENABLED", "HELP_ENABLED", "MUSIC_ENABLED",
        "NEWS_ENABLED", "NEWS_PUSH_ENABLED", "MUSIC_API_URL", "NEWS_PUSH_USERS",
        "NEWS_PUSH_GROUPS", "NEWS_PUSH_TIME", "NEWS_PUSH_RETRY_SECONDS", "NEWS_CACHE_DIR", "STATE_DIR",
    )
    if engine == "onebot":
        suffixes += (
            "CHAT_ENABLED", "CHAT_BOT_NAME", "CHAT_SENDER_NAME", "CHAT_LIBRARY",
            "CHAT_TRIGGER_RATE", "CHAT_SIMILARITY_RATE", "CHAT_IGNORED_PHRASES",
            "CHAT_BANNED_USERS", "CHAT_ALWAYS_REPLY_USERS", "CHAT_REPLY_TO_MENTIONS",
            "TAROT_ENABLED", "TAROT_SPREAD_RATE", "TAROT_IMAGE_DIR", "GROUP_CONFIG_PATH",
            "BILIBILI_SESSDATA", "EXPORT_VIDEO_ENABLED", "EXPORT_MAX_FILE_BYTES",
            "EXPORT_TIMEOUT_SECONDS", "EXPORT_MAX_URLS",
        )
    for suffix in suffixes:
        alias = "{}_{}".format(engine.upper(), suffix)
        if alias in source:
            environment["KISARA_" + suffix] = source[alias]
    if engine == "onebot":
        for name in ("SAUCENAO_API_KEY", "TIANAPI_KEY"):
            alias = "ONEBOT_" + name
            if alias in source:
                environment[name] = source[alias]
    if engine == "official":
        for suffix, legacy, sdk_alias in (
            ("APP_ID", "AppID", "APP_ID"),
            ("APP_SECRET", "AppSecret", "APP_SECRET"),
        ):
            alias = "OFFICIAL_" + suffix
            if alias in source:
                environment[legacy] = source[alias]
                environment.pop(sdk_alias, None)
    return environment


def _read_required(names: Tuple[str, ...], label: str, environment: Mapping[str, str]) -> str:
    """Return the first non-empty environment variable in ``names``."""

    for name in names:
        value = environment.get(name, "").strip()
        if value:
            return value

    raise ConfigurationError("Missing required configuration: {}.".format(label))


def _read_csv(name: str, environment: Mapping[str, str]) -> FrozenSet[str]:
    """Read a comma-separated environment variable as normalized identifiers."""

    values = environment.get(name, "").split(",")
    return frozenset(value.strip() for value in values if value.strip())


def _read_public_features(environment: Mapping[str, str], engine: str) -> FrozenSet[str]:
    """Validate canonical ordinary feature names for the selected engine only."""
    raw = environment.get("KISARA_PUBLIC_FEATURE", "tguid" if engine == "telegram" else "")
    names = frozenset(value.strip() for value in raw.split(",") if value.strip())
    definitions = {definition.name: definition for definition in FEATURES}
    for name in names:
        definition = definitions.get(name)
        if definition is None or definition.trigger != "command" or engine not in definition.engines:
            raise ConfigurationError(
                "{}_PUBLIC_FEATURE requires canonical ordinary feature names supported by {}; invalid entry: {!r}.".format(
                    engine.upper(), engine, name,
                )
            )
    return names


def _read_bool(name: str, default: bool, environment: Mapping[str, str]) -> bool:
    """Read a strict boolean environment variable."""

    raw_value = environment.get(name)
    if raw_value is None or not raw_value.strip():
        return default

    normalized = raw_value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ConfigurationError(
        "{} must be one of true, false, 1, or 0.".format(name)
    )


def _read_percent(name: str, default: int, environment: Mapping[str, str]) -> int:
    """Read an integer percentage from zero through one hundred."""

    value = environment.get(name, str(default)).strip()
    try:
        percent = int(value)
    except ValueError:
        raise ConfigurationError("{} must be an integer from 0 to 100.".format(name))
    if percent < 0 or percent > 100:
        raise ConfigurationError("{} must be an integer from 0 to 100.".format(name))
    return percent


def _parse_clock_time(value: str, name: str) -> Tuple[int, int]:
    """Parse an HH:MM China Standard Time schedule."""
    parts = value.split(":")
    if len(parts) != 2 or any(len(part) != 2 or not part.isdigit() for part in parts):
        raise ConfigurationError("{} must use HH:MM format.".format(name))
    hour, minute = (int(part) for part in parts)
    if hour > 23 or minute > 59:
        raise ConfigurationError("{} must be a valid time of day.".format(name))
    return hour, minute


def _read_group_overrides(
    allowed_groups: FrozenSet[str], config_root: Path, environment: Mapping[str, str],
) -> Mapping[str, GroupOverride]:
    """Load optional group settings without accepting unknown or disallowed keys."""

    configured_path = environment.get("KISARA_GROUP_CONFIG_PATH", "").strip()
    path = Path(configured_path) if configured_path else config_root / "groups.json"
    if not path.exists():
        if configured_path:
            raise ConfigurationError("Group config file does not exist: {}.".format(path))
        return {}
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ConfigurationError("Cannot read group config: {}.".format(error)) from error
    if not isinstance(document, dict):
        raise ConfigurationError("Group config must be a JSON object.")
    result: Dict[str, GroupOverride] = {}
    for group_id, value in document.items():
        if group_id not in allowed_groups:
            raise ConfigurationError("Group override is not in KISARA_ALLOWED_GROUPS: {}.".format(group_id))
        if not isinstance(value, dict) or set(value) - {"chat", "tarot"}:
            raise ConfigurationError("Invalid group override for {}.".format(group_id))
        chat = value.get("chat", {})
        tarot = value.get("tarot", {})
        if not isinstance(tarot, dict) or set(tarot) - {"spread_rate"}:
            raise ConfigurationError("Invalid tarot override for {}.".format(group_id))
        parsed_chat = _parse_chat_override(chat, group_id)
        spread_rate = tarot.get("spread_rate")
        if spread_rate is not None:
            spread_rate = _validate_percent(spread_rate, "spread_rate", group_id)
        result[group_id] = GroupOverride(parsed_chat, spread_rate)
    return result


def _merge_feature_group_overrides(
    legacy: Mapping[str, GroupOverride], chat_file: Mapping[str, object],
    tarot_file: Mapping[str, object], allowed_groups: FrozenSet[str],
) -> Mapping[str, GroupOverride]:
    """Apply each feature's group table over legacy group overrides."""
    result = dict(legacy)
    for group_id, value in groups(chat_file, "chat").items():
        if group_id not in allowed_groups:
            raise ConfigurationError("Chat group override is not allowed: {}.".format(group_id))
        old = result.get(group_id, GroupOverride())
        merged = dict(old.chat)
        merged.update(_parse_chat_override(value, group_id))
        result[group_id] = GroupOverride(merged, old.tarot_spread_rate)
    for group_id, value in groups(tarot_file, "tarot").items():
        if group_id not in allowed_groups:
            raise ConfigurationError("Tarot group override is not allowed: {}.".format(group_id))
        if not isinstance(value, dict) or set(value) - {"spread_rate"}:
            raise ConfigurationError("Invalid tarot override for {}.".format(group_id))
        old = result.get(group_id, GroupOverride())
        rate = old.tarot_spread_rate
        if "spread_rate" in value:
            rate = _validate_percent(value["spread_rate"], "spread_rate", group_id)
        result[group_id] = GroupOverride(old.chat, rate)
    return result


def _parse_chat_override(value: object, group_id: str) -> Mapping[str, object]:
    """Validate one chat group's policy fields for JSON or TOML."""
    string_fields = {"bot_name", "sender_name"}
    percent_fields = {"trigger_rate", "similarity_rate"}
    list_fields = {"ignored_phrases", "banned_users", "always_reply_users"}
    bool_fields = {"enabled", "reply_to_mentions"}
    if not isinstance(value, dict) or set(value) - (
        string_fields | percent_fields | list_fields | bool_fields
    ):
        raise ConfigurationError("Invalid chat override for {}.".format(group_id))
    parsed: Dict[str, object] = {}
    for name, item in value.items():
        if name in string_fields:
            if not isinstance(item, str) or not item.strip():
                raise ConfigurationError("Invalid {} for group {}.".format(name, group_id))
            parsed[name] = item.strip()
        elif name in percent_fields:
            parsed[name] = _validate_percent(item, name, group_id)
        elif name in bool_fields:
            if not isinstance(item, bool):
                raise ConfigurationError("Invalid {} for group {}.".format(name, group_id))
            parsed[name] = item
        else:
            if not isinstance(item, list) or any(
                not isinstance(entry, str) or not entry.strip() for entry in item
            ):
                raise ConfigurationError("Invalid {} for group {}.".format(name, group_id))
            parsed[name] = frozenset(entry.strip() for entry in item)
    return parsed


def _validate_percent(value: object, name: str, group_id: str) -> int:
    """Check a JSON percentage without treating booleans as integers."""

    if type(value) is not int or value < 0 or value > 100:
        raise ConfigurationError("Invalid {} for group {}: expected 0-100.".format(name, group_id))
    return value


def _canonical_id(value: str, negative: bool) -> bool:
    """Validate Telegram identifiers without coercing ambiguous representations."""
    digits = value[1:] if negative and value.startswith("-") else value
    return (value.startswith("-") == negative and bool(digits) and digits.isascii()
            and digits.isdecimal() and not digits.startswith("0"))
