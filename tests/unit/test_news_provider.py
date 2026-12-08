"""Exercise daily-news source selection, freshness, attribution and isolation."""

import io
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from kisara.application.services import daily_news
from kisara.application.services.daily_news import DailyNews, DailyPage, PNG_LAYOUT_VERSION, SOURCE_URL
from kisara.config import ConfigurationError, Settings
from kisara.infrastructure.integrations.http import RemoteServiceError
from kisara.shared.news import DEFAULT_NEWS_API_URL


TODAY = date(2026, 9, 24)
NOW = datetime(2026, 9, 24, 8, tzinfo=timezone(timedelta(hours=8)))


def _response(day: str = "2026-09-24") -> dict:
    """Build a synthetic response with the documented 60s fields."""

    return {"code": 200, "data": {
        "date": day, "news": ["First headline", "Second headline"], "tip": "A saying",
    }}


def _legacy_html() -> str:
    """Provide the previous source's required 15 headlines."""

    headlines = "".join("<li>{}、Headline</li>".format(index) for index in range(1, 16))
    return '<header><p>2026</p><h2>9月24日</h2></header><h1>「60秒读懂世界」</h1><ul>{}</ul>'.format(headlines)


def _png(color: str = "white") -> bytes:
    """Create a small valid image with the current renderer's cache marker."""

    output = io.BytesIO()
    metadata = PngInfo()
    metadata.add_text("kisara_layout", PNG_LAYOUT_VERSION)
    Image.new("RGB", (2, 2), color).save(output, format="PNG", pnginfo=metadata)
    return output.getvalue()


class FakeReader:
    """Track each selected provider without contacting the network."""

    def __init__(self, response: object = None) -> None:
        self.response = _response() if response is None else response
        self.json_calls = []
        self.html_calls = []

    def get_json(self, url: str) -> object:
        self.json_calls.append(url)
        return self.response

    def get_text(self, url: str) -> str:
        self.html_calls.append(url)
        return _legacy_html()


def _service(tmp_path: Path, reader: FakeReader, **options: Any) -> DailyNews:
    """Construct a service with isolated storage and a deterministic clock."""

    return DailyNews(
        cache_dir=tmp_path / "cache", temp_dir=tmp_path / "html", reader=reader,
        clock=lambda: NOW, renderer=lambda day, page: _png(), **options,
    )


def test_default_provider_fetches_and_caches_attributed_api_news(tmp_path: Path) -> None:
    """The default data source serves its actual headlines once per day."""

    reader = FakeReader()
    rendered = []

    def render(day: date, page: DailyPage) -> bytes:
        rendered.append((day, page))
        return _png()

    service = DailyNews(
        cache_dir=tmp_path / "cache", temp_dir=tmp_path / "html", reader=reader,
        clock=lambda: NOW, renderer=render,
    )
    first = service.get()
    second = service.get()

    assert reader.json_calls == [DEFAULT_NEWS_API_URL]
    assert not reader.html_calls
    assert first.image_path == second.image_path and first.png_bytes() == _png()
    assert first.day == TODAY and DEFAULT_NEWS_API_URL in first.text
    assert second.source_url == DEFAULT_NEWS_API_URL and DEFAULT_NEWS_API_URL in second.text
    assert rendered[0][0] == TODAY
    page = rendered[0][1]
    assert page.headlines == ("1、First headline", "2、Second headline")
    assert page.quote == "A saying" and page.source_url == DEFAULT_NEWS_API_URL
    assert not page.hot_sections and not page.history and not page.calendar
    assert not (tmp_path / "cache" / "20260924.png").exists()


