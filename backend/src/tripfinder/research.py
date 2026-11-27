"""Hotel price research agent: an LLM on NVIDIA NIM (OpenAI-compatible API) follows the hotel-price-research
skill (.claude/skills/hotel-price-research/SKILL.md) with two tools, web search (Tavily) and page reading
(robots.txt respected), and answers with sourced nightly prices in CAD.

    python -m tripfinder.research gate-a [--model M] [--limit N]   # research the 50 checked trips and score them
    python -m tripfinder.research one Cancun MX 2027-01 mid         # one question, prints the JSON

Keys in the repo-root .env: NVIDIA_API_KEY (build.nvidia.com), TAVILY_API_KEY (tavily.com). Answers are cached
in var/research/hotels/ so a rerun only asks what's new. The site uses answers through `refresh research`
(jobs.refresh_research), which stays inside Tavily's monthly plan allowance (see plan_searches_left).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import re
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from datetime import date
from typing import Any

from .config import ROOT, _load_env_file

SKILL = ROOT / ".claude" / "skills" / "hotel-price-research" / "SKILL.md"
CACHE = ROOT / "var" / "research" / "hotels"
SHEET = ROOT / "docs" / "gate-a" / "sheet.csv"
NIM_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
DEFAULT_MODEL = "mistralai/mistral-large-4-1t-a52b"
UA = "FarEnoughResearch/0.1 (+https://farenoughtrips.com/about/)"
MAX_STEPS = 14
PAGE_CHARS = 12000

TOOLS = [
    {"type": "function", "function": {
        "name": "web_search",
        "description": "Search the web. Returns up to 6 results with title, url and a short snippet.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "read_page",
        "description": "Read a web page's text (first ~12,000 characters). Refuses pages whose robots.txt disallows us.",
        "parameters": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}}},
]


def keys() -> dict[str, str]:
    import os

    env = {**_load_env_file(ROOT / ".env"), **os.environ}
    return {"nvidia": env.get("NVIDIA_API_KEY", ""), "tavily": env.get("TAVILY_API_KEY", "")}


def skill_text() -> str:
    text = SKILL.read_text(encoding="utf8")
    return text.split("---", 2)[2].strip() if text.startswith("---") else text


# ---- Tools ------------------------------------------------------------------------------------------------

def _post(url: str, body: dict, headers: dict[str, str], timeout: int = 120, tries: int = 3) -> dict:
    """POST JSON; retries timeouts, rate limits (429) and server errors with a growing pause."""
    for attempt in range(tries):
        req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "Accept": "application/json", **headers})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or attempt == tries - 1:
                raise
        except (TimeoutError, urllib.error.URLError, ConnectionError):
            if attempt == tries - 1:
                raise
        time.sleep(20 * (attempt + 1))
    raise RuntimeError("unreachable")


def web_search(query: str, k: dict[str, str]) -> str:
    data = _post("https://api.tavily.com/search", {"query": query, "max_results": 6, "search_depth": "basic"},
                 {"Authorization": f"Bearer {k['tavily']}"}, timeout=60)
    out = [{"title": r.get("title"), "url": r.get("url"), "snippet": (r.get("content") or "")[:400]} for r in data.get("results", [])]
    return json.dumps(out, ensure_ascii=False)


_robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}


def allowed(url: str) -> bool:
    parts = urllib.parse.urlsplit(url)
    base = f"{parts.scheme}://{parts.netloc}"
    if base not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        try:
            req = urllib.request.Request(base + "/robots.txt", headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=15) as r:
                rp.parse(r.read().decode("utf8", "replace").splitlines())
            _robots[base] = rp
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):  # no robots.txt: everything allowed
                _robots[base] = None
            else:  # 401/403 and the like: treat as "keep out"
                rp.disallow_all = True
                _robots[base] = rp
        except Exception:  # noqa: BLE001 (unreachable robots.txt: allowed, as crawlers usually treat it)
            _robots[base] = None
    rp = _robots[base]
    return True if rp is None else rp.can_fetch(UA, url)


def page_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer)\b.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|h[1-6])>", "\n", raw)
    raw = re.sub(r"(?s)<[^>]+>", " ", raw)
    raw = html.unescape(raw)
    raw = re.sub(r"[ \t\r\f\v]+", " ", raw)
    return re.sub(r"\n\s*\n+", "\n", raw).strip()


def read_page(url: str) -> str:
    if not url.startswith(("http://", "https://")):
        return "error: not a web address"
    if not allowed(url):
        return "refused: this site's robots.txt disallows automated reading; don't use it"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/xhtml+xml"})
        with urllib.request.urlopen(req, timeout=30) as r:
            if "html" not in (r.headers.get("Content-Type") or "") and "text" not in (r.headers.get("Content-Type") or ""):
                return "error: not a text page"
            raw = r.read(2_000_000).decode(r.headers.get_content_charset() or "utf8", "replace")
    except urllib.error.HTTPError as e:
        return f"error: HTTP {e.code}"
    except Exception as e:  # noqa: BLE001
        return f"error: {type(e).__name__}"
    return page_text(raw)[:PAGE_CHARS]


# ---- Agent loop -------------------------------------------------------------------------------------------

def plan_searches_left(k: dict[str, str] | None = None) -> int | None:
    """Searches left in this month's Tavily plan allowance (Tavily's own counter; reading it is free). Past the
    allowance Tavily bills pay-as-you-go, which the scheduled job never uses. None when the counter can't be read."""
    k = k or keys()
    try:
        req = urllib.request.Request("https://api.tavily.com/usage", headers={"Authorization": f"Bearer {k['tavily']}"})
        with urllib.request.urlopen(req, timeout=30) as r:
            acct = json.load(r).get("account") or {}
        return int(acct["plan_limit"]) - int(acct["plan_usage"])
    except Exception:  # noqa: BLE001
        return None


