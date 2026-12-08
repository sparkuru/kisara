# Design

## Boundaries and data flow

`Settings.from_environment()` loads a provider name and a 60s JSON endpoint from the selected engine's news TOML. The bot passes both to the existing `DailyNews` instance, which is already shared by manual requests and scheduled generation. A small shared news contract owns defaults and URL validation; existing `HttpReader.get_json()` supplies the API boundary. The API response is checked and mapped to `DailyPage`, then the existing renderer and protocol-neutral result serve all adapters.

The two provider names are `60s` and `lylme`. The default 60s endpoint is `https://60s.viki.moe/v2/60s`; a self-hosted HTTP(S) endpoint can replace it. Endpoint URLs must be absolute and must not carry credentials, query parameters or fragments, so they can be displayed as the source without changing the expected JSON encoding. The endpoint is visible to recipients; operators must not put secrets in its path.

## Compatibility and cache

Append optional configuration and result fields to preserve existing positional callers. LyToday retains the existing dated PNG and temporary HTML layout, exact validation and warned publication-delay path. For 60s, cache current-day PNGs separately by endpoint identity within the configured cache directory, preventing a source or URL switch from reusing an unrelated image. The cache-clear command only clears the selected provider's current-day cache and does not alter delivery journals.

An API response dated today is cacheable; yesterday produces an explicitly warned, correctly dated immutable image and is refetched on subsequent requests. Older or future dates, invalid structures and unusable headlines fail. The existing scheduled delivery policy counts a successfully sent warned fallback as today's completed delivery.

## Trade-offs

The new endpoint does not provide LyToday's optional trends, history and almanac in its daily payload. They remain available when configured to use LyToday. No silent cross-provider failover is introduced: failures remain visible and the existing scheduler retries, so the configured source is predictable.