def test_provider_and_endpoint_caches_are_isolated_and_clear_only_selected(
    tmp_path: Path,
) -> None:
    """Switching source must not return or delete a different source's image."""

    reader = FakeReader()
    legacy = _service(tmp_path, reader, provider="lylme")
    first_api = _service(tmp_path, reader)
    second_api = _service(tmp_path, reader, api_url="http://news:4399/v2/60s")
    old = legacy.get()
    first = first_api.get()
    second = second_api.get()

    assert len({old.image_path, first.image_path, second.image_path}) == 3
    assert SOURCE_URL in old.text and "http://news:4399/v2/60s" in second.text
    assert first_api.get().image_path == first.image_path
    assert legacy.get().image_path == old.image_path
    assert reader.json_calls == [DEFAULT_NEWS_API_URL, "http://news:4399/v2/60s"]
    assert reader.html_calls == [SOURCE_URL]

    older = second.image_path.parent / "20260923.png"
    older.write_bytes(_png())
    assert second_api.clear_cache()
    assert not second_api.clear_cache()
    assert older.is_file() and old.image_path.is_file() and first.image_path.is_file()
    assert second_api.get().image_path == second.image_path
    assert reader.json_calls.count("http://news:4399/v2/60s") == 2


def test_yesterday_api_result_is_warned_uncached_and_retries(tmp_path: Path) -> None:
    """A previous-day brief never masquerades as today's cached news."""

    reader = FakeReader(_response("2026-09-23"))
    rendered = []

    def render(day: date, page: DailyPage) -> bytes:
        rendered.append(day)
        return _png(("red", "blue", "white")[len(rendered) - 1])

    service = DailyNews(
        cache_dir=tmp_path / "cache", temp_dir=tmp_path / "html", reader=reader,
        clock=lambda: NOW, renderer=render,
    )
    first = service.get()
    second = service.get()

    assert first.day == date(2026, 9, 23)
    assert first.image_path is None and second.image_path is None
    assert daily_news.UNPUBLISHED_NOTICE in first.text and "2026-09-23" in first.text
    assert DEFAULT_NEWS_API_URL in first.text and first.png_bytes() == _png("red")
    assert second.png_bytes() == _png("blue") and rendered == [date(2026, 9, 23)] * 2
    assert len(reader.json_calls) == 2
    assert not list((tmp_path / "cache").rglob("*.png"))
    assert not service.clear_cache()

    reader.response = _response()
    published = service.get()
    assert published.day == TODAY and published.image_path.is_file() and not published.notice
    assert service.get().image_path == published.image_path
    assert len(reader.json_calls) == 3 and first.png_bytes() == _png("red")
    assert rendered[-1] == TODAY and published.png_bytes() == _png("white")


@pytest.mark.parametrize("response", [
    [], {}, {"code": 500, "data": {}}, {"code": 200, "data": []},
    {"code": 200, "data": {"date": "invalid", "news": ["ok"]}},
    {"code": 200, "data": {"date": "2026-02-30", "news": ["ok"]}},
    {"code": 200, "data": {"date": "2026-09-22", "news": ["ok"]}},
    {"code": 200, "data": {"date": "2026-09-25", "news": ["ok"]}},
    {"code": 200, "data": {"date": "2026-09-24", "news": []}},
    {"code": 200, "data": {"date": "2026-09-24", "news": [""]}},
    {"code": 200, "data": {"date": "2026-09-24", "news": [42]}},
    {"code": 200, "data": {"date": "2026-09-24", "news": ["x" * 301]}},
    {"code": 200, "data": {"date": "2026-09-24", "news": ["ok"] * 31}},
    {"code": 200, "data": {"date": "2026-09-24", "news": ["ok"], "tip": []}},
    {"code": 200, "data": {"date": "2026-09-24", "news": ["ok"], "tip": "x" * 501}},
])
def test_invalid_api_data_never_populates_the_cache(tmp_path: Path, response: object) -> None:
    """Bad upstream data stays an error and is requested again later."""

    reader = FakeReader(response)
    service = _service(tmp_path, reader)
    for _ in range(2):
        with pytest.raises(RemoteServiceError):
            service.get()
    assert len(reader.json_calls) == 2
    assert not list((tmp_path / "cache").rglob("*.png"))


