"""Render, cache, and serve a configurable daily brief for /news.

/news, /brief, and legacy news aliases use the 60s JSON API by default. Its
daily headlines and saying are rendered into a PNG; the optional LyToday HTML
provider also supplies trend lists, historical items and an almanac. Each
provider's current-day images are cached separately, with the API endpoint
included in the cache identity. OneBot sends the image, the official adapter
replies with its date and source URL, and Telegram uploads a captioned PNG.
config/<engine>/features/news/config.toml
controls independent enabled/push_enabled switches (both default true),
provider, optional api_url, cache_days (default 7), cache_dir, and font_paths
(the first CJK-capable file is selected, with bundled fonts as fallback).
The local default is data/daily-news;
Compose sets /app/state/daily-news in its persistent kisara_state volume.
Expired dated images are pruned.

The manual cache-clearing alias (see bot/dispatcher.py), also routed as
/news-clear, removes today's selected-provider PNG and any LyToday HTML under the same lock
as generation. Authorized private messages and enabled, allowed groups can
use it without arguments. It replies with a cleared or empty result, without
fetching, rendering, or creating directories. The next /news request fetches
and renders again. Historical files and scheduled delivery records remain
unchanged; filesystem failures return a feature error rather than success.

The LyToday HTML cache is scoped to the current operating-system user and
prunes older pages on the next HTML read. A stale page date is rejected. A
current-day page with LyToday's unpublished-news notice and 15 valid headlines
returns yesterday's brief with the original warning in text and above the
PNG's headlines. The result keeps its own immutable PNG bytes in memory;
fallback HTML and PNG are never published as today's cache. Every later
fallback request refetches, and published news resumes normal dated caching.
Invalid or fallback cached HTML is discarded and fetched again. The API's
yesterday response also produces a dated, warned, uncached fallback. Failed
fetches are not cached. No database is used for source content.

Optional OneBot daily push uses push_groups (allowed groups with groups enabled)
and push_users (canonical positive decimal QQ strings in KISARA_ALLOWED_USERS).
Private push works with groups disabled. Both share push_time (default 10:30
China Standard Time). Missing push_users falls back to comma-separated
KISARA_NEWS_PUSH_USERS; explicit TOML, including [], wins. Empty target lists
disable scheduled push. The connected-session adapter loop creates one payload
per pending iteration and records confirmed sends in separate deliveries and
private_deliveries tables in KISARA_STATE_DIR/news_delivery.sqlite3 (Compose
/app/state on kisara_state). Existing group records remain valid. Both tables
retain 30 days of completion history. Generation failures and failed or unrecorded
sends retry after push_retry_seconds (default 60 seconds); a late connection
catches up today only, with no historical backfill. Explicit feature TOML wins
over ONEBOT_NEWS_PUSH_RETRY_SECONDS (or generic KISARA_NEWS_PUSH_RETRY_SECONDS).
The retry setting must be a positive integer and is independent of HTTP timeouts.
Disconnect cancels the loop; reconnect checks durable state before sending.
Successfully sending a labeled yesterday brief completes today's scheduled
delivery; it is not pushed again after publication. Manual /news can retrieve
the updated brief.
Unknown remote outcomes or failed local writes can still cause duplicates.
Private delivery depends on the logged-in QQ account being able to contact the
recipient. Ordinary /news requests do not need a scheduled subscription.

Telegram scheduling is owned by application/services/news_push.py and a separate
telegram_news.sqlite3 journal: claimed, confirmed, retry, rejected and uncertain.
Known generation/transient rejection failures use the same push_retry_seconds
setting (or TELEGRAM_NEWS_PUSH_RETRY_SECONDS), extended by longer retry-after;
unknown sends, cancelled claims and failed completion writes never
auto-replay. Restart converts unfinished claims to uncertain. Telegram targets
use allowed positive user and negative chat ID strings, in separate config/state
mounts; its manual and scheduled switches remain independent.
"""

import base64
import hashlib
import io
import os
import re
import stat
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from threading import Lock
from typing import Callable, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFont, UnidentifiedImageError
from PIL.PngImagePlugin import PngInfo

