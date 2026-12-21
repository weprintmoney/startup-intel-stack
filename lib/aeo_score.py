#!/usr/bin/env python3
"""Answer-engine check: ask each engine the tracked buyer queries and score the answers.

Scoring is arithmetic, so it is code. A hit is a case-insensitive substring match of a
brand term in the answer; position is 1 + the competitors named before the first brand
mention; competitors are the configured ones the answer names. Each check records the
model id the engine reported, so a shift in the numbers can be told apart from a change
on the engine's side.

  python3 lib/aeo_score.py run [--queries docs/04-marketing/aeo/queries.yaml] [--out-dir docs/04-marketing/aeo]

Engines come from the `engines:` block of the queries file and run when their key is set:

  engines:
    openai:     {model: "<model id>"}    # OPENAI_API_KEY; Responses API with web search
    perplexity: {effort: fast}           # PERPLEXITY_API_KEY
    exa:        {}                       # EXA_API_KEY; used only when no answer engine ran

Exa is a fallback that measures whether the brand surfaces in web search results, which is
a proxy for a chatbot answer, and the results say so.

Writes <out-dir>/<date>-aeo-results.json (schemas/aeo-results.schema.json) and a .md
summary beside it. Exit codes: 0 completed; 2 nothing to do (no queries file, or no engine
that is both keyed and configured); 3 completed but an engine failed every call, so a dead
key or a retired endpoint cannot sit behind a green run; 4 the queries file or the results
are invalid. An engine that fails three calls in a row is not asked again in that run.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import yaml

TIMEOUT_S = 90
RETRIES = 2
RETRY_WAIT_MAX = 20
GIVE_UP_AFTER = 3  # consecutive failed calls before an engine is left alone for the rest of the run
ANSWER_MAX = 6000
ENGINE_LABELS = {"openai": "ChatGPT", "perplexity": "Perplexity", "exa": "Fallback engine (Exa)"}
KEY_ENV = {"openai": "OPENAI_API_KEY", "perplexity": "PERPLEXITY_API_KEY", "exa": "EXA_API_KEY"}
GAP_PRIORITIES = {"critical", "high"}
FALLBACK_NOTE = (" This is a fallback: it measures whether the brand surfaces in web search results,"
                 " a proxy for a chatbot answer.")
_MARKER = re.compile(r"\[(?:web:)?(\d+)\]")


# --- config ------------------------------------------------------------------

def competitor_map(raw) -> dict[str, list[str]]:
    """`competitor_terms` as {name: [terms]}. A plain list means each term is its own name."""
    if isinstance(raw, dict):
        return {str(k): [str(t).lower() for t in (v if isinstance(v, list) else [v]) if t] for k, v in raw.items()}
    return {str(t): [str(t).lower()] for t in (raw or []) if t}


def load_config(path: Path) -> dict:
    cfg = yaml.safe_load(path.read_text()) or {}
    queries = [q for q in (cfg.get("queries") or []) if isinstance(q, dict) and q.get("id") and q.get("text")]
    return {
        "queries": queries,
        "brand_terms": [str(t).lower() for t in (cfg.get("brand_terms") or []) if t],
        "competitors": competitor_map(cfg.get("competitor_terms")),
        "engines": cfg.get("engines") or {},
        "alert_threshold_pct": cfg.get("alert_threshold_pct"),
    }


# --- scoring -----------------------------------------------------------------

def position(lower: str, brand_terms: list[str], competitors: dict[str, list[str]]) -> int | None:
    """Where the brand comes in the answer: 1 + the competitors named before its first mention.

    None when it is not mentioned. Answers list options in the order they recommend them,
    so order of first mention stands in for rank."""
    hits = [lower.find(t) for t in brand_terms if t in lower]
    if not hits:
        return None
    ours = min(hits)
    return 1 + sum(1 for terms in competitors.values() if any(0 <= lower.find(t) < ours for t in terms))


def score_text(text: str, brand_terms: list[str], competitors: dict[str, list[str]]) -> dict:
    lower = text.lower()
    pos = position(lower, brand_terms, competitors)
    return {
        "hit": pos is not None,
        "position": pos,
        "competitors": [name for name, terms in competitors.items() if any(t in lower for t in terms)],
    }


# --- engines -----------------------------------------------------------------

def _post(url: str, payload: dict, api_key: str, opener=urllib.request.urlopen) -> dict:
    """POST with retries on 429 and 5xx, honouring Retry-After."""
    body = json.dumps(payload).encode()
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    for attempt in range(RETRIES + 1):
        req = urllib.request.Request(url, data=body, headers=headers)
        try:
            with opener(req, timeout=TIMEOUT_S) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as e:
            if attempt == RETRIES or not (e.code == 429 or e.code >= 500):
                raise
            wait = e.headers.get("Retry-After") if e.headers else None
            time.sleep(min(float(wait) if wait and wait.isdigit() else 2**attempt + random.random(), RETRY_WAIT_MAX))
    raise RuntimeError("unreachable")


def _answer(text: str = "", cited: list | None = None, model: str = "", error: str | None = None) -> dict:
    urls = list(dict.fromkeys(u for u in (cited or []) if u))
    return {"text": text, "cited_urls": urls, "model": model, "error": error}


def parse_openai(data: dict) -> dict:
    parts, cited = [], []
    for item in data.get("output") or []:
        if item.get("type") != "message":
            continue
        for part in item.get("content") or []:
            if part.get("type") == "output_text":
                parts.append(part.get("text", ""))
                cited += [a.get("url") for a in part.get("annotations") or [] if a.get("type") == "url_citation"]
    text = "\n".join(parts).strip()
    if not text:
        return _answer(model=str(data.get("model") or ""), error=f"no answer text (status {data.get('status')})")
    return _answer(text, cited, str(data.get("model") or ""))


def parse_perplexity(data: dict) -> dict:
    parts, results, annotated = [], [], []
    for item in data.get("output") or []:
        if item.get("type") == "search_results":
            results += item.get("results") or []
        elif item.get("type") == "message":
            for part in item.get("content") or []:
                if part.get("type") == "output_text":
                    parts.append(part.get("text", ""))
                    annotated += [a.get("url") for a in part.get("annotations") or []]
    text = "\n".join(parts).strip()
    model = " · ".join(str(v) for v in (data.get("effort"), data.get("model")) if v)
    if not text:
        # A 200 with no answer is a failed check, not a miss.
        return _answer(model=model, error=f"no answer text (status {data.get('status')})")
    by_id = {str(r.get("id")): r.get("url") for r in results}
    return _answer(text, [by_id.get(n) for n in _MARKER.findall(text)] + annotated, model)


def ask_openai(query: str, settings: dict, key: str, post=_post) -> dict:
    model = settings.get("model")
    if not model:
        return _answer(error="engines.openai.model is not set in the queries file")
    payload = {"model": model, "input": query}
    if settings.get("web_search", True):
        payload["tools"] = [{"type": "web_search"}]
    return parse_openai(post("https://api.openai.com/v1/responses", payload, key))


def ask_perplexity(query: str, settings: dict, key: str, post=_post) -> dict:
    payload = {"effort": settings.get("effort", "fast"), "input": query, "max_output_tokens": 1500}
    return parse_perplexity(post("https://api.perplexity.ai/v1/agent", payload, key))


def ask_exa(query: str, settings: dict, key: str, post=None) -> dict:
    from exa_py import Exa  # imported here so the answer engines need no extra package

    n = int(settings.get("num_results", 10))
    found = Exa(api_key=key).search_and_contents(query, num_results=n, highlights=True)
    lines, urls = [], []
    for r in found.results:
        urls.append(r.url)
        lines.append(" ".join([r.title or "", r.url or "", *(getattr(r, "highlights", None) or [])]))
    return _answer("\n".join(lines), urls, "exa-search")


ASK = {"openai": ask_openai, "perplexity": ask_perplexity, "exa": ask_exa}


def engines_to_run(configured: dict, env=os.environ) -> tuple[list[str], list[str]]:
    """(engines to ask, notes). Answer engines that have a key and their settings; Exa only when none can run.

    An engine that is keyed but not configured is left out with a note. It is not "down":
    a queries file written before the `engines` block existed must not turn the run red."""
    wanted = configured or {"openai": {}, "perplexity": {}, "exa": {}}
    real, notes = [], []
    for e in ("openai", "perplexity"):
        if e not in wanted or not env.get(KEY_ENV[e]):
            continue
        if e == "openai" and not (wanted.get(e) or {}).get("model"):
            notes.append("OPENAI_API_KEY is set but engines.openai.model is not; the OpenAI engine was not asked."
                         " Set the model in the queries file.")
            continue
        real.append(e)
    if real:
        return real, notes
    return (["exa"] if "exa" in wanted and env.get("EXA_API_KEY") else []), notes


def ask(engine: str, query: str, settings: dict, key: str) -> dict:
    try:
        return ASK[engine](query, settings, key)
    except urllib.error.HTTPError as e:
        return _answer(error=f"HTTP {e.code}: {e.read().decode(errors='replace')[:200]}")
    except Exception as e:  # one failed call must not cost the run
        return _answer(error=str(e)[:200])


# --- run ---------------------------------------------------------------------

def run_checks(cfg: dict, engines: list[str], asker=ask, env=os.environ) -> list[dict]:
    checks = []
    streak = dict.fromkeys(engines, 0)  # consecutive failures; a dead key must not eat the job's time budget
    for q in cfg["queries"]:
        for engine in engines:
            settings = (cfg["engines"].get(engine) or {}) if isinstance(cfg["engines"], dict) else {}
            if streak[engine] >= GIVE_UP_AFTER:
                a = _answer(error=f"not asked: the engine failed {GIVE_UP_AFTER} calls in a row")
            else:
                a = asker(engine, q["text"], settings, env.get(KEY_ENV[engine], ""))
                streak[engine] = streak[engine] + 1 if a["error"] else 0
            check = {"query_id": str(q["id"]), "engine": engine, "model": a["model"], "error": a["error"],
                     "hit": None, "position": None, "competitors": [], "cited_urls": a["cited_urls"][:20],
                     "answer": a["text"][:ANSWER_MAX]}
            if not a["error"]:
                check.update(score_text(a["text"], cfg["brand_terms"], cfg["competitors"]))
            checks.append(check)
    return checks


def summarize(cfg: dict, checks: list[dict], engines: list[str], date: str, previous: dict | None) -> dict:
    answered = [c for c in checks if not c["error"]]
    hits = sum(1 for c in answered if c["hit"])
    coverage = round(100 * hits / len(answered), 1) if answered else None
    down = [e for e in engines if not any(c["engine"] == e and not c["error"] for c in checks)]
    by_q: dict[str, list[dict]] = {}
    for c in answered:
        by_q.setdefault(c["query_id"], []).append(c)
    gaps = []
    for q in cfg["queries"]:
        rows = by_q.get(str(q["id"]), [])
        missed = [c["engine"] for c in rows if not c["hit"]]
        if rows and missed and (q.get("priority") in GAP_PRIORITIES or not q.get("priority")):
            named = list(dict.fromkeys(n for c in rows if not c["hit"] for n in c["competitors"]))
            gaps.append({"query_id": str(q["id"]), "text": q["text"], "priority": q.get("priority"),
                         "engines_missed": missed, "answered_instead": named})
    gaps.sort(key=lambda g: {"critical": 0, "high": 1}.get(g["priority"], 2))  # stable: file order within a priority
    threshold = cfg.get("alert_threshold_pct")

    def models(engine: str) -> list[str]:
        return sorted({c["model"] for c in checks if c["engine"] == engine and c["model"]})

    prev_cov = (previous or {}).get("coverage_pct")
    return {
        "date": date,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "engines": [{"engine": e, "label": ENGINE_LABELS[e], "fallback": e == "exa", "models": models(e)}
                    for e in engines],
        "engines_down": down,
        "queries": [{"id": str(q["id"]), "text": q["text"], "segment": q.get("segment"), "priority": q.get("priority")}
                    for q in cfg["queries"]],
        "checks": checks,
        "checks_answered": len(answered),
        "hits": hits,
        "coverage_pct": coverage,
        "alert_threshold_pct": threshold,
        "below_threshold": bool(coverage is not None and threshold is not None and coverage < threshold),
        "previous": {"date": previous.get("date"), "coverage_pct": prev_cov} if previous else None,
        "gaps": gaps,
    }


def markdown(r: dict) -> str:
    engines = [e["engine"] for e in r["engines"]]
    cell = {(c["query_id"], c["engine"]): c for c in r["checks"]}

    def mark(c: dict | None) -> str:
        if c is None:
            return ""
        if c["error"]:
            return "error"
        return f"HIT (#{c['position']})" if c["hit"] else "miss"

    def esc(s) -> str:
        return str(s or "").replace("|", "\\|").replace("\n", " ")

    out = ["---", f'title: "AEO results {r["date"]}"',
           'description: "Whether the brand appears in answer-engine responses to the tracked buyer queries."',
           'owner: ""', "status: draft", f'last_reviewed: "{r["date"]}"', "---", "",
           f"# AEO results {r['date']}", "",
           "Generated by `lib/aeo_score.py`. The full record, with answers, is the `.json` file beside this one.", ""]
    for e in r["engines"]:
        models = ", ".join(e["models"]) or "not reported"
        note = FALLBACK_NOTE if e["fallback"] else ""
        out.append(f"- **{e['label']}**: model `{models}`.{note}")
    if r["engines_down"]:
        down = ", ".join(r["engines_down"])
        out.append(f"- **Engines that failed every call:** {down}. Their checks are not counted.")
    out += ["", "## Queries", "", "| # | id | query | segment | priority |", "|---|---|---|---|---|"]
    for i, q in enumerate(r["queries"], 1):
        out.append(f"| {i} | {esc(q['id'])} | {esc(q['text'])} | {esc(q['segment'])} | {esc(q['priority'])} |")
    labels = " | ".join(ENGINE_LABELS[e] for e in engines)
    out += ["", "## Results", "", f"| # | query | {labels} | who answered instead |",
            "|---|---|" + "---|" * (len(engines) + 1)]
    for i, q in enumerate(r["queries"], 1):
        rows = [cell.get((q["id"], e)) for e in engines]
        named = list(dict.fromkeys(n for c in rows if c and not c["error"] and not c["hit"] for n in c["competitors"]))
        out.append(f"| {i} | {esc(q['text'])} | " + " | ".join(mark(c) for c in rows) + f" | {esc(', '.join(named))} |")
    cov = "n/a" if r["coverage_pct"] is None else f"{r['coverage_pct']}%"
    threshold = "not set" if r["alert_threshold_pct"] is None else f"{r['alert_threshold_pct']}%"
    out += ["", "## Coverage", "", f"- Hits: {r['hits']} of {r['checks_answered']} answered checks ({cov})",
            f"- Alert threshold: {threshold}",
            f"- Below threshold: {'yes' if r['below_threshold'] else 'no'}", "", "## Delta vs previous", ""]
    prev = r["previous"]
    if not prev or prev.get("coverage_pct") is None or r["coverage_pct"] is None:
        out.append("First measured run.")
    else:
        delta = r["coverage_pct"] - prev["coverage_pct"]
        out.append(f"{prev['coverage_pct']}% on {prev['date']} to {cov} now ({delta:+.1f} points).")
    return "\n".join(out) + "\n"


def previous_result(out_dir: Path, date: str) -> dict | None:
    for p in sorted(out_dir.glob("*-aeo-results.json"), reverse=True):
        if p.name[:10] < date:
            try:
                return json.loads(p.read_text())
            except (OSError, ValueError):
                continue
    return None


def schema_problems(result: dict) -> list[str]:
    """Check this run's own output, and nothing else in the repo, before it is committed."""
    from jsonschema import Draft202012Validator, FormatChecker

    schema = json.loads((Path(__file__).resolve().parent.parent / "schemas/aeo-results.schema.json").read_text())
    errs = Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(result)
    return [f"{e.json_path}: {e.message}" for e in errs]


