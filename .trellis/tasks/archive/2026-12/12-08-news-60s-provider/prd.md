# News 60s provider and configuration switch

## Goal

Use the 60s API as the default source for daily news while allowing each engine to select the existing LyToday source through its news configuration.

## Background

The existing service renders LyToday HTML as a PNG for OneBot and Telegram and returns source text for the official adapter. Manual requests and scheduled deliveries use the same service. LyToday also includes trends, history and an almanac; the 60s daily endpoint provides news and a daily saying instead. The official 60s public instance has a limited request quota, so a self-hosted endpoint must be selectable.

## Requirements

- Add the 60s daily JSON endpoint as the default source and retain the existing LyToday mode selectable in `config/<engine>/features/news/config.toml`.
- Allow configuration of the 60s endpoint for self-hosted installations. Validate source selection and endpoint values at startup.
- Use the selected source for manual news and scheduled push across all engines. Attribute both result text and rendered image correctly.
- Keep provider caches independent, preserve current LyToday publication-delay behavior, and clearly identify yesterday's 60s brief without persisting it as today's news.
- Preserve current commands, access rules, cache clearing, scheduled delivery semantics, font handling and delivery-state records.
- Document provider differences, configuration, public-instance limitations and restart/cache behavior in the existing configuration examples or operations documentation.

## Acceptance Criteria

- [x] With no new configuration, news requests and scheduled generation select 60s; explicit `lylme` configuration uses the existing HTML source.
- [x] The configured 60s endpoint is used, including a self-hosted URL; invalid provider and endpoint settings fail with useful configuration errors.
- [x] Valid current-day API data renders its news and saying with the correct date and source. Invalid, empty, stale or future responses fail without publishing cache entries.
- [x] Yesterday's 60s response produces a clearly dated, warned fallback without a reusable current-day cache; later requests retry until the current brief is published.
- [x] Switching provider or endpoint cannot return the other source's cached image. Clearing the selected source removes its current-day cache without changing delivery records or historical images.
- [x] LyToday rendering, warned fallback and cache clearing remain covered by their existing regression tests; automated tests exercise configuration, switching, source attribution, malformed data and startup wiring.

## Out of Scope

Adding other 60s API products or recreating LyToday-only trend, history and almanac sections in 60s mode; changing scheduler delivery semantics; sending bot messages as a validation action.

## Delivery authorization

On 2026-12-08 the user authorized committing, deploying and restarting the running bot, then archiving this task. The current running target is the OneBot preview; the separately paused Telegram work remains outside this task.
