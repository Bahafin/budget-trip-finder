# Social posting: tools and first posts

Written 2026-12-01. The owner creates the accounts; an agent drafts, queues and (after approval) posts. Handles to claim: **@farenoughtrips** on Instagram, TikTok, YouTube, X.

## Scheduler options (checked 2026-12-01)

**Postiz is not free to use hosted.** Sources: postiz.com/pricing and docs.postiz.com (read 2026-12-01; pages can change).

| Path | Cost | What it takes |
|---|---|---|
| Postiz hosted | 7-day trial, then $29 a month (5 channels), $39 (10), $49 (30). Posts unlimited. Includes the API, CLI and provider apps already registered | Nothing to host. Not free |
| Postiz self-hosted | Software free; a server is not. Needs Postgres, Redis, Temporal and file storage (docker compose). Minimum 2 vCPU and 2 GB RAM, Linux VM documented. Windows PC support is not documented | Your own developer apps per network. Meta (Instagram and Facebook), TikTok (audit, public HTTPS site, until then posts are private-only), YouTube and Pinterest approvals "usually take more than a month" |
| Buffer (connector in the registry) | Has had a free tier (limits to be checked) | Authorise the connector; the networks it posts to directly still depend on each network's rules |
| Draft in the repo, post by hand | Free | The agent writes a dated queue (text, hook, caption, disclosure); the owner pastes and posts in each app |

Without a paid plan or a month of app reviews, the fastest honest start is the last row, then Buffer's free plan once its limits are confirmed. Facts to confirm first: Buffer's current free limits and which networks it can post to without app review.

## Rules for every post

- Numbers come from the engine, with the date. Re-run the engine against `site/data.json` (or use the finder) on the day of posting.
- Whole-trip expected total for a stated group, never the fare alone. Say "estimate".
- Disclosure in captions that carry a partner link: "Links may earn us a commission."
- No links in Reddit posts for the first four weeks (see `docs/content/content-calendar.md`).
- Draft and approve: nothing is posted without the owner's go-ahead.

## First batch (numbers from `site/data.json` dated 2026-11-30, two adults, mid-range hotel; recheck before posting)

1. **"Where does $2,000 get two people in January?"** Six places fit. The cheapest: Niagara Falls about $1,510 for 2 nights, Kingston $1,530, Montreal $1,540 (likely range $1,220 to $1,950), Ottawa $1,610, Quebec City $1,710. Hook: "Only 6 places fit $2,000 for two in January, and none needs a flight." Link: /from-toronto/january/under-2000/.
2. **"$3,000 for two in January: 12 places."** Calgary 3 nights about $2,430, Montreal 4 nights $2,650, Niagara Falls $2,700. Angle: a flight is not what blows the budget, the hotel and the days are.
3. **"Why we show a range, not one price."** Montreal 4 nights: likely $2,100 to $3,350, expected $2,650. Explain low, expected, high. Link to How we estimate (median whole-trip error 11% over 50 trips).
4. **"We checked 50 trips against real prices."** The Gate A result in plain words.
5. **Before and after video** (`docs/content/video/make_video.py`): the "cheap flight, then everything else" story. Needs voice-over and music.
6. **"Where $3,000 goes from Montreal and Vancouver"** once those pages are checked the same way.

Observation for content: at $2,000 and $1,500 the cheapest results are all ground trips (2 nights). That is a story of its own: "the cheapest trips from Toronto don't need a plane." Check the "none needs a flight" line in post 1 against the day's results before using it.
