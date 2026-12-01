// Live price checks through LiteAPI: pure logic (no network), so it can be tested. The Pages Function in
// functions/api/live.js does the calling. Spec: docs/live-checks.md.

// LiteAPI's published free usage (https://docs.nuitee.com/reference/api-pricing-usage-costs, read 2026-12-01):
// hotel searches are free within 5,000 per booking; flight searches cost EUR 0.005 each beyond 1,500 per booking.
export const RATIO = { hotel: 5000, flight: 1500 };
export const SAFETY = 0.5; // we plan to use at most half of what the ratio allows
export const DAILY_CAP = 400; // a hard stop per day: protects Workers KV's free write limit and a runaway page
export const TTL_SECONDS = { hotel: 900, flight: 600 }; // under the offer's own expiry (a flight offer lasted about 13 minutes)

const TIER_STARS = { budget: [1, 2, 3], mid: [4], upscale: [5] };

/** Searches we may make this month for one kind ("hotel" | "flight").
 * bookings: LiteAPI bookings this month (set by the owner until the booking feed is automated).
 * trial: a small fixed allowance for the days before the first booking. */
export function monthlyAllowance(kind, bookings, trial = 0) {
  return Math.floor(Math.max(0, bookings) * RATIO[kind] * SAFETY) + Math.max(0, trial);
}

/** Decide whether one more live search may go out. Returns {ok, reason}. */
export function governor({ kind, bookings = 0, trial = 0, usedMonth = 0, usedToday = 0, dailyCap = DAILY_CAP }) {
  if (usedToday >= dailyCap) return { ok: false, reason: "daily-cap" };
  if (usedMonth >= monthlyAllowance(kind, bookings, trial)) return { ok: false, reason: "budget" };
  return { ok: true, reason: "" };
}

/** Plain ASCII city name for LiteAPI ("Cancún" -> "Cancun"). */
export const asciiName = (s) => String(s).normalize("NFD").replace(/[̀-ͯ]/g, "").trim();

const DATE = /^\d{4}-\d{2}-\d{2}$/;
const CODE = /^[A-Z]{3}$/;

/** Validate and normalise query parameters. Returns {error} or {q}. */
export function parseQuery(params, today = new Date()) {
  const q = {
    origin: String(params.origin ?? "").toUpperCase(),
    dest: String(params.dest ?? "").toUpperCase(),
    city: asciiName(params.city ?? ""),
    country: String(params.country ?? "").toUpperCase(),
    checkin: String(params.checkin ?? ""),
    checkout: String(params.checkout ?? ""),
    adults: Number(params.adults ?? 2),
    tier: String(params.tier ?? "mid"),
  };
  if (!CODE.test(q.origin) || !CODE.test(q.dest)) return { error: "origin and dest must be 3-letter airport codes" };
  if (!/^[A-Z]{2}$/.test(q.country) || !q.city || q.city.length > 60) return { error: "city and 2-letter country are required" };
  if (!DATE.test(q.checkin) || !DATE.test(q.checkout)) return { error: "dates must be YYYY-MM-DD" };
  const a = Date.parse(q.checkin), b = Date.parse(q.checkout);
  const nights = Math.round((b - a) / 864e5);
  if (!(nights >= 1 && nights <= 30)) return { error: "stay must be 1 to 30 nights" };
  if (a < Date.parse(today.toISOString().slice(0, 10)) || a > today.getTime() + 330 * 864e5) return { error: "check-in must be within the next 11 months" };
  if (!Number.isInteger(q.adults) || q.adults < 1 || q.adults > 8) return { error: "adults must be 1 to 8" };
  if (!(q.tier in TIER_STARS)) return { error: "tier must be budget, mid or upscale" };
  q.nights = nights;
  return { q };
}

/** Same request, same key, so identical checks share one search. */
export const cacheKey = (kind, q) =>
  kind === "hotel"
    ? `hotel|${q.country}|${q.city}|${q.tier}|${q.checkin}|${q.checkout}|${q.adults}`
    : `flight|${q.origin}|${q.dest}|${q.checkin}|${q.checkout}|${q.adults}`;

/** Two adults to a room; a lone adult gets a single. */
export const occupancies = (adults) => Array.from({ length: Math.ceil(adults / 2) }, (_, i) => ({ adults: Math.min(2, adults - 2 * i) }));

/** Up to `limit` hotel ids at the tier star rating, from LiteAPI hotel content list. */
export function hotelIdsForTier(content, tier, limit = 25) {
  const stars = TIER_STARS[tier];
  return (content?.data ?? []).filter((h) => stars.includes(Math.round(h.stars ?? 0))).slice(0, limit).map((h) => h.id);
}

const quantile = (sorted, p) => sorted[Math.min(sorted.length - 1, Math.floor(p * (sorted.length - 1) + 0.5))];

/** Per-night prices from a min-rates answer: cheapest, median and upper quartile across the hotels priced. */
export function summariseHotels(minRates, nights) {
  const nightly = (minRates?.data ?? []).map((h) => Number(h.price) / nights).filter((n) => n > 0 && Number.isFinite(n)).sort((a, b) => a - b);
  if (nightly.length < 3) return null; // too few hotels to say what a night costs
  return { n: nightly.length, nightlyLow: Math.round(nightly[0]), nightlyTypical: Math.round(quantile(nightly, 0.5)), nightlyHigh: Math.round(quantile(nightly, 0.75)) };
}

/** The cheapest offer in a flight-rates answer: total for the party and per person. */
export function summariseFlights(rates, adults) {
  let best = null;
  for (const d of rates?.data ?? [])
    for (const j of d.journeys ?? []) {
      const o = j.cheapestOffer;
      const total = Number(o?.pricing?.display?.total);
      if (total > 0 && (!best || total < best.total)) best = { total, expiration: o.expiration ?? null };
    }
  return best && { total: Math.round(best.total), perPerson: Math.round(best.total / adults), offerExpires: best.expiration };
}
