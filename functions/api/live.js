// GET /api/live?kind=hotel|flight&origin=YYZ&dest=CUN&city=Cancun&country=MX&checkin=2027-01-12&checkout=2027-01-17&adults=2&tier=mid
// A live price check through LiteAPI, behind a cache and a monthly search budget (docs/live-checks.md).
// Off unless the environment variable LIVE_ENABLED is "1", the secret LITEAPI_KEY is set and a KV namespace
// is bound as LIVE_KV.
import { TTL_SECONDS, cacheKey, governor, hotelIdsForTier, occupancies, parseQuery, summariseFlights, summariseHotels } from "../_lib/live.js";

const API = "https://api.liteapi.travel/v3.0";
const json = (body, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json", "cache-control": "no-store" } });

async function lite(env, path, init) {
  const r = await fetch(API + path, {
    ...init,
    headers: { "X-API-Key": env.LITEAPI_KEY, accept: "application/json", "content-type": "application/json" },
    signal: AbortSignal.timeout(20000),
  });
  if (!r.ok) throw new Error(`LiteAPI ${path} ${r.status}`);
  return r.json();
}

/** Read this month's and today's search counts. Approximate (KV is not atomic), which is fine for a budget. */
async function usage(env, kind, now) {
  const km = `used:${kind}:${now.toISOString().slice(0, 7)}`;
  const kd = `used:${kind}:${now.toISOString().slice(0, 10)}`;
  const [m, d] = await Promise.all([env.LIVE_KV.get(km), env.LIVE_KV.get(kd)]);
  const usedMonth = Number(m ?? 0), usedToday = Number(d ?? 0);
  return {
    usedMonth,
    usedToday,
    commit: () => Promise.all([
      env.LIVE_KV.put(km, String(usedMonth + 1), { expirationTtl: 40 * 86400 }),
      env.LIVE_KV.put(kd, String(usedToday + 1), { expirationTtl: 2 * 86400 }),
    ]),
  };
}

export async function onRequestGet({ request, env }) {
  const url = new URL(request.url);
  if (env.LIVE_ENABLED !== "1" || !env.LITEAPI_KEY || !env.LIVE_KV) return json({ status: "off" });
  const origin = request.headers.get("origin");
  if (origin && new URL(origin).host !== url.host) return json({ error: "same-site requests only" }, 403);

  const kind = url.searchParams.get("kind");
  if (kind !== "hotel" && kind !== "flight") return json({ error: "kind must be hotel or flight" }, 400);
  const now = new Date();
  const { q, error } = parseQuery(Object.fromEntries(url.searchParams), now);
  if (error) return json({ error }, 400);

  // 1. The same check in the last few minutes: reuse it. This costs no search.
  const key = new Request("https://live.cache/" + encodeURIComponent(cacheKey(kind, q)));
  const hit = await caches.default.match(key);
  if (hit) return json({ ...(await hit.json()), status: "cached" });

  // 2. Within this month's search budget and today's cap?
  const used = await usage(env, kind, now);
  const bookings = Number(kind === "hotel" ? env.LIVE_BOOKINGS_HOTEL : env.LIVE_BOOKINGS_FLIGHT) || 0;
  const trial = Number(kind === "hotel" ? env.LIVE_TRIAL_HOTEL : env.LIVE_TRIAL_FLIGHT) || 0;
  const g = governor({ kind, bookings, trial, usedMonth: used.usedMonth, usedToday: used.usedToday });
  if (!g.ok) return json({ status: "budget", reason: g.reason });

  // 3. Ask LiteAPI. The search is counted before it goes out, so a failed call still counts.
  let result;
  try {
    await used.commit();
    if (kind === "hotel") {
      const content = await lite(env, `/data/hotels?countryCode=${q.country}&cityName=${encodeURIComponent(q.city)}&limit=200`);
      const hotelIds = hotelIdsForTier(content, q.tier);
      if (!hotelIds.length) return json({ status: "none" });
      const rates = await lite(env, "/hotels/min-rates", {
        method: "POST",
        body: JSON.stringify({ hotelIds, occupancies: occupancies(q.adults), checkin: q.checkin, checkout: q.checkout, currency: "CAD", guestNationality: "CA" }),
      });
      result = summariseHotels(rates, q.nights);
    } else {
      const rates = await lite(env, "/flights/rates", {
        method: "POST",
        body: JSON.stringify({
          legs: [
            { origin: q.origin, destination: q.dest, date: q.checkin, direction: "OUTBOUND" },
            { origin: q.dest, destination: q.origin, date: q.checkout, direction: "INBOUND" },
          ],
          adults: q.adults,
          currency: "CAD",
        }),
      });
      result = summariseFlights(rates, q.adults);
    }
  } catch {
    return json({ status: "error" }, 502);
  }
  if (!result) return json({ status: "none" });

  const body = {
    kind,
    currency: "CAD",
    fetchedAt: now.toISOString(),
    expiresAt: new Date(now.getTime() + TTL_SECONDS[kind] * 1000).toISOString(),
    ...result,
  };
  await caches.default.put(
    key,
    new Response(JSON.stringify(body), { headers: { "cache-control": `max-age=${TTL_SECONDS[kind]}`, "content-type": "application/json" } }),
  );
  return json({ ...body, status: "live" });
}
