import test from "node:test";
import assert from "node:assert/strict";
import { RATIO, asciiName, cacheKey, governor, hotelIdsForTier, monthlyAllowance, occupancies, parseQuery, summariseFlights, summariseHotels } from "../_lib/live.js";

const NOW = new Date("2026-12-01T12:00:00Z");
const ok = { origin: "yyz", dest: "cun", city: "Cancún", country: "mx", checkin: "2027-01-12", checkout: "2027-01-17", adults: "2", tier: "mid" };

test("allowance: zero bookings means only the trial", () => {
  assert.equal(monthlyAllowance("hotel", 0, 0), 0);
  assert.equal(monthlyAllowance("hotel", 0, 50), 50);
  assert.equal(monthlyAllowance("hotel", 2, 0), 2 * RATIO.hotel * 0.5);
  assert.equal(monthlyAllowance("flight", 3, 10), Math.floor(3 * RATIO.flight * 0.5) + 10);
});

test("governor: blocks at zero, at the budget and at the daily cap", () => {
  assert.deepEqual(governor({ kind: "hotel" }), { ok: false, reason: "budget" });
  assert.equal(governor({ kind: "hotel", trial: 5, usedMonth: 4 }).ok, true);
  assert.equal(governor({ kind: "hotel", trial: 5, usedMonth: 5 }).reason, "budget");
  assert.equal(governor({ kind: "hotel", bookings: 10, usedToday: 400 }).reason, "daily-cap");
});

test("query: a valid request is normalised", () => {
  const { q, error } = parseQuery(ok, NOW);
  assert.equal(error, undefined);
  assert.deepEqual([q.origin, q.dest, q.city, q.country, q.nights], ["YYZ", "CUN", "Cancun", "MX", 5]);
});

test("query: bad input is refused", () => {
  const bads = [{ origin: "TORONTO" }, { country: "MEX" }, { checkout: "2027-01-12" }, { checkin: "2026-11-01" },
    { checkin: "2028-06-01", checkout: "2028-06-05" }, { adults: "0" }, { adults: "9" }, { tier: "luxury" }, { checkout: "2027-03-01" }];
  for (const bad of bads) assert.ok(parseQuery({ ...ok, ...bad }, NOW).error, JSON.stringify(bad));
});

test("cache key is the same for the same check and differs by party or kind", () => {
  const a = parseQuery(ok, NOW).q, b = parseQuery({ ...ok, adults: "3" }, NOW).q;
  assert.equal(cacheKey("hotel", a), cacheKey("hotel", parseQuery(ok, NOW).q));
  assert.notEqual(cacheKey("hotel", a), cacheKey("hotel", b));
  assert.notEqual(cacheKey("hotel", a), cacheKey("flight", a));
});

test("rooms: two adults to a room", () => {
  assert.deepEqual(occupancies(2), [{ adults: 2 }]);
  assert.deepEqual(occupancies(3), [{ adults: 2 }, { adults: 1 }]);
  assert.deepEqual(occupancies(1), [{ adults: 1 }]);
});

test("hotels are picked by star rating", () => {
  const content = { data: [{ id: "a", stars: 5 }, { id: "b", stars: 4 }, { id: "c", stars: 3 }, { id: "d", stars: 4.2 }] };
  assert.deepEqual(hotelIdsForTier(content, "mid"), ["b", "d"]);
  assert.deepEqual(hotelIdsForTier(content, "upscale"), ["a"]);
  assert.deepEqual(hotelIdsForTier(content, "budget"), ["c"]);
});

test("hotel summary: per-night low, median and upper quartile; too few hotels says nothing", () => {
  const rates = { data: [1000, 2000, 3000, 4000, 5000].map((price) => ({ price })) };
  assert.deepEqual(summariseHotels(rates, 5), { n: 5, nightlyLow: 200, nightlyTypical: 600, nightlyHigh: 800 });
  assert.equal(summariseHotels({ data: [{ price: 100 }, { price: 200 }] }, 2), null);
});

test("flight summary: the cheapest offer across journeys", () => {
  const offer = (total) => ({ cheapestOffer: { pricing: { display: { total } }, expiration: "2026-12-01T12:13:00Z" } });
  assert.deepEqual(summariseFlights({ data: [{ journeys: [offer(1200), offer(1048.67)] }] }, 2), { total: 1049, perPerson: 524, offerExpires: "2026-12-01T12:13:00Z" });
  assert.equal(summariseFlights({ data: [] }, 2), null);
});

test("ascii city names", () => assert.equal(asciiName("Cancún"), "Cancun"));
