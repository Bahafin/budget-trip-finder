// Cookieless usage counting: which finder actions happen, with no visitor identifier. Spec: docs/analytics-events.md.
const EVENTS = new Set(["search", "place", "out"]);
const CITIES = new Set(["toronto", "montreal", "vancouver"]);

/** Validate one event from the browser into a flat record, or null. Only coarse, non-personal fields are kept. */
export function parseEvent(body) {
  if (!body || typeof body !== "object" || !EVENTS.has(body.e)) return null;
  const word = (v, re, n) => (typeof v === "string" && re.test(v) && v.length <= n ? v : "");
  const num = (v, lo, hi) => (Number.isFinite(Number(v)) && Number(v) >= lo && Number(v) <= hi ? Math.round(Number(v)) : 0);
  return {
    e: body.e,
    from: CITIES.has(body.from) ? body.from : "",
    code: word(body.code, /^[A-Z]{3}$/, 3), // place code, e.g. CUN
    kind: word(body.kind, /^[a-z]{1,12}$/, 12), // out: flight | hotel
    tier: word(body.tier, /^(budget|mid|upscale)$/, 8),
    // budget rounded down to a $500 step, so no exact figure is stored
    budget: Math.floor(num(body.budget, 0, 1e6) / 500) * 500,
    results: num(body.results, 0, 500),
    people: num(body.people, 0, 18),
  };
}
