import test from "node:test";
import assert from "node:assert/strict";
import { parseEvent } from "../_lib/events.js";

test("a valid search event is kept, with the budget rounded down", () => {
  assert.deepEqual(parseEvent({ e: "search", from: "toronto", tier: "mid", budget: 3249, results: 12, people: 2 }),
    { e: "search", from: "toronto", code: "", kind: "", tier: "mid", budget: 3000, results: 12, people: 2 });
});
test("partner click keeps place and kind", () => {
  const ev = parseEvent({ e: "out", code: "CUN", kind: "hotel", from: "montreal" });
  assert.equal(ev.code, "CUN"); assert.equal(ev.kind, "hotel");
});
test("unknown events, junk and free text are dropped or blanked", () => {
  assert.equal(parseEvent(null), null);
  assert.equal(parseEvent({ e: "login" }), null);
  const ev = parseEvent({ e: "place", code: "a@b.com", from: "https://x", tier: "gold", kind: "<script>", budget: "abc", results: -5 });
  assert.deepEqual([ev.code, ev.from, ev.tier, ev.kind, ev.budget, ev.results], ["", "", "", "", 0, 0]);
});