def ask(city: str, country: str, month: str, tier: str, model: str = DEFAULT_MODEL, today: str | None = None,
        log: list | None = None, max_searches: int | None = None) -> dict[str, Any]:
    k = keys()
    if not k["nvidia"] or not k["tavily"]:
        raise SystemExit("NVIDIA_API_KEY and TAVILY_API_KEY must be set in .env")
    today = today or date.today().isoformat()
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": skill_text()},
        {"role": "user", "content": json.dumps({"city": city, "country": country, "month": month, "tier": tier, "today": today})},
    ]
    calls = searches = 0
    for step in range(MAX_STEPS):
        last = step == MAX_STEPS - 1
        body = {"model": model, "messages": messages, "temperature": 0.2, "max_tokens": 12000}
        if not last:
            body |= {"tools": TOOLS, "tool_choice": "auto"}
        else:
            messages.append({"role": "user", "content": "Stop researching now and give your JSON answer from what you have."})
        resp = _post(NIM_URL, body, {"Authorization": f"Bearer {k['nvidia']}"}, timeout=300)
        msg = resp["choices"][0]["message"]
        tool_calls = msg.get("tool_calls") or []
        messages.append({k2: v for k2, v in msg.items() if k2 in ("role", "content", "tool_calls") and v is not None})
        if not tool_calls:
            answer = parse_answer(msg.get("content") or "")
            if answer.get("method", "").startswith("answer") and answer.get("no_data"):  # not valid JSON: ask once more
                messages.append({"role": "user", "content": "That wasn't valid JSON. Reply with the JSON answer only, "
                                 "at most 4 sources, quotes under 30 words."})
                resp = _post(NIM_URL, {"model": model, "messages": messages, "temperature": 0, "max_tokens": 12000},
                             {"Authorization": f"Bearer {k['nvidia']}"}, timeout=300)
                answer = parse_answer(resp["choices"][0]["message"].get("content") or "")
            answer["_meta"] = {"model": model, "steps": step + 1, "tool_calls": calls, "today": today}
            return answer
        for tc in tool_calls:
            calls += 1
            name = tc["function"]["name"]
            try:
                arg = json.loads(tc["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                arg = {}
            if name == "web_search" and max_searches is not None and searches >= max_searches:
                result = ("search limit reached for this question: read pages from the results you already have, "
                          "or give your JSON answer")
            elif name == "web_search":
                searches += 1
                result = web_search(str(arg.get("query", "")), k)
            elif name == "read_page":
                result = read_page(str(arg.get("url", "")))
            else:
                result = f"error: unknown tool {name}"
            if log is not None:
                log.append({"tool": name, "arg": arg, "chars": len(result)})
            print(f"  step {step + 1}: {name} {str(arg)[:90]} -> {len(result)} chars", file=sys.stderr, flush=True)
            messages.append({"role": "tool", "tool_call_id": tc.get("id", ""), "content": result})
    return {"no_data": True, "method": "no answer within the step limit", "_meta": {"model": model, "tool_calls": calls}}


def parse_answer(text: str) -> dict[str, Any]:
    text = re.sub(r"(?s)<think>.*?</think>", "", text).strip()
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return {"no_data": True, "method": "answer was not JSON", "_raw": text[:2000]}
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return {"no_data": True, "method": "answer JSON did not parse", "_raw": text[:2000]}


def check(answer: dict[str, Any]) -> list[str]:
    """Rules from the skill that code can check. Problems make the answer unusable."""
    problems = []
    if answer.get("no_data"):
        return problems
    n = answer.get("nightly_cad") or {}
    try:
        lo, ty, hi = float(n["low"]), float(n["typical"]), float(n["high"])
        if not (0 < lo <= ty <= hi):
            problems.append("low <= typical <= high doesn't hold")
    except (KeyError, TypeError, ValueError):
        problems.append("nightly_cad missing or not numbers")
    srcs = answer.get("sources") or []
    if not srcs:
        problems.append("no sources")
    for s in srcs:
        if not str(s.get("url", "")).startswith("http"):
            problems.append("source without a url")
    # Some sources only back an adjustment (a tax rule, peak dates); at least one must quote an actual number.
    if srcs and not any(re.search(r"\d", str(s.get("quote", ""))) for s in srcs):
        problems.append("no source quotes a number")
    return problems


# ---- The 50-trip test -------------------------------------------------------------------------------------

def skill_version() -> str:
    return hashlib.sha1(skill_text().encode()).hexdigest()[:8]


def cached(city: str, country: str, month: str, tier: str, model: str, today: str, run: int = 0,
           max_searches: int | None = None) -> dict[str, Any]:
    """One answer per (question, model, skill version, run number); a changed skill asks afresh."""
    key = hashlib.sha1(f"{model}|{city}|{country}|{month}|{tier}".encode()).hexdigest()[:16]
    path = CACHE / skill_version() / f"{month}-{tier}-{re.sub(r'[^a-z]+', '-', city.lower())}-{key}-r{run}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf8"))
    log: list = []
    t0 = time.time()
    try:
        ans = ask(city, country, month, tier, model, today, log, max_searches)
    except urllib.error.HTTPError as e:
        ans = {"no_data": True, "method": f"API error HTTP {e.code}: {e.read()[:300].decode('utf8', 'replace')}", "_meta": {"model": model}}
    except (TimeoutError, urllib.error.URLError, ConnectionError) as e:
        ans = {"no_data": True, "method": f"API error {type(e).__name__}", "_meta": {"model": model}}
    ans.setdefault("_meta", {}).update({"seconds": round(time.time() - t0), "tools": log, "problems": check(ans)})
    if not str(ans.get("method", "")).startswith("API error"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(ans, indent=1, ensure_ascii=False), encoding="utf8")
    return ans


