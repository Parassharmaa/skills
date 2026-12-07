#!/usr/bin/env python3
"""Prepare a Claude Data dashboard (the artifact look) from metrics.json.

Usage: artifact.py --dir DIR [--title "..."]
Writes DIR/artifact/<dataset>.json (rows plus the code that produced them), DIR/artifact/index.html (the page)
and DIR/artifact/plan.json (dataset ids, titles, descriptions and files to upload). SKILL.md says how to publish them.
"""
import argparse, datetime as dt, json, os, shutil

HERE = os.path.dirname(os.path.abspath(__file__))
DATASETS = {
    "kpis": ("Headline numbers", "Totals across sessions and authored PRs in the window."),
    "findings": ("Findings", "Patterns that crossed a threshold, with impact and the change they suggest."),
    "actions": ("Action plan", "Concrete steps for each finding and the number to check next run."),
    "repos": ("PR metrics by repo", "Merge time, prompt to PR time, prompts, cost and rework per repo."),
    "daily": ("Cost, prompts and PRs per day", "API-equivalent cost, prompts typed, PRs opened and merged per day."),
    "subagents": ("Subagent spend by kind", "Subagent runs and their cost, grouped by kind."),
    "size": ("PR size bands", "Median cost, merge time and fix commits per size band of merged PRs."),
    "top_prs": ("Most expensive PRs", "The PRs with the most attributed cost."),
    "top_sessions": ("Most expensive sessions", "The sessions with the most cost, subagents included."),
    "hours": ("Prompts by hour", "Typed prompts in each hour of the day."),
}


def r(v, n=2):
    return round(v, n) if isinstance(v, float) else v


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--title", default="Coding agent delivery metrics")
    a = ap.parse_args()
    M = json.load(open(os.path.join(a.dir, "metrics.json")))
    out = os.path.join(a.dir, "artifact")
    os.makedirs(out, exist_ok=True)
    k = M["kpis"]
    since = dt.datetime.fromisoformat(M["window"]["since"])
    until = dt.datetime.fromisoformat(M["window"]["until"])
    rows = {
        "kpis": [dict({x: r(v, 3) for x, v in k.items()}, tokens_billion=round(k["tokens"] / 1e9, 2),
                      window_label=M["window"]["label"], timezone=M["window"]["tz"])],
        "findings": [dict(id=f["id"], title=f["title"], finding=f["finding"], impact=f.get("impact", ""),
                          action=f["action"], target=f.get("target", "")) for f in M["findings"]],
        "actions": [dict(n=str(i + 1), area=f["title"], steps="\n".join(f"{j + 1}. {st}" for j, st in enumerate(f.get("steps", []))),
                         target=f.get("target", "")) for i, f in enumerate(M["findings"])],
        "repos": [dict({x: r(v) for x, v in x2.items()}, tokens_p50_m=round((x2["tokens_p50"] or 0) / 1e6, 1)) for x2 in M["repos"]],
        "daily": [{x: r(v, 1) for x, v in d.items()} for d in M["daily"]],
        "subagents": [{x: r(v, 1) for x, v in d.items()} for d in M["subagents"]],
        "size": [{x: r(v) for x, v in d.items()} for d in M["size"]],
        "top_prs": [{x: r(v, 1) for x, v in d.items()} for d in M["top_prs"]],
        "top_sessions": [dict({x: r(v, 1) for x, v in d.items()}, rank=str(i + 1)) for i, d in enumerate(M["top_sessions"])],
        "hours": [dict(hour=h, prompts=n) for h, n in enumerate(M["hours"])],
    }
    code = [{"label": f, "value": open(os.path.join(HERE, f)).read(), "type": "code", "lang": "python"}
            for f in ("collect.py", "prs.py", "metrics.py", "artifact.py")]
    meta = [{"label": "Input", "value": f"Claude Code session logs and the author's GitHub PRs, {rows['kpis'][0]['window_label']}"},
            {"label": "Pricing", "value": "List prices per million tokens from pricing.json; API-equivalent cost, not what a subscription bills."}] + code
    plan = []
    for name, (title, desc) in DATASETS.items():
        path = os.path.join(out, f"{name}.json")
        json.dump({"rows": rows[name], "meta": meta}, open(path, "w"))
        plan.append(dict(id=name, title=title, description=desc, file=path))
    page = open(os.path.join(HERE, "..", "assets", "dashboard.html")).read()
    page = page.replace("Coding agent delivery metrics", a.title)
    open(os.path.join(out, "index.html"), "w").write(page)
    json.dump(dict(title=a.title, page=os.path.join(out, "index.html"), datasets=plan,
                   updated=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
              open(os.path.join(out, "plan.json"), "w"), indent=1)
    print(os.path.join(out, "plan.json"))


if __name__ == "__main__":
    main()
