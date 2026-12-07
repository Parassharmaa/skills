#!/usr/bin/env python3
"""Read Claude Code session logs and write one record per session and subagent run.

Usage: collect.py --days 14 [--since YYYY-MM-DD] [--root ~/.claude/projects] [--project SUBSTR] --out DIR
"""
import argparse, collections, datetime as dt, glob, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
CHECKIN = re.compile(r"^\s*(status\??|merged\??|all done\??|done\??|any update\??|update\??|progress\??|how('s| is) it going\??|what('| i)?s? (next|up|the status).*|what are you (working|doing) on\??|ok\.*|okay\.*|cool\.*|continue\.*|go on\.*|i see\.*|keep (going|monitoring)\.*|well\??)\s*$", re.I)
CORRECTION = re.compile(r"\b(no|nope|wrong|not that|don'?t|stop|revert|undo|why did you|instead|actually)\b", re.I)
INTERRUPT = re.compile(r"\[Request interrupted by user")


def ts(s):
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return None


def load_prices():
    p = json.load(open(os.path.join(HERE, "pricing.json")))
    return {k: v for k, v in p.items() if not k.startswith("_comment")}


PRICES = load_prices()
UNPRICED = collections.Counter()


def price(model, u):
    p = PRICES.get(model)
    if p is None:
        UNPRICED[model] += 1
        p = PRICES["_default"]
    cc = u.get("cache_creation") or {}
    w1h, w5m = cc.get("ephemeral_1h_input_tokens"), cc.get("ephemeral_5m_input_tokens")
    if w1h is None and w5m is None:
        w1h, w5m = 0, u.get("cache_creation_input_tokens") or 0
    return ((u.get("input_tokens") or 0) * p[0] + (u.get("output_tokens") or 0) * p[1]
            + (u.get("cache_read_input_tokens") or 0) * p[2] + (w5m or 0) * p[3] + (w1h or 0) * p[4]) / 1e6


def text_of(content):
    if isinstance(content, str):
        return content
    return " ".join(x.get("text", "") for x in content if isinstance(x, dict) and x.get("type") == "text")


TOK_KEYS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")


def parse(path, since, sub):
    s = dict(file=path, sub=sub, project=path.split("/projects/")[-1].split("/")[0], title=None, first=None, last=None,
             human=[], notifs=0, interrupts=0, denials=0, compactions=0, turns=0, tools=collections.Counter(),
             skills=collections.Counter(), tool_errors=0, tool_results=0, tok=collections.Counter(),
             cost=0.0, cost_by_model=collections.Counter(), prs={}, series=[], agent_type=None)
    seen = set()
    with open(path, errors="replace") as fh:
        for line in fh:
            try:
                d = json.loads(line)
            except Exception:
                continue
            t = d.get("type")
            when = ts(d["timestamp"]) if d.get("timestamp") else None
            if when:
                s["first"] = min(s["first"], when) if s["first"] else when
                s["last"] = max(s["last"], when) if s["last"] else when
            if t == "assistant":
                m = d.get("message") or {}
                key = d.get("requestId") or m.get("id")
                if key in seen or (when and when < since):
                    continue
                seen.add(key)
                s["turns"] += 1
                u = m.get("usage") or {}
                model = m.get("model") or "?"
                before = s["cost"]
                its = u.get("iterations") or []
                for it in its or [u]:
                    im = it.get("model") or model
                    c = price(im, it)
                    s["cost"] += c
                    s["cost_by_model"][im] += c
                for k in TOK_KEYS:
                    s["tok"][k] += u.get(k) or 0
                if when:
                    s["series"].append([when.timestamp(), s["cost"] - before, sum(u.get(k) or 0 for k in TOK_KEYS)])
                for c in m.get("content") or []:
                    if isinstance(c, dict) and c.get("type") == "tool_use":
                        s["tools"][c.get("name", "?")] += 1
                        if c.get("name") == "Skill":
                            s["skills"][(c.get("input") or {}).get("skill", "?")] += 1
            elif t == "user":
                if when and when < since:
                    continue
                m = d.get("message") or {}
                cont = m.get("content")
                origin = (d.get("origin") or {}).get("kind")
                if d.get("isCompactSummary"):
                    s["compactions"] += 1
                if d.get("toolDenialKind"):
                    s["denials"] += 1
                if isinstance(cont, list):
                    for c in cont:
                        if isinstance(c, dict) and c.get("type") == "tool_result":
                            s["tool_results"] += 1
                            s["tool_errors"] += 1 if c.get("is_error") else 0
                txt = text_of(cont) if cont is not None else ""
                if INTERRUPT.search(txt):
                    s["interrupts"] += 1
                if origin == "human" and when:
                    s["human"].append([when.timestamp(), len(txt), bool(CHECKIN.match(txt[:120])), bool(CORRECTION.search(txt[:300]))])
                elif origin:
                    s["notifs"] += 1
            elif t == "pr-link":
                n, repo = d.get("prNumber"), d.get("prRepository")
                if n and repo:
                    s["prs"].setdefault(f"{repo}#{n}", d.get("timestamp"))
            elif t == "ai-title":
                s["title"] = d.get("aiTitle")
    if sub:
        meta = path[:-6] + ".meta.json"
        if os.path.exists(meta):
            try:
                mj = json.load(open(meta))
                s["agent_type"] = mj.get("agentType")
                s["agent_fork"] = bool(mj.get("isFork"))
                s["agent_builtin"] = bool(mj.get("isBuiltIn"))
            except Exception:
                pass
    s["parent"] = path.split("/subagents/")[0].split("/")[-1] if sub else os.path.basename(path)[:-6]
    for k in ("tools", "skills", "tok", "cost_by_model"):
        s[k] = dict(s[k])
    s["first"] = s["first"].isoformat() if s["first"] else None
    s["last"] = s["last"].isoformat() if s["last"] else None
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=os.path.expanduser("~/.claude/projects"))
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--since")
    ap.add_argument("--project", help="only project folders whose name contains this text")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    since = (dt.datetime.fromisoformat(a.since).replace(tzinfo=dt.timezone.utc) if a.since
             else dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=a.days))
    os.makedirs(a.out, exist_ok=True)
    files = [f for f in glob.glob(os.path.join(a.root, "**", "*.jsonl"), recursive=True)
             if os.path.getmtime(f) >= since.timestamp() and (not a.project or a.project in f)]
    out = []
    for i, f in enumerate(files):
        s = parse(f, since, "/subagents/" in f)
        if s["first"] and (s["turns"] or s["human"]):
            out.append(s)
        if i and i % 100 == 0:
            print(f"  {i}/{len(files)} files", file=sys.stderr)
    json.dump({"since": since.isoformat(), "until": dt.datetime.now(dt.timezone.utc).isoformat(), "sessions": out},
              open(os.path.join(a.out, "sessions.json"), "w"))
    mains = sum(1 for s in out if not s["sub"])
    print(f"{mains} sessions, {len(out) - mains} subagent runs since {since.date()}")
    if UNPRICED:
        print("models priced with _default (add them to pricing.json):", dict(UNPRICED), file=sys.stderr)


if __name__ == "__main__":
    main()
