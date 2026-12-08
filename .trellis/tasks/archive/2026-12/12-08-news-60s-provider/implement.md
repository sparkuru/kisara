# Implementation plan

1. Add shared provider defaults and validate the TOML provider and optional 60s endpoint; inject them into the existing shared news service.
2. Map bounded 60s JSON responses into the existing news rendering model, preserve provider attribution, handle publication delay, and isolate provider/endpoint caches.
3. Update OneBot and Telegram news configuration examples and operations guidance, including the different content and public API quota.
4. Preserve LyToday tests explicitly in legacy mode and add focused coverage for both modes, invalid inputs, caching, fallback, source attribution and service wiring.
5. Run focused news, configuration, scheduler and protocol tests through `./hako`, followed by the project-wide test gate when available; inspect the full diff and record actual results.

## Change boundary

Expected production files are the news service, shared news constants/validation, configuration allowlist and settings, bot assembly, configuration examples and relevant operational documentation. Existing delivery journals, scheduler policies, commands and live services are outside this change. The existing LyToday test suite is the regression proof for retaining the old implementation.
