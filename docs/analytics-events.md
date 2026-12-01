# Usage counts (cookieless)

Written 2026-12-01. Cloudflare Web Analytics counts visits and page views only. It cannot tell us whether anyone runs a search or clicks a partner link, so the finder sends three small events to `/api/e` (a Pages Function).

| Event | When | Fields kept |
|---|---|---|
| `search` | The finder shows results (at most once every 8 seconds) | departure city, comfort level, budget rounded down to $500, number of results, group size |
| `place` | A one-place view opens (`?place=CODE`) | departure city, place code, comfort level, budget (rounded), group size |
| `out` | A partner link (`rel="sponsored"`) is clicked | departure city, place code, `flight` or `hotel` |

Not stored: cookies, IP address, user agent, exact budget, dates, anything typed in free text. The Function validates every field against a fixed list or pattern (`functions/_lib/events.js`, tested), so junk is dropped. The privacy page says this.

## Where the counts go

- If a **Workers Analytics Engine** dataset is bound as `EVENTS` (Pages project `farenough` > Settings > Bindings > Analytics Engine), each event is written there. Free plan. Query it with SQL from the dashboard or the API.
- Without the binding, events only appear in the Functions log (Observability), which does not keep them long. **Owner step:** add the binding, dataset name `farenough_events`, variable `EVENTS`.

Example query once bound:

```sql
SELECT blob3 AS place, blob1 AS event, COUNT() AS n
FROM farenough_events
WHERE timestamp > NOW() - INTERVAL '7' DAY
GROUP BY place, event ORDER BY n DESC
```

blobs: event, city, place, kind, tier. doubles: budget, results, people.

## Not covered yet

Static destination and month pages have partner buttons too, but send no events (their clicks show in the Travelpayouts and Expedia dashboards by the `site-CUN-hotel` style tags).

## One-place view

New finds and rough estimates have no written page. Their cards now link to the finder in one-place mode: `/?place=BUE&budget=3000&adults=2&children=0&tier=mid`. It is filled from the same data and engine as the finder, shows the trip that best fits the budget plus the best fit in each month when months differ, and links back to all trips. It stays `noindex` (the finder is). A place earns a written page by being added to `data/seed/destinations.csv`.