from kisara.infrastructure.integrations.http import HttpReader, RemoteServiceError
from kisara.shared.news import (
    DEFAULT_NEWS_API_URL, NEWS_PROVIDER_60S, NEWS_PROVIDER_LYTODAY,
    NEWS_PROVIDERS, valid_news_api_url,
)
from kisara.utils.files import atomic_write_bytes
from kisara.utils.pangu import pangu
from kisara.utils.text import wrap_text


SOURCE_URL = "https://60s.lylme.com/"
CHINA_TIME = timezone(timedelta(hours=8))
FONT_PATHS = (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
)
MAX_HOT_SECTIONS = 8
MAX_HOT_ITEMS = 10
MAX_HISTORY_ITEMS = 20
MAX_IMAGE_HEIGHT = 9_000
PNG_LAYOUT_VERSION = "lylme-centered-headings-v2"
UNPUBLISHED_NOTICE = "今天的简讯未更新，下面是昨天的简讯！"


@dataclass(frozen=True)
class DailyPage:
    """The dated page content selected for one readable news image."""

    headlines: Tuple[str, ...]
    hot_sections: Tuple[Tuple[str, Tuple[str, ...]], ...]
    history: Tuple[str, ...]
    calendar: Tuple[str, ...]
    quote: str
    news_title: str
    hot_title: str
    history_title: str
    calendar_title: str
    quote_title: str
    notice: str = ""
    source_url: str = SOURCE_URL


@dataclass(frozen=True)
class DailyNewsResult:
    """Keep a published cache path or immutable bytes for a warned fallback."""

    day: date
    image_path: Optional[Path]
    image_bytes: bytes = b""
    notice: str = ""
    source_url: str = SOURCE_URL

    @property
    def text(self) -> str:
        """Identify the source and distinguish a fallback page date from fresh news."""

        if self.notice:
            return "{}\nDaily news page for {}\nSource: {}".format(
                self.notice, self.day.isoformat(), self.source_url,
            )
        return "Daily news for {}\nSource: {}".format(self.day.isoformat(), self.source_url)

    def png_bytes(self) -> bytes:
        """Return platform-neutral PNG bytes, including immutable warned fallbacks."""

        content = self.image_bytes
        if self.image_path is not None:
            try:
                content = self.image_path.read_bytes()
            except OSError as error:
                raise RemoteServiceError("Cached daily news image is unavailable.") from error
        if not content:
            raise RemoteServiceError("Cached daily news image is unavailable.")
        return content

    def onebot_image(self) -> str:
        """Preserve the existing OneBot base64 representation."""

        return "base64://" + base64.b64encode(self.png_bytes()).decode("ascii")


