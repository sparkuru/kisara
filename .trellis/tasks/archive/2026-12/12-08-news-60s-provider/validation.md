# Validation

## Automated checks

- Full suite: `./kisara.sh test -q` — 1,372 passed, 7 skipped, 3 python-telegram-bot deprecation warnings in 829.75 seconds. This run started before the final URL-delimiter/length validation and long-source-label fitting changes; the final-source focused suites below cover those changes.
- Final-source focused cross-layer suite: `./hako python -m pytest tests/unit/test_news_provider.py tests/unit/test_daily_news.py tests/unit/test_news_push.py tests/unit/test_news_retry_settings.py tests/unit/test_news_delivery.py tests/unit/test_settings.py tests/unit/test_telegram_settings.py tests/unit/test_telegram_news.py tests/unit/test_telegram_adapter.py tests/integration/test_telegram_protocol.py tests/integration/test_onebot_protocol.py -q` — 479 passed, 3 existing python-telegram-bot deprecation warnings.
- Final-source news/provider suite, including additional response-size and URL-length boundaries: `./hako python -m pytest tests/unit/test_news_provider.py tests/unit/test_daily_news.py -q` — 92 passed.
- Initial broader news/config/push suite — 197 passed before the final source-attribution hardening and additional tests.
- `git diff --check` and `task.py validate` passed; Trellis reports that its existing large configuration/storage spec will be truncated during injection, so the focused news provider contract is also registered separately in both manifests.

## Upstream smoke check

On 2026-12-08, the documented public endpoint returned status 200, a 2026-12-08 date and 15 headlines. A second read-only request through `DailyNews.get()` rendered a 343,931-byte PNG with a temporary CJK font and temporary cache inside an isolated hako container. No bot service, account, or production cache was used.

## Human review classification

`human-optional`: automated checks and the public endpoint/render smoke cover the implemented boundary. Real QQ/Telegram account delivery and continued upstream availability are not established by those checks. At the initial review no live bot message or deployment had been requested. The upstream public endpoint has limited request quota; operators may configure a self-hosted endpoint.

On 2026-12-08 the user subsequently authorized the work commit, deployment and restart of the running bot, and archival of this task. That request did not resume the separate paused Telegram work or request a live message.

## Deployment verification

- Work commit: `241f02d8bddb47edcdfd17dc0f4e0cd87339edd9` (`feat(news): add configurable 60s provider`).
- Built the existing OneBot preview image and recreated its Kisara application container through `./kisara.sh preview build onebot` and `./kisara.sh preview start onebot`. The preview readiness check reported ready and the OneBot WebSocket connected. Stopping the attached log viewer left the containers running.
- `./kisara.sh ps onebot` showed the new Kisara container running; NapCat retained its pre-existing five-day uptime. Telegram was not restarted.
- An isolated temporary-cache check inside the deployed application container loaded the actual selected engine configuration: `onebot`, provider `60s`. It fetched the current 2026-12-08 brief and generated a 317,912-byte PNG without a fallback warning. No QQ message was sent, and no production news cache was written by the check.
- This task was completed directly on `keiyaku-no-kisu` and was never PR-backed. Its recorded branch equals its base branch, so archival uses the documented `--skip-branch-validation` exception without inventing a branch or PR history.
