"""Application entry point and dependency assembly for Kisara."""

import importlib
import logging
import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Callable, Optional

from kisara.application.services.chat import ChatPolicy, ChatResponder
from kisara.application.services.daily_news import DailyNews
from kisara.application.services.export_video import VideoExport
from kisara.application.services.public import PublicServices
from kisara.application.services.setu import Setu
from kisara.application.services.tarot import TarotReader
from kisara.application.services.tgsetu import TgSetu
from kisara.bot.contracts import Attachment, MessageAdapter, MessageEvent, MessageHandler, OutgoingMessage
from kisara.bot.dispatcher import Dispatcher
from kisara.config import ConfigurationError, Settings
from kisara.config.setu import SetuConfig
from kisara.config.tgsetu import TgSetuConfig
from kisara.infrastructure.persistence.news_delivery import NewsDeliveryStore


_log = logging.getLogger("kisara")


def create_adapter(
    settings: Settings,
    handler: MessageHandler,
    daily_news_factory: Optional[Callable[[], OutgoingMessage]] = None,
    setu: Optional[Setu] = None,
    tgsetu: Optional[TgSetu] = None,
    native_authorizer: Optional[Callable[[MessageEvent, str], bool]] = None,
    command_authorizer: Optional[Callable[[MessageEvent, str], bool]] = None,
) -> MessageAdapter:
    """Load only the selected adapter and assemble it with the shared handler."""

    if settings.engine == "onebot":
        module = importlib.import_module("kisara.bot.adapters.onebot_v11")
        adapter_class = getattr(module, "OneBotV11Adapter")
        store = NewsDeliveryStore(settings.state_dir) if daily_news_factory else None
        return adapter_class(
            settings, handler, daily_news_factory=daily_news_factory,
            delivery_store=store,
            setu=setu,
            command_authorizer=command_authorizer,
            video_exporter=VideoExport(settings.export_video),
        )
    elif settings.engine == "telegram":
        module = importlib.import_module("kisara.bot.adapters.telegram")
        store_module = importlib.import_module("kisara.infrastructure.persistence.telegram_news")
        store = store_module.TelegramNewsStore(settings.state_dir) if daily_news_factory else None
        return module.TelegramAdapter(settings, handler, daily_news_factory, store,
                                      tgsetu=tgsetu, native_authorizer=native_authorizer)
    elif settings.engine == "official":
        module = importlib.import_module("kisara.bot.adapters.official")
        adapter_class = getattr(module, "OfficialAdapter")
    else:
        raise ConfigurationError("Unsupported engine: {}.".format(settings.engine))
    return adapter_class(settings, handler)