class DailyNews:
    """Cache published news and refetch labeled fallback briefs."""

    def __init__(
        self,
        cache_dir: Path = Path("data/daily-news"),
        cache_days: int = 7,
        reader: Optional[HttpReader] = None,
        clock: Optional[Callable[[], datetime]] = None,
        renderer: Optional[Callable[[date, DailyPage], bytes]] = None,
        temp_dir: Optional[Path] = None,
        font_paths: Optional[Sequence[str]] = None,
        provider: str = NEWS_PROVIDER_60S,
        api_url: str = DEFAULT_NEWS_API_URL,
    ) -> None:
        """Configure cache retention and replaceable provider/render boundaries."""

        if cache_days < 1:
            raise ValueError("cache_days must be positive")
        if provider not in NEWS_PROVIDERS:
            raise ValueError("Unsupported daily news provider.")
        if not valid_news_api_url(api_url):
            raise ValueError("Invalid daily news API URL.")
        self._provider = provider
        self._source_url = api_url if provider == NEWS_PROVIDER_60S else SOURCE_URL
        self._cache_dir = Path(cache_dir)
        if provider == NEWS_PROVIDER_60S:
            endpoint_hash = hashlib.sha256(api_url.encode("utf-8")).hexdigest()
            self._cache_dir = self._cache_dir / NEWS_PROVIDER_60S / endpoint_hash
        self._cache_days = cache_days
        self._reader = reader or HttpReader()
        self._clock = clock or (lambda: datetime.now(CHINA_TIME))
        selected_fonts = (
            tuple(font_paths) + FONT_PATHS if font_paths is not None else FONT_PATHS
        )
        self._renderer = renderer or (
            lambda day, page: render_news_image(day, page, selected_fonts)
        )
        self._temp_dir = temp_dir or Path(tempfile.gettempdir()) / (
            "kisara-daily-news-{}".format(os.getuid())
        )
        self._lock = Lock()

    def get(self) -> DailyNewsResult:
        """Cache published news and return warned fallback images without disk reuse."""

        today = self._clock().astimezone(CHINA_TIME).date()
        path = self._cache_dir / "{}.png".format(today.strftime("%Y%m%d"))
        with self._lock:
            try:
                self._cache_dir.mkdir(parents=True, exist_ok=True)
                self._prune(today)
                if _valid_png(path):
                    return DailyNewsResult(today, path, source_url=self._source_url)
                if self._provider == NEWS_PROVIDER_60S:
                    published, page = _api_page(
                        self._reader.get_json(self._source_url), today, self._source_url,
                    )
                else:
                    published, page = today, self._load_page(today)
                image = self._renderer(published, page)
                if not _valid_png_bytes(image):
                    raise RemoteServiceError("Daily news renderer returned an invalid PNG.")
                if page.notice:
                    return DailyNewsResult(published, None, bytes(image), page.notice, self._source_url)
                atomic_write_bytes(path, image)
            except OSError as error:
                raise RemoteServiceError("Daily news cache is unavailable.") from error
        return DailyNewsResult(today, path, source_url=self._source_url)

    def clear_cache(self) -> bool:
        """Remove today's selected-provider cache without fetching or rendering."""

        with self._lock:
            today = self._clock().astimezone(CHINA_TIME).strftime("%Y%m%d")
            removed = False
            paths = [self._cache_dir / "{}.png".format(today)]
            if self._provider == NEWS_PROVIDER_LYTODAY:
                try:
                    self._validate_temp_dir()
                except FileNotFoundError:
                    pass
                except OSError as error:
                    raise RemoteServiceError("Daily news cache could not be cleared.") from error
                paths.append(self._temp_dir / "{}.html".format(today))
            for path in paths:
                try:
                    path.unlink()
                except FileNotFoundError:
                    continue
                except OSError as error:
                    raise RemoteServiceError("Daily news cache could not be cleared.") from error
                removed = True
            return removed

    def _validate_temp_dir(self) -> None:
        """Reject temporary directories with unsafe ownership, mode, or links."""

        info = self._temp_dir.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077):
            raise RemoteServiceError("Daily news temporary cache is unsafe.")

    def _load_page(self, today: date) -> DailyPage:
        """Reuse validated HTML on disk before fetching the source page."""

        self._temp_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._validate_temp_dir()
        for old in self._temp_dir.glob("*.html"):
            if re.fullmatch(r"\d{8}\.html", old.name) and old.stem != today.strftime("%Y%m%d"):
                old.unlink()
        path = self._temp_dir / "{}.html".format(today.strftime("%Y%m%d"))
        if path.is_file():
            try:
                if path.stat().st_size <= 2_000_000:
                    cached = _page_for_today(path.read_text(encoding="utf-8"), today)
                    if not cached.notice:
                        return cached
            except (RemoteServiceError, UnicodeError):
                pass
            path.unlink()
        html = self._reader.get_text(SOURCE_URL)
        page = _page_for_today(html, today)
        if not page.notice:
            atomic_write_bytes(path, html.encode("utf-8"))
        return page

    def _prune(self, today: date) -> None:
        """Delete only expired images with the cache's dated filename format."""

        first_kept = today - timedelta(days=self._cache_days - 1)
        for path in self._cache_dir.glob("*.png"):
            if not re.fullmatch(r"\d{8}\.png", path.name):
                continue
            try:
                day = datetime.strptime(path.stem, "%Y%m%d").date()
            except ValueError:
                continue
            if day < first_kept:
                path.unlink()


