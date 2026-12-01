// POST /api/e: one cookieless usage event (search run, place opened, partner link clicked).
// Written to Workers Analytics Engine when a dataset is bound as EVENTS (Settings > Bindings); otherwise it is only
// printed to the Functions log. No cookies, no IP, no user agent are stored. See docs/analytics-events.md.
import { parseEvent } from "../_lib/events.js";

export async function onRequestPost({ request, env }) {
  const origin = request.headers.get("origin");
  if (origin && new URL(origin).host !== new URL(request.url).host) return new Response(null, { status: 403 });
  let body = null;
  try {
    body = JSON.parse(await request.text().then((t) => t.slice(0, 1000)));
  } catch {}
  const ev = parseEvent(body);
  if (!ev) return new Response(null, { status: 204 });
  if (env.EVENTS) env.EVENTS.writeDataPoint({ indexes: [ev.e], blobs: [ev.e, ev.from, ev.code, ev.kind, ev.tier], doubles: [ev.budget, ev.results, ev.people] });
  else console.log(JSON.stringify(ev));
  return new Response(null, { status: 204 });
}
