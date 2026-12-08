# Daily news providers

## 1. Scope / trigger

This contract applies when changing news provider selection, upstream JSON, source attribution or current-day cache behavior. Manual commands and scheduled push must use the same selected service.

## 2. Signatures

- `Settings.news_provider: str = "60s"` and `Settings.news_api_url: str = "https://60s.viki.moe/v2/60s"`.
- `DailyNews(..., provider="60s", api_url=DEFAULT_NEWS_API_URL)` preserves earlier positional arguments; `get() -> DailyNewsResult` and `clear_cache() -> bool` remain the application boundaries.
- `DailyNewsResult(..., source_url=SOURCE_URL)` appends the attributed source without changing previous positional arguments.

## 3. Contracts

Read `provider` and `api_url` from the selected engine's `features/news/config.toml`. `provider` is `60s` or `lylme`; an API URL is absolute HTTP(S), has no credentials, query or fragment, and is at most 2048 characters. The 60s JSON response uses `code`, `data.date`, `data.news` and optional `data.tip`. Map it to the existing rendered `DailyPage` and display its source in both result text and image. A self-hosted endpoint may be configured; the upstream public instance has limited quota. The configured URL is visible to recipients, so operators must not put secrets in its path.

The current UTC+8 day's API result is cacheable. Yesterday's result has its actual date and the publication-delay warning in text and PNG, owns immutable bytes, and is never published as a current-day cache; each later request refetches. Older or future API dates are errors. LyToday retains its own exact 15-headline and warned-fallback contract in [configuration and storage](configuration-storage.md#daily-news-publication-delay-fallback).

LyToday keeps its original `<cache_dir>/YYYYMMDD.png` and temporary HTML. A 60s endpoint uses `<cache_dir>/60s/<sha256-of-endpoint>/YYYYMMDD.png`; provider and endpoint switches cannot reuse another source's image. Expiry pruning applies to the selected source. Current-day clearing preserves historical caches and delivery journals. No automatic provider failover occurs.

## 4. Validation and error matrix

| Condition | Outcome |
| --- | --- |
| Missing provider and API URL | Default to 60s public endpoint |
| Unknown provider, malformed URL or URL with secrets/query/fragment | Configuration error before startup |
| Current-day API response with 1–30 nonempty, bounded headlines | Render and cache with selected source |
| Yesterday's API response | Return dated warning and immutable uncached bytes; retry later |
| Older/future date, bad JSON structure, empty/oversized headlines or invalid saying | Remote service error; no cached PNG |
| Source or endpoint changes | Read only the newly selected cache |

## 5. Good / base / bad cases

Good: a self-hosted endpoint returns yesterday's date, then today's; two warned requests refetch, publication creates a separate cache, and old result bytes remain intact. Base: the default endpoint returns today's news and a second request reuses the same image. Bad: an old LyToday image satisfies the new API request or a previous-day API response is cached under today's date.

## 6. Tests required

`tests/unit/test_news_provider.py` exercises configuration for all engines, invalid settings and upstream responses, both source and endpoint switching, cache clearing isolation, source attribution, fallback date, repeated fetch and immutable bytes. Existing `test_daily_news.py` covers LyToday parsing, cache and warning regressions; `test_news_push.py` checks startup wiring and scheduled delivery. Use synthetic fixtures, not real news content, for repeatable automated tests.

## 7. Wrong vs correct

Wrong: switch only the HTTP URL while keeping the same unqualified image cache and fixed LyToday attribution. Correct: carry the selected source through validation, rendering and result text, and isolate its cached image from other providers and endpoints.
