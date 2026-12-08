#!/usr/bin/env python3
"""Join sessions and PRs into delivery metrics and findings.

Usage: metrics.py --dir DIR [--tz +09:00] [--repos 3]
Reads DIR/sessions.json and DIR/prs.json, writes DIR/metrics.json.
"""
import argparse, bisect, collections, datetime as dt, json, os

BOTS = {"claude", "copilot-pull-request-reviewer", "coderabbitai", "devin-ai-integration", "github-actions", "sonarcloud", "codecov"}
BUILTIN_KINDS = {"fork", "general-purpose", "Explore", "Plan", "web-fetch", "statusline-setup", "claude-code-guide"}


def T(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def q(xs, p):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    i = (len(xs) - 1) * p
    lo = int(i)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (i - lo)


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def is_bot(login):
    return not login or login.endswith("[bot]") or login in BOTS


STEPS = {
    "subagents": ["Send side tasks (research, review, lookups) to a fresh agent with a short brief: goal, files, constraints, expected output.",
                  "Use a fork only when the task needs the conversation so far.",
                  "Give each long-running named agent one deliverable and a clear stop condition."],
    "size": ["Plan a change as a stack before coding: schema, backend, UI and tests as separate PRs.",
             "Keep a PR to about 500 changed lines unless the rest is generated code.",
             "Run the full local checks before opening, so CI fixes do not arrive as extra commits."],
    "checkins": ["Turn on notifications for finished turns.",
                 "Ask the agent to report CI, review and merge events as they happen.",
                 "Add a status line that shows the current task and its state."],
    "sessions": ["Start a new session for each ticket or PR stack.",
                 "Hand over with a short written summary instead of carrying the whole history.",
                 "Move standing rules into project instructions so a new session starts ready."],
    "review": ["Hold PRs that touch auth, billing or data migrations for an approval before merge.",
               "Keep an independent review pass before the PR opens.",
               "Check approval lag again on the next run."],
    "parallel": ["Keep a short queue of ready tasks.",
                 "Start the next task in a separate worktree or session while CI runs.",
                 "Let a background watcher tell you when the first task needs you."],
    "corrections": ["Write constraints and acceptance criteria in the first prompt.",
                    "Ask for a short plan before code on unclear tasks.",
                    "Save corrections you repeat as project rules."],
    "tools": ["Allow-list the read-only commands you keep approving.",
              "Fix or wrap the commands that fail most often.",
              "Read the denied calls for steps that need a different approach."],
}


def plan(findings, k, subagents, size, top_sessions, rows, total, q):
    money = lambda v: f"${v:,.0f}"
    fk = next((x for x in subagents if x["kind"] == "fork"), None)
    gp = next((x for x in subagents if x["kind"] == "general-purpose"), None)
    big, small = size[3], size[0]
    for f in findings:
        f["steps"] = STEPS.get(f["id"], [])
        i = f["id"]
        if i == "subagents":
            save = fk["agents"] * (fk["cost_per_agent"] - gp["cost_per_agent"]) if fk and gp and fk["cost_per_agent"] > gp["cost_per_agent"] else None
            f["impact"] = f"Up to {money(save)} in this window if fork runs had cost what a fresh agent costs." if save else f"Subagents spent {money(k['cost_subagents'])} in this window."
            f["target"] = f"Subagent share under {max(30, round(k['subagent_share'] * 100) - 15)}%"
        elif i == "size":
            avoid = big["prs"] * max(0, (big["fix_commits_p50"] or 0) - (small["fix_commits_p50"] or 0))
            f["impact"] = f"About {avoid:,.0f} fix commits and their CI runs across {big['prs']} large PRs."
            f["target"] = f"Fewer than {max(1, big['prs'] // 2)} merged PRs over 2,000 lines"
        elif i == "checkins":
            f["impact"] = f"{k['checkins']} prompts you would not need to type."
            f["target"] = "Check-ins under 5% of prompts"
        elif i == "sessions":
            top = top_sessions[0]["cost"] / total if total else 0
            f["impact"] = f"The largest session alone was {top:.0%} of spend; every turn there re-reads its whole history."
            f["target"] = "No single session over 15% of spend"
        elif i == "review":
            f["impact"] = f"{sum(r['approved_after'] for r in rows)} PRs reached the default branch before a person approved them."
            f["target"] = "As many approvals before merge as after"
        elif i == "parallel":
            f["impact"] = f"{k['runs_over_30m']} turns over 30 minutes when a second task could run."
            f["target"] = "A second task running during long turns"
        elif i == "corrections":
            f["impact"] = f"{k['corrections']} prompts spent steering."
            f["target"] = "Corrections under 10% of prompts"
        elif i == "tools":
            f["impact"] = f"{k['denials']} denied calls and {k['tool_error_rate']:.1%} failing calls slow every session."
            f["target"] = "Tool error rate under 5% and denials halved"
        else:
            f.setdefault("impact", "")
            f.setdefault("target", "")


def model_cost(S):
    c = collections.Counter()
    for s in S:
        for k, v in s["cost_by_model"].items():
            c[k] += v
    return c.most_common()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--tz", help="UTC offset for days and hours, e.g. +09:00 (default: this machine's)")
    ap.add_argument("--repos", type=int, default=3, help="repos shown by name; the rest are grouped")
    a = ap.parse_args()
    raw = json.load(open(os.path.join(a.dir, "sessions.json")))
    P = json.load(open(os.path.join(a.dir, "prs.json")))
    if a.tz:
        sign = -1 if a.tz.startswith("-") else 1
        hh, mm = a.tz.lstrip("+-").split(":")
        TZ = dt.timezone(sign * dt.timedelta(hours=int(hh), minutes=int(mm)))
    else:
        TZ = dt.datetime.now().astimezone().tzinfo
    S = raw["sessions"]
    main_s = {s["parent"]: s for s in S if not s["sub"]}
    subs = collections.defaultdict(list)
    for s in S:
        if s["sub"]:
            subs[s["parent"]].append(s)
    series = collections.defaultdict(list)
    for s in S:
        series[s["parent"]] += s["series"]

    key = lambda p: f"{p['repository']['nameWithOwner']}#{p['number']}"
    prs = {key(p): p for p in P}
    first_link = {}
    for sid, s in main_s.items():
        for k, when in s["prs"].items():
            if k in prs and when and (k not in first_link or when < first_link[k][1]):
                first_link[k] = (sid, when)
    by_session = collections.defaultdict(list)
    for k, (sid, _) in first_link.items():
        by_session[sid].append(k)

    alloc, alloc_tok, unattributed = collections.Counter(), collections.Counter(), 0.0
    for sid in main_s:
        mine = sorted([(T(prs[k]["createdAt"]), T(prs[k]["mergedAt"]) if prs[k]["mergedAt"] else 9e18, k) for k in by_session[sid]])
        created = [m[0] for m in mine]
        for t, c, tok in series[sid]:
            if not mine:
                unattributed += c
                continue
            i = bisect.bisect_left(created, t)
            open_now = [m for m in mine if m[0] <= t <= m[1]]
            if i < len(mine) and not open_now:
                alloc[mine[i][2]] += c
                alloc_tok[mine[i][2]] += tok
            elif open_now:
                for m in open_now:
                    alloc[m[2]] += c / len(open_now)
                    alloc_tok[m[2]] += tok / len(open_now)
            else:
                unattributed += c

    rows = []
    for k, p in prs.items():
        c = T(p["createdAt"])
        m = T(p["mergedAt"]) if p["mergedAt"] else None
        sid = first_link.get(k, (None,))[0]
        n_prompts = prompt_to_pr = first_to_pr = None
        if sid:
            first = min((h[0] for h in main_s[sid]["human"]), default=None)
            first_to_pr = (c - first) / 3600 if first is not None and first <= c else None
            mine = sorted(T(prs[x]["createdAt"]) for x in by_session[sid])
            prev = max([x for x in mine if x < c], default=None)
            window = [h[0] for h in main_s[sid]["human"] if (prev is None or h[0] > prev) and h[0] <= c]
            n_prompts = len(window)
            prompt_to_pr = (c - min(window)) / 3600 if window else None
        appr = [T(r["submittedAt"]) for r in p["reviews"]["nodes"]
                if r["state"] == "APPROVED" and r["author"] and not is_bot(r["author"]["login"])
                and r["author"]["login"] != (p.get("author") or {}).get("login") and r.get("submittedAt")]
        rows.append(dict(key=k, repo=p["repository"]["nameWithOwner"], title=p["title"], url=p["url"], state=p["state"],
            created=p["createdAt"], merged=p["mergedAt"], merge_h=(m - c) / 3600 if m else None,
            additions=p["additions"], files=p["changedFiles"], commits=p["commits"]["totalCount"],
            fix_commits=sum(1 for x in p["commits"]["nodes"] if T(x["commit"]["committedDate"]) > c),
            threads=p["reviewThreads"]["totalCount"], session=sid,
            cost=alloc.get(k, 0.0) if sid else None, tokens=alloc_tok.get(k, 0.0) if sid else None,
            prompts=n_prompts, prompt_to_pr_h=prompt_to_pr, first_prompt_to_pr_h=first_to_pr,
            approved_before=bool(appr and m and min(appr) <= m), approved_after=bool(appr and m and min(appr) > m),
            approval_lag_h=(min(appr) - m) / 3600 if appr and m and min(appr) > m else None))

    sess = []
    for sid, s in main_s.items():
        cost = s["cost"] + sum(x["cost"] for x in subs[sid])
        tok = sum(s["tok"].values()) + sum(sum(x["tok"].values()) for x in subs[sid])
        sess.append(dict(id=sid, title=s["title"] or sid[:8], cost=cost, sub_cost=sum(x["cost"] for x in subs[sid]),
            tokens=tok, prompts=len(s["human"]), checkins=sum(1 for h in s["human"] if h[2]),
            corrections=sum(1 for h in s["human"] if h[3]), subagents=len(subs[sid]), compactions=s["compactions"],
            prs=len(by_session[sid]), notifs=s["notifs"], interrupts=s["interrupts"], denials=s["denials"],
            tool_calls=sum(s["tools"].values()), tool_errors=s["tool_errors"]))

    work, wait = [], []
    for sid, s in main_s.items():
        hs = sorted(h[0] for h in s["human"])
        ats = sorted(x[0] for x in s["series"])
        for i, h in enumerate(hs):
            nxt = hs[i + 1] if i + 1 < len(hs) else None
            j = bisect.bisect_left(ats, nxt) if nxt else len(ats)
            k0 = bisect.bisect_right(ats, h)
            if j > k0:
                last = ats[j - 1]
                work.append((last - h) / 60)
                if nxt and nxt - last < 12 * 3600:
                    wait.append((nxt - last) / 60)

    active = 0.0
    for sid, s in main_s.items():
        times = sorted([x[0] for x in s["series"]] + [h[0] for h in s["human"]])
        active += sum((b - a2) for a2, b in zip(times, times[1:]) if b - a2 <= 900) / 3600

    total = sum(x["cost"] for x in sess)
    sub_total = sum(x["sub_cost"] for x in sess)
    prompts = sum(x["prompts"] for x in sess)
    tool_calls = sum(x["tool_calls"] for x in sess)
    linked_merged = [r for r in rows if r["session"] and r["merged"]]
    kpis = dict(sessions=len(sess), subagent_runs=sum(x["subagents"] for x in sess), active_hours=round(active),
        prompts=prompts, checkins=sum(x["checkins"] for x in sess), corrections=sum(x["corrections"] for x in sess),
        notifications=sum(x["notifs"] for x in sess), interrupts=sum(x["interrupts"] for x in sess),
        denials=sum(x["denials"] for x in sess), compactions=sum(x["compactions"] for x in sess), tool_calls=tool_calls,
        tool_error_rate=sum(x["tool_errors"] for x in sess) / max(1, tool_calls),
        prs_opened=len(rows), prs_merged=sum(1 for r in rows if r["merged"]), prs_linked=sum(1 for r in rows if r["session"]),
        cost_total=total, cost_subagents=sub_total, subagent_share=sub_total / total if total else 0,
        cost_unattributed=unattributed, cost_per_merged_pr=(sum(r["cost"] for r in linked_merged) / len(linked_merged)) if linked_merged else None,
        tokens=sum(x["tokens"] for x in sess), agent_min_p50=q(work, .5), agent_min_p90=q(work, .9),
        runs_over_30m=sum(1 for w in work if w > 30), reply_min_p50=q(wait, .5), reply_min_p90=q(wait, .9))
    linked = [r for r in rows if r["session"]]
    kpis["first_prompt_to_pr_p50_h"] = q([r["first_prompt_to_pr_h"] for r in linked], .5)
    kpis["first_prompt_to_pr_p90_h"] = q([r["first_prompt_to_pr_h"] for r in linked], .9)
    kpis["prompt_to_pr_p50_h"] = q([r["prompt_to_pr_h"] for r in linked], .5)
    kpis["prompt_to_pr_p90_h"] = q([r["prompt_to_pr_h"] for r in linked], .9)
    kpis["checkin_share"] = kpis["checkins"] / prompts if prompts else 0
    kpis["correction_share"] = kpis["corrections"] / prompts if prompts else 0

    def block(name, rr):
        lk = [r for r in rr if r["session"]]
        return dict(repo=name, prs=len(rr), merged=sum(1 for r in rr if r["merged"]),
            merge_p50_h=q([r["merge_h"] for r in rr], .5), merge_p90_h=q([r["merge_h"] for r in rr], .9),
            prompt_to_pr_p50_h=q([r["prompt_to_pr_h"] for r in lk], .5), prompts_p50=q([r["prompts"] for r in lk], .5),
            first_prompt_to_pr_p50_h=q([r["first_prompt_to_pr_h"] for r in lk], .5), first_prompt_to_pr_p90_h=q([r["first_prompt_to_pr_h"] for r in lk], .9),
            cost_p50=q([r["cost"] for r in lk], .5), cost_mean=mean([r["cost"] for r in lk]),
            tokens_p50=q([r["tokens"] for r in lk], .5), fix_commits_p50=q([r["fix_commits"] for r in rr], .5),
            churn_prs=sum(1 for r in rr if r["fix_commits"] >= 5), approved_before=sum(1 for r in rr if r["approved_before"]),
            approved_after=sum(1 for r in rr if r["approved_after"]), approval_lag_p50_h=q([r["approval_lag_h"] for r in rr], .5),
            cost_per_100_lines=(sum(r["cost"] for r in lk) / max(1, sum(r["additions"] for r in lk)) * 100) if lk else None)
    counts = collections.Counter(r["repo"] for r in rows)
    named = [r for r, _ in counts.most_common(a.repos)]
    repos = [block(n.split("/")[-1], [r for r in rows if r["repo"] == n]) for n in named]
    rest = [r for r in rows if r["repo"] not in named]
    if rest:
        repos.append(block("other repos", rest))

    lm = [r for r in rows if r["session"] and r["merged"]]
    size = []
    for lo, hi, label in ((0, 100, "under 100"), (100, 500, "100 to 500"), (500, 2000, "500 to 2,000"), (2000, 10**12, "over 2,000")):
        b = [r for r in lm if lo <= r["additions"] < hi]
        size.append(dict(size=label, prs=len(b), cost_p50=q([r["cost"] for r in b], .5), merge_p50_h=q([r["merge_h"] for r in b], .5),
                         fix_commits_p50=q([r["fix_commits"] for r in b], .5)))

    kinds = collections.defaultdict(lambda: dict(agents=0, cost=0.0))
    for s in S:
        if not s["sub"]:
            continue
        t = "fork" if s.get("agent_fork") or s.get("agent_type") == "fork" else (s.get("agent_type") or "unknown")
        k = t if (s.get("agent_builtin") or t in BUILTIN_KINDS) else "named agents"
        kinds[k]["agents"] += 1
        kinds[k]["cost"] += s["cost"]
    subagents = sorted([dict(kind=k, agents=v["agents"], cost=v["cost"], cost_per_agent=v["cost"] / v["agents"]) for k, v in kinds.items()], key=lambda x: -x["cost"])

    days = collections.defaultdict(lambda: dict(cost=0.0, prompts=0, opened=0, merged=0))
    day = lambda t: dt.datetime.fromtimestamp(t, TZ).strftime("%Y-%m-%d")
    since = T(raw["since"])
    for s in S:
        for t, c, _ in s["series"]:
            days[day(t)]["cost"] += c
    for s in main_s.values():
        for h in s["human"]:
            days[day(h[0])]["prompts"] += 1
    for r in rows:
        if T(r["created"]) >= since:
            days[day(T(r["created"]))]["opened"] += 1
        if r["merged"] and T(r["merged"]) >= since:
            days[day(T(r["merged"]))]["merged"] += 1
    daily = [dict(day=k, **v) for k, v in sorted(days.items()) if k >= day(since)]
    hours = [0] * 24
    for s in main_s.values():
        for h in s["human"]:
            hours[dt.datetime.fromtimestamp(h[0], TZ).hour] += 1

    top_prs = sorted([r for r in rows if r["session"]], key=lambda r: -r["cost"])[:12]
    top_sessions = sorted(sess, key=lambda x: -x["cost"])[:10]
    findings = []
    money = lambda v: f"${v:,.0f}" if v >= 10 else f"${v:,.2f}"
    hrs = lambda v: "n/a" if v is None else (f"{v * 60:.0f} min" if v < 1 else f"{v:.1f} h")
    if kpis["subagent_share"] >= 0.4:
        fk = next((x for x in subagents if x["kind"] == "fork"), None)
        gp = next((x for x in subagents if x["kind"] == "general-purpose"), None)
        extra = f" A fork run costs {money(fk['cost_per_agent'])} against {money(gp['cost_per_agent'])} for a fresh general-purpose agent, because a fork carries the whole conversation." if fk and gp else ""
        findings.append(dict(id="subagents", title="Subagents are most of the bill",
            finding=f"Subagents spent {kpis['subagent_share']:.0%} of the total ({money(sub_total)}).{extra}",
            action="Give side tasks to fresh agents with a tight brief, keep forks for work that needs the full context, and narrow the scope of long-running named agents."))
    big, small = size[3], size[0]
    if big["prs"] >= 3 and small["prs"] >= 3 and (big["fix_commits_p50"] or 0) >= 2 * ((small["fix_commits_p50"] or 0) + 1):
        findings.append(dict(id="size", title="Big PRs churn after opening",
            finding=f"PRs over 2,000 lines took a median {big['fix_commits_p50']:.0f} fix commits after opening and {hrs(big['merge_p50_h'])} to merge; PRs under 100 lines took {small['fix_commits_p50']:.0f} and {hrs(small['merge_p50_h'])}.",
            action="Split work into stacked PRs of a few hundred lines, so review findings and CI fixes land in one round."))
    if kpis["checkin_share"] >= 0.05:
        findings.append(dict(id="checkins", title="You spend prompts asking for status",
            finding=f"{kpis['checkins']} prompts ({kpis['checkin_share']:.0%}) were short check-ins such as \"status?\" or \"done?\".",
            action="Send merge, CI and review events to a notification or a status line instead of asking."))
    if len(top_sessions) >= 2 and total and (top_sessions[0]["cost"] + top_sessions[1]["cost"]) / total >= 0.35:
        t0, t1 = top_sessions[0], top_sessions[1]
        findings.append(dict(id="sessions", title="A few long sessions carry most of the cost",
            finding=f"\"{t0['title']}\" cost {money(t0['cost'])} and \"{t1['title']}\" {money(t1['cost'])}, {(t0['cost'] + t1['cost']) / total:.0%} of the total, with {t0['compactions'] + t1['compactions']} context compactions between them.",
            action="Start a fresh session per ticket or PR stack; every turn of a long session re-reads its whole cached history."))
    ab = sum(r["approved_before"] for r in rows)
    aa = sum(r["approved_after"] for r in rows)
    if aa > ab and aa >= 5:
        findings.append(dict(id="review", title="Approvals arrive after merge",
            finding=f"{aa} PRs were approved after they merged (median {hrs(q([r['approval_lag_h'] for r in rows], .5))} later), against {ab} before.",
            action="Keep an independent review before opening, and hold risky PRs (auth, billing, data migrations) for approval."))
    if kpis["runs_over_30m"] >= 20 and (kpis["reply_min_p50"] or 99) < 5:
        findings.append(dict(id="parallel", title="The agent waits on long runs, not on you",
            finding=f"You reply in a median {kpis['reply_min_p50']:.1f} min, but {kpis['runs_over_30m']} agent turns ran over 30 minutes.",
            action="Start the next task in another session or worktree while a PR waits on CI."))
    if kpis["correction_share"] >= 0.1:
        findings.append(dict(id="corrections", title="Many prompts correct the agent",
            finding=f"{kpis['correction_share']:.0%} of prompts read as corrections (\"no\", \"instead\", \"revert\").",
            action="Put constraints in the first prompt or in project rules, and ask for a plan before code on unclear tasks."))
    if kpis["tool_error_rate"] >= 0.05 or kpis["denials"] >= 50:
        findings.append(dict(id="tools", title="Tool calls fail often",
            finding=f"{kpis['tool_error_rate']:.1%} of tool calls returned an error and {kpis['denials']} were denied.",
            action="Allow-list the safe commands you approve again and again, and fix the commands that keep failing."))

    plan(findings, kpis, subagents, size, top_sessions, rows, total, q)
    s_local = dt.datetime.fromisoformat(raw["since"]).astimezone(TZ)
    u_local = dt.datetime.fromisoformat(raw["until"]).astimezone(TZ)
    label = f"{s_local:%b} {s_local.day} to {u_local:%b} {u_local.day}, {u_local.year}"
    out = dict(window=dict(since=raw["since"], until=raw["until"], tz=str(TZ), label=label), kpis=kpis, repos=repos, size=size,
               subagents=subagents, daily=daily, hours=hours, findings=findings,
               top_prs=[dict(pr=r["key"].split("/")[-1], url=r["url"], title=r["title"], cost=r["cost"], lines=r["additions"], first_prompt_to_pr_h=r["first_prompt_to_pr_h"],
                             fix_commits=r["fix_commits"], merge_h=r["merge_h"], prompts=r["prompts"]) for r in top_prs],
               top_sessions=[dict(title=x["title"], cost=x["cost"], sub_cost=x["sub_cost"], prs=x["prs"], prompts=x["prompts"],
                                  checkins=x["checkins"], subagents=x["subagents"], compactions=x["compactions"]) for x in top_sessions],
               model_cost=model_cost(S),
               coverage=dict(prs_without_session=sum(1 for r in rows if not r["session"])))
    json.dump(out, open(os.path.join(a.dir, "metrics.json"), "w"), indent=1, default=str)
    print(f"cost ${total:,.0f} ({kpis['subagent_share']:.0%} subagents), {kpis['prs_merged']} PRs merged, {len(findings)} findings")


if __name__ == "__main__":
    main()