def main() -> int:
    """Validate settings, create the selected adapter, and run it."""

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    try:
        settings = Settings.from_environment()
        setu_config = SetuConfig.load(
            settings.config_root / "features/setu/config.toml"
        ) if settings.engine == "onebot" else SetuConfig.disabled()
        tgsetu_config = TgSetuConfig.load(
            settings.config_root / "features/tgsetu/config.toml"
        ) if settings.engine == "telegram" else TgSetuConfig.disabled()
        if tgsetu_config.enabled:
            if not tgsetu_config.allowed_users.issubset(settings.allowed_users):
                raise ConfigurationError("TgSetu users must be in KISARA_ALLOWED_USERS.")
            if not settings.telegram_local_mode:
                raise ConfigurationError("TgSetu requires TELEGRAM_LOCAL_MODE and a local Bot API endpoint.")
        if setu_config.enabled and not setu_config.allowed_users.issubset(settings.allowed_users):
            raise ConfigurationError("Setu users must be in KISARA_ALLOWED_USERS.")
    except ConfigurationError as error:
        _log.error("%s", error)
        return 2

    chat_responder = None
    if settings.chat_enabled and settings.engine != "telegram":
        chat_policy = ChatPolicy(
            bot_name=settings.chat_bot_name,
            sender_name=settings.chat_sender_name,
            library=settings.chat_library,
            trigger_rate=settings.chat_trigger_rate,
            similarity_rate=settings.chat_similarity_rate,
            ignored_phrases=settings.chat_ignored_phrases,
            banned_users=settings.chat_banned_users,
            always_reply_users=settings.chat_always_reply_users,
            reply_to_mentions=settings.chat_reply_to_mentions,
        )
        chat_responder = ChatResponder(
            chat_policy,
            {
                group_id: replace(chat_policy, **override.chat)
                for group_id, override in settings.group_overrides.items()
                if override.chat
            },
        )
    public_services = PublicServices(
        saucenao_key=settings.saucenao_key,
        music_api_url=settings.music_api_url,
        tianapi_key=settings.tianapi_key,
    )
    daily_news = DailyNews(
        cache_dir=Path(settings.news_cache_dir), cache_days=settings.news_cache_days,
        font_paths=settings.news_font_paths or None,
        provider=settings.news_provider, api_url=settings.news_api_url,
    ) if settings.news_enabled or settings.news_push_enabled else None
    tarot_reader = None
    if settings.tarot_enabled and settings.engine != "telegram":
        try:
            tarot_reader = TarotReader(
                settings.tarot_spread_rate,
                image_dir=settings.tarot_image_dir if settings.engine == "onebot" else None,
            )
        except ValueError as error:
            _log.error("Cannot load tarot images: %s", error)
            return 2
    dispatcher = Dispatcher(
        allowed_users=settings.allowed_users,
        groups_enabled=settings.groups_enabled,
        allowed_groups=settings.allowed_groups,
        chat_responder=chat_responder,
        tarot_reader=tarot_reader,
        tarot_group_rates={
            group_id: override.tarot_spread_rate
            for group_id, override in settings.group_overrides.items()
            if override.tarot_spread_rate is not None
        },
        public_services=public_services,
        daily_news=daily_news,
        admin_users=settings.admin_users,
        public_features={settings.engine: settings.public_features},
        feature_switches={
            "tgsetu": tgsetu_config.enabled,
            "export_video": settings.engine == "onebot" and settings.export_video.video_enabled,
            "ping": settings.ping_enabled, "help": settings.help_enabled,
            "music": settings.music_enabled, "news": settings.news_enabled,
            "news_push": settings.news_push_enabled and settings.engine in {"onebot", "telegram"},
        },
    )

    def daily_news_factory() -> OutgoingMessage:
        """Build a fresh brief only when the scheduled send is due."""

        result = daily_news.get()
        if settings.engine == "telegram":
            return OutgoingMessage(result.text, attachments=(
                Attachment("daily-news-{}.png".format(result.day.isoformat()), result.png_bytes()),
            ))
        return OutgoingMessage(result.text, (result.onebot_image(),))

    try:
        setu = (
            Setu(setu_config, settings.state_dir)
            if setu_config.enabled else None
        )
        native_options = {}
        if settings.engine == "onebot":
            native_options["command_authorizer"] = dispatcher.authorize_command
        if tgsetu_config.enabled:
            native_options = {
                "tgsetu": TgSetu(tgsetu_config, settings.state_dir, settings.instance_id, settings.allowed_users),
                "native_authorizer": dispatcher.authorize_native,
            }
        adapter = create_adapter(
            settings, dispatcher.dispatch_payload,
            daily_news_factory if dispatcher.router.eligible("news_push", settings.engine)
            and (settings.news_push_groups or settings.news_push_users) else None,
            setu, **native_options,
        )
    except ImportError as error:
        if settings.engine == "official":
            _log.error(
                "Official engine dependencies are missing; install .[official]: %s",
                error,
            )
        elif settings.engine == "telegram":
            _log.error("Telegram dependencies are missing; install .[telegram] on Python 3.10+")
        else:
            _log.error("OneBot engine dependencies are missing: %s", error)
        return 2
    except ConfigurationError as error:
        _log.error("%s", error)
        return 2
    except (OSError, sqlite3.Error) as error:
        _log.error("Cannot initialize bot state: %s", error)
        return 2

    _log.info("Starting Kisara with %s engine", settings.engine)
    try:
        adapter.start()
    except KeyboardInterrupt:
        _log.info("Stopping Kisara")
        return 130
    except Exception as error:
        if settings.engine == "telegram":
            _log.error("Telegram stopped unexpectedly (%s); verify credentials, network and single poller ownership",
                       type(error).__name__)
        else:
            _log.exception("Kisara stopped unexpectedly")
        return 1
    finally:
        adapter.close()
    return 0