def test_api_source_and_warning_are_drawn_on_the_real_image(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Image attribution and publication warnings accompany the API content."""

    font = daily_news.ImageFont.load_default()
    monkeypatch.setattr(daily_news.ImageFont, "truetype", lambda path, size: font)
    monkeypatch.setattr(daily_news, "_font_has_cjk", lambda candidate: True)
    drawn = []
    original = daily_news.ImageDraw.ImageDraw.text

    def draw(drawer: Any, xy: tuple, text: str, **kwargs: Any) -> None:
        drawn.append((xy, text))
        original(drawer, xy, text, **kwargs)

    monkeypatch.setattr(daily_news.ImageDraw.ImageDraw, "text", draw)
    day, page = daily_news._api_page(_response("2026-09-23"), TODAY, DEFAULT_NEWS_API_URL)
    image = daily_news.render_news_image(day, page)

    assert any(DEFAULT_NEWS_API_URL in text for _, text in drawn)
    assert next(xy[1] for xy, text in drawn if text == page.notice) < next(
        xy[1] for xy, text in drawn if text == page.headlines[0]
    )
    with Image.open(io.BytesIO(image)) as result:
        assert result.format == "PNG"


def test_long_endpoint_attribution_does_not_overlap_the_date(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A long self-hosted endpoint leaves the rendered date readable."""

    font = daily_news.ImageFont.load_default()
    monkeypatch.setattr(daily_news.ImageFont, "truetype", lambda path, size: font)
    monkeypatch.setattr(daily_news, "_font_has_cjk", lambda candidate: True)
    drawn = []
    original = daily_news.ImageDraw.ImageDraw.text

    def draw(drawer: Any, xy: tuple, text: str, **kwargs: Any) -> None:
        drawn.append((xy, text))
        original(drawer, xy, text, **kwargs)

    monkeypatch.setattr(daily_news.ImageDraw.ImageDraw, "text", draw)
    day, page = daily_news._api_page(_response(), TODAY, "https://news.example/" + "a" * 1000)
    daily_news.render_news_image(day, page)

    source_xy, source = next(item for item in drawn if item[1].startswith("© Source:"))
    date_xy, _ = next(item for item in drawn if item[1].startswith("2026-09-24 /"))
    measure = daily_news.ImageDraw.Draw(Image.new("RGB", (1, 1)))
    assert source.endswith("…")
    assert source_xy[0] + measure.textlength(source, font=font) + 16 <= date_xy[0]


@pytest.mark.parametrize("engine", ["onebot", "telegram", "official"])
def test_provider_config_is_engine_specific(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, engine: str,
) -> None:
    """Every engine defaults to 60s and reads its own explicit provider."""

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("KISARA_ENGINE", engine)
    monkeypatch.setenv("ONEBOT_ACCESS_TOKEN", "test")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:test")
    monkeypatch.setenv("OFFICIAL_APP_ID", "test")
    monkeypatch.setenv("OFFICIAL_APP_SECRET", "test")
    defaults = Settings.from_environment()
    assert defaults.news_provider == "60s" and defaults.news_api_url == DEFAULT_NEWS_API_URL
    path = tmp_path / "config" / engine / "features" / "news" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_text('provider = "lylme"\napi_url = "http://news:4399/v2/60s"\n')
    selected = Settings.from_environment()
    assert selected.news_provider == "lylme"
    assert selected.news_api_url == "http://news:4399/v2/60s"


@pytest.mark.parametrize("config", [
    'provider = "unknown"', 'provider = ""', "provider = 3",
    'api_url = ""', 'api_url = "ftp://news/v2/60s"',
    'api_url = "https://user:secret@news/v2/60s"',
    'api_url = "https://news/v2/60s?token=secret"',
    'api_url = "https://news/v2/60s#fragment"',
    'api_url = "https://news/v2/60s?"',
    'api_url = "https://news/v2/60s#"',
    'api_url = "http://news:99999/v2/60s"',
    'api_url = "https://news/' + "a" * 2048 + '"',
])
def test_invalid_provider_configuration_fails_at_startup(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, config: str,
) -> None:
    """Reject invalid or secret-bearing source configuration before use."""

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("KISARA_ENGINE", "onebot")
    monkeypatch.setenv("ONEBOT_ACCESS_TOKEN", "test")
    path = tmp_path / "config/onebot/features/news/config.toml"
    path.parent.mkdir(parents=True)
    path.write_text(config)
    with pytest.raises(ConfigurationError, match="news\\.(provider|api_url)"):
        Settings.from_environment()
