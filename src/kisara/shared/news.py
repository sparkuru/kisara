"""Shared settings for daily news providers."""

from urllib.parse import urlsplit


NEWS_PROVIDER_60S = "60s"
NEWS_PROVIDER_LYTODAY = "lylme"
NEWS_PROVIDERS = (NEWS_PROVIDER_60S, NEWS_PROVIDER_LYTODAY)
DEFAULT_NEWS_API_URL = "https://60s.viki.moe/v2/60s"


def valid_news_api_url(value: str) -> bool:
    """Accept an absolute endpoint safe to display as a source attribution."""

    if (
        not value or len(value) > 2048
        or any(char.isspace() or ord(char) < 32 or char in "\\?#" for char in value)
    ):
        return False
    try:
        parts = urlsplit(value)
        return bool(
            parts.scheme in {"http", "https"} and parts.hostname
            and parts.username is None and parts.password is None
            and not parts.query and not parts.fragment
            and (parts.port is None or 1 <= parts.port <= 65535)
        )
    except ValueError:
        return False