def combined(answers: list[dict[str, Any]]) -> dict[str, Any]:
    """Median low, typical and high of the usable answers to one question (several runs smooth out bad luck)."""
    for a in answers:
        a.setdefault("_meta", {})["problems"] = check(a)  # rules may have changed since the answer was cached
    ok = [a for a in answers if not a.get("no_data") and not a["_meta"]["problems"]]
    if not ok:
        return answers[0]
    med = {f: statistics.median(float(a["nightly_cad"][f]) for a in ok) for f in ("low", "typical", "high")}
    best = min(ok, key=lambda a: abs(float(a["nightly_cad"]["typical"]) - med["typical"]))
    return {**best, "nightly_cad": med, "_meta": {**best["_meta"], "runs": len(answers), "usable_runs": len(ok),
                                                  "typicals": [float(a["nightly_cad"]["typical"]) for a in ok]}}


def gate_a(model: str, limit: int | None, today: str, workers: int = 4, runs: int = 1) -> dict[str, Any]:
    from concurrent.futures import ThreadPoolExecutor

    rows = [r for r in csv.DictReader(SHEET.open(encoding="utf8")) if r["real_hotel_night"]]
    if limit:
        rows = rows[:limit]
    todo = sorted({(r["name"], r["country"], r["depart"][:7], r["tier"]) for r in rows})
    jobs = [(q, n) for n in range(runs) for q in todo]  # first runs of everything before any repeats
    with ThreadPoolExecutor(workers) as pool:  # research first, a few at a time (answers are cached)
        list(pool.map(lambda j: cached(*j[0], model, today, j[1]), jobs))
    ours, agent, rows_out = [], [], []
    for r in rows:
        real = float(r["real_hotel_night"])
        a = combined([cached(r["name"], r["country"], r["depart"][:7], r["tier"], model, today, n) for n in range(runs)])
        mine = float(r["hotel_night_expected"])
        e_ours = (mine - real) / real
        ours.append(e_ours)
        usable = not a.get("no_data") and not a["_meta"]["problems"]
        typ = float(a["nightly_cad"]["typical"]) if usable else None
        e_agent = (typ - real) / real if typ else None
        if e_agent is not None:
            agent.append(e_agent)
        inside = usable and float(a["nightly_cad"]["low"]) <= real <= float(a["nightly_cad"]["high"])
        rows_out.append({"id": r["id"], "place": r["name"], "month": r["depart"][:7], "tier": r["tier"], "real": real,
                         "ours": mine, "agent": typ, "agent_inside": inside, "confidence": a.get("confidence"),
                         "sources": len(a.get("sources") or []), "problems": a["_meta"].get("problems"),
                         "no_data": bool(a.get("no_data"))})
        print(f"{r['id']} {r['name']:<18} {r['tier']:<8} real {real:7.0f}  ours {mine:7.0f} ({e_ours:+.0%})  "
              f"agent {typ if typ else '-':>7} {f'({e_agent:+.0%})' if e_agent is not None else a.get('method', '')[:60]}", flush=True)
    med = lambda xs: statistics.median(abs(x) for x in xs) if xs else None
    return {"model": model, "skill": skill_version(), "runs": runs, "trips": len(rows), "agent_answered": len(agent),
            "ours_median_abs": med(ours), "agent_median_abs": med(agent),
            "ours_on_same_trips": med([(o["ours"] - o["real"]) / o["real"] for o in rows_out if o["agent"]]),
            "agent_median_signed": statistics.median(agent) if agent else None,
            "agent_inside_range": sum(o["agent_inside"] for o in rows_out), "rows": rows_out}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tripfinder.research")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("gate-a")
    g.add_argument("--model", default=DEFAULT_MODEL)
    g.add_argument("--limit", type=int)
    g.add_argument("--workers", type=int, default=4)
    g.add_argument("--runs", type=int, default=1, help="ask each question this many times and take the median")
    g.add_argument("--today", default="2026-11-26", help="research date to state (the checks were made 2026-11-26)")
    o = sub.add_parser("one")
    o.add_argument("city"), o.add_argument("country"), o.add_argument("month"), o.add_argument("tier")
    o.add_argument("--model", default=DEFAULT_MODEL)
    args = ap.parse_args(argv)
    if args.cmd == "one":
        log: list = []
        ans = ask(args.city, args.country, args.month, args.tier, args.model, log=log)
        ans["_meta"]["tools"], ans["_meta"]["problems"] = log, check(ans)
        print(json.dumps(ans, indent=1, ensure_ascii=False))
        return 0
    res = gate_a(args.model, args.limit, args.today, args.workers, args.runs)
    name = f"{re.sub(r'[^a-z0-9]+', '-', args.model.lower())}-{res['skill']}-r{args.runs}"
    out = ROOT / "var" / "research" / f"gate-a-{name}.json"
    out.write_text(json.dumps(res, indent=1), encoding="utf8")
    print(json.dumps({k: v for k, v in res.items() if k != "rows"}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