def cmd_run(a: argparse.Namespace) -> int:
    qpath = Path(a.queries)
    if not qpath.is_file():
        print(f"::notice::{qpath} does not exist; nothing to check")
        return 2
    cfg = load_config(qpath)
    if not cfg["queries"] or not cfg["brand_terms"]:
        print(f"::error::{qpath} needs at least one query (with id and text) and one brand term")
        return 4
    engines, notes = engines_to_run(cfg["engines"] if isinstance(cfg["engines"], dict) else {})
    for note in notes:
        print(f"::warning::{note}")
    if not engines:
        print("::notice::no engine key is set (OPENAI_API_KEY, PERPLEXITY_API_KEY or EXA_API_KEY); nothing to check")
        return 2
    date = a.date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    out_dir = Path(a.out_dir)
    result = summarize(cfg, run_checks(cfg, engines), engines, date, previous_result(out_dir, date))
    problems = schema_problems(result)
    if problems:
        print("::error::the results do not match schemas/aeo-results.schema.json: " + "; ".join(problems[:5]))
        return 4
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{date}-aeo-results.json").write_text(json.dumps(result, indent=2) + "\n")
    (out_dir / f"{date}-aeo-results.md").write_text(markdown(result))
    print(f"coverage: {result['coverage_pct']}% ({result['hits']}/{result['checks_answered']})")
    print(f"gaps: {len(result['gaps'])}")
    if result["engines_down"]:
        print(f"::error::every call failed for: {', '.join(result['engines_down'])}")
        return 3
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("run")
    p.add_argument("--queries", default="docs/04-marketing/aeo/queries.yaml")
    p.add_argument("--out-dir", default="docs/04-marketing/aeo")
    p.add_argument("--date")
    return cmd_run(ap.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