class _DailyPageParser(HTMLParser):
    """Extract visible text from the dated LyToday page sections."""

    def __init__(self) -> None:
        """Initialize the source fields in their display order."""

        super().__init__(convert_charrefs=True)
        self.year = ""
        self.month_day = ""
        self.headlines: List[str] = []
        self.hot_sections: List[Tuple[str, List[str]]] = []
        self.history: List[str] = []
        self.calendar: List[str] = []
        self.quote = ""
        self.titles = {}
        self._in_header = False
        self._section = ""
        self._in_list = ""
        self._capture = ""
        self._parts: List[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        """Capture source headings, list items, calendar fields, and the quote."""

        if tag == "header":
            self._in_header = True
        elif self._in_header and tag == "p" and not self.year:
            self._start_capture("year")
        elif self._in_header and tag == "h2":
            self._start_capture("date")
        elif tag == "h1" and not self._in_header:
            self._start_capture("heading")
        elif tag == "h2" and self._section == "hot":
            self._start_capture("hot_heading")
        elif tag == "ul" and self._section in {"news", "history"}:
            self._in_list = self._section
        elif tag == "li" and self._in_list:
            self._start_capture("item")
        elif tag == "td" and self._section == "hot":
            classes = dict(attrs).get("class", "").split()
            if "hot" in classes and "h2" in classes and self.hot_sections:
                self._start_capture("hot_item")
        elif tag == "div" and self._section == "calendar":
            attributes = dict(attrs)
            if attributes.get("id") in {
                "md", "ymd", "yi", "ji", "jshen", "xshen",
            } or set(attributes.get("class", "").split()) & {
                "nayin", "chongsha", "pengzu", "xishen", "fushen", "caishen",
            }:
                self._start_capture("calendar_item")
        elif tag == "p" and self._section == "quote" and not self.quote:
            self._start_capture("quote")

    def handle_data(self, data: str) -> None:
        """Preserve text inside linked items and nested spans."""

        if self._capture:
            self._parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        """Finalize the selected field when its outer element closes."""

        targets = {
            "year": "p", "date": "h2", "heading": "h1", "hot_heading": "h2",
            "item": "li", "hot_item": "td", "calendar_item": "div", "quote": "p",
        }
        if self._capture == "calendar_item" and tag in {"b", "i"}:
            self._parts.append(" ")
        if self._capture and tag == targets[self._capture]:
            value = " ".join("".join(self._parts).split())
            if self._capture == "year":
                self.year = value
            elif self._capture == "date":
                self.month_day = value
            elif self._capture == "heading":
                heading = re.search(r"「([^」]+)」", value)
                names = {
                    "60秒读懂世界": "news", "实时热搜": "hot",
                    "历史上的今天": "history", "今日黄历": "calendar",
                    "每日一语": "quote",
                }
                self._section = names.get(heading.group(1), "") if heading else ""
                if self._section:
                    self.titles[self._section] = heading.group(1)
            elif self._capture == "hot_heading":
                heading = re.search(r"「([^」]+)」", value)
                if heading and len(self.hot_sections) < MAX_HOT_SECTIONS:
                    self.hot_sections.append((heading.group(1), []))
            elif self._capture == "item":
                if self._in_list == "news":
                    self.headlines.append(value)
                elif self._in_list == "history" and len(self.history) < MAX_HISTORY_ITEMS:
                    self.history.append(value)
            elif self._capture == "hot_item":
                items = self.hot_sections[-1][1]
                if value and len(items) < MAX_HOT_ITEMS:
                    items.append(value)
            elif self._capture == "calendar_item" and value:
                self.calendar.append(value)
            elif self._capture == "quote":
                self.quote = value
            self._capture = ""
            self._parts = []
        if tag == "ul" and self._in_list:
            self._in_list = ""
        elif tag == "header":
            self._in_header = False

    def _start_capture(self, name: str) -> None:
        """Start collecting the text of one relevant element."""

        self._capture = name
        self._parts = []


def _api_page(payload: object, today: date, source_url: str) -> Tuple[date, DailyPage]:
    """Validate the API's dated news and map it into the shared rendering model."""

    if not isinstance(payload, dict) or payload.get("code") != 200:
        raise RemoteServiceError("Daily news API returned an invalid response.")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise RemoteServiceError("Daily news API returned an invalid response.")
    raw_date = data.get("date")
    if not isinstance(raw_date, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_date):
        raise RemoteServiceError("Daily news API returned an invalid date.")
    try:
        published = datetime.strptime(raw_date, "%Y-%m-%d").date()
    except ValueError as error:
        raise RemoteServiceError("Daily news API returned an invalid date.") from error
    if published not in (today, today - timedelta(days=1)):
        raise RemoteServiceError("Today's daily news is not yet available.")
    headlines = data.get("news")
    if not isinstance(headlines, list) or not 1 <= len(headlines) <= 30 or any(
        not isinstance(item, str) or not item.strip() or len(item.strip()) > 300
        for item in headlines
    ):
        raise RemoteServiceError("Daily news API returned invalid headlines.")
    quote = data.get("tip", "")
    if not isinstance(quote, str) or len(quote) > 500:
        raise RemoteServiceError("Daily news API returned an invalid saying.")
    return published, DailyPage(
        headlines=tuple("{}、{}".format(index, item.strip()) for index, item in enumerate(headlines, 1)),
        hot_sections=(), history=(), calendar=(), quote=quote.strip(),
        news_title="60秒读懂世界", hot_title="实时热搜", history_title="历史上的今天",
        calendar_title="今日黄历", quote_title="每日一语",
        notice=UNPUBLISHED_NOTICE if published != today else "", source_url=source_url,
    )


def _page_for_today(html: str, today: date) -> DailyPage:
    """Validate today's page and separate a known warning from fallback headlines."""

    parser = _DailyPageParser()
    parser.feed(html)
    match = re.fullmatch(r"(\d{1,2})月(\d{1,2})日", parser.month_day)
    if not re.fullmatch(r"\d{4}", parser.year) or match is None:
        raise RemoteServiceError("Daily news page omitted its date.")
    try:
        published = date(int(parser.year), int(match.group(1)), int(match.group(2)))
    except ValueError as error:
        raise RemoteServiceError("Daily news page returned an invalid date.") from error
    if published != today:
        raise RemoteServiceError("Today's daily news is not yet available.")
    notice_count = parser.headlines.count(UNPUBLISHED_NOTICE)
    headlines = [item for item in parser.headlines if item != UNPUBLISHED_NOTICE]
    if notice_count > 1 or len(headlines) != 15 or any(
        not item or len(item) > 300 for item in headlines
    ):
        raise RemoteServiceError("Daily news page returned invalid headlines.")
    return DailyPage(
        headlines=tuple(headlines),
        hot_sections=tuple(
            (name[:80], tuple(item[:300] for item in items))
            for name, items in parser.hot_sections if items
        ),
        history=tuple(item[:300] for item in parser.history if item),
        calendar=tuple(item[:300] for item in parser.calendar if item),
        quote=parser.quote[:500],
        news_title=parser.titles.get("news", "60秒读懂世界"),
        hot_title=parser.titles.get("hot", "实时热搜"),
        history_title=parser.titles.get("history", "历史上的今天"),
        calendar_title=parser.titles.get("calendar", "今日黄历"),
        quote_title=parser.titles.get("quote", "每日一语"),
        notice=UNPUBLISHED_NOTICE if notice_count else "",
    )


def _valid_png(path: Path) -> bool:
    """Reuse only a complete image generated with the current page layout."""

    try:
        with Image.open(path) as image:
            current_layout = image.info.get("kisara_layout") == PNG_LAYOUT_VERSION
            image.verify()
            return image.format == "PNG" and current_layout
    except (FileNotFoundError, OSError, UnidentifiedImageError):
        return False


def _valid_png_bytes(content: bytes) -> bool:
    """Check rendered output before replacing the cache entry."""

    try:
        with Image.open(io.BytesIO(content)) as image:
            current_layout = image.info.get("kisara_layout") == PNG_LAYOUT_VERSION
            image.verify()
            return image.format == "PNG" and current_layout
    except (OSError, UnidentifiedImageError):
        return False


def render_news_image(
    day: date, page: DailyPage, font_paths: Sequence[str] = FONT_PATHS,
) -> bytes:
    """Draw the source page's sections in one dated, attributed PNG."""

    font_path = None
    for path in font_paths:
        try:
            candidate = ImageFont.truetype(path, 20)
        except OSError:
            continue
        if not _font_has_cjk(candidate):
            continue
        font_path = path
        break
    if font_path is None:
        raise RemoteServiceError("No CJK-capable daily news font is available.")
    title_font = ImageFont.truetype(font_path, 44)
    metadata_font = ImageFont.truetype(font_path, 20)
    section_font = ImageFont.truetype(font_path, 34)
    group_font = ImageFont.truetype(font_path, 27)
    body_font = ImageFont.truetype(font_path, 23)
    compact_font = ImageFont.truetype(font_path, 21)
    width = 960
    measure = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    rows: List[Tuple[str, ImageFont.FreeTypeFont, str, int, int, bool]] = []

    def add(text: str, font: ImageFont.FreeTypeFont, color: str,
            indent: int, line_height: int, gap: int,
            centered: bool = False) -> None:
        """Wrap one source entry and reserve its drawing height."""

        formatted = pangu(text)
        max_width = width - 104 if centered else width - indent - 52
        for line in wrap_text(
            formatted, max_width,
            lambda candidate: measure.textlength(candidate, font=font),
        ):
            rows.append((line, font, color, indent, line_height, centered))
        rows.append(("", font, color, indent, gap, centered))

    def section(title: str) -> None:
        """Add a visible break before a source section."""

        rows.append(("", section_font, "", 52, 15, True))
        add("「{}」".format(title), section_font, "#23456b", 52, 45, 12, True)

    if page.notice:
        add(page.notice, section_font, "#a12b1f", 52, 45, 18, True)
    section(page.news_title)
    for item in page.headlines:
        add(item, body_font, "#202938", 52, 35, 12)
    if page.hot_sections:
        section(page.hot_title)
        for name, items in page.hot_sections:
            add(name, group_font, "#315e89", 52, 39, 7, True)
            for index, item in enumerate(items, 1):
                add("{}. {}".format(index, item), compact_font, "#263746", 66, 31, 5)
            rows.append(("", compact_font, "", 52, 8, False))
    if page.history:
        section(page.history_title)
        for item in page.history:
            add(item, compact_font, "#263746", 52, 31, 5)
    if page.calendar:
        section(page.calendar_title)
        for item in page.calendar:
            add(item, compact_font, "#263746", 52, 31, 5)
    if page.quote:
        section(page.quote_title)
        add(page.quote, body_font, "#202938", 52, 36, 8)

    height = 216 + sum(row[4] for row in rows) + 52
    if height > MAX_IMAGE_HEIGHT:
        raise RemoteServiceError("Daily news page is too long to render safely.")
    image = Image.new("RGB", (width, height), "#f5f6f8")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((24, 24, width - 24, height - 24), radius=24, fill="white")
    draw.rounded_rectangle((24, 24, width - 24, 184), radius=24, fill="#23456b")
    draw.rectangle((24, 148, width - 24, 184), fill="#23456b")
    title = "60s Daily News"
    title_x = (width - draw.textlength(title, font=title_font)) / 2
    draw.text((title_x, 49), title, font=title_font, fill="white")
    source_label = "© Source: " + page.source_url
    weekday_label = "{} / 星期{}".format(
        day.isoformat(), "一二三四五六日"[day.weekday()],
    )
    if page.notice:
        weekday_label = "Page: " + weekday_label
    date_x = width - 52 - draw.textlength(weekday_label, font=metadata_font)
    available_source_width = date_x - 68
    if draw.textlength(source_label, font=metadata_font) > available_source_width:
        first, last = 0, len(source_label)
        while first < last:
            middle = (first + last + 1) // 2
            if draw.textlength(source_label[:middle] + "…", font=metadata_font) <= available_source_width:
                first = middle
            else:
                last = middle - 1
        source_label = source_label[:first] + "…"
    draw.text((52, 134), source_label, font=metadata_font, fill="#dce8f5")
    draw.text((date_x, 134), weekday_label, font=metadata_font, fill="#dce8f5")
    y = 216
    for line, font, color, indent, step, centered in rows:
        if line:
            x = (width - draw.textlength(line, font=font)) / 2 if centered else indent
            draw.text((x, y), line, font=font, fill=color)
        y += step
    output = io.BytesIO()
    metadata = PngInfo()
    metadata.add_text("kisara_layout", PNG_LAYOUT_VERSION)
    image.save(output, format="PNG", optimize=True, pnginfo=metadata)
    return output.getvalue()


def _font_has_cjk(font: ImageFont.FreeTypeFont) -> bool:
    """Skip a font if common Han characters render as its missing-glyph box."""

    missing = font.getmask("\u0378")
    signature = (missing.size, bytes(missing))
    return all(
        (mask.size, bytes(mask)) != signature
        for mask in (font.getmask("中"), font.getmask("闻"))
    )
