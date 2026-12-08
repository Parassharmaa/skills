#!/usr/bin/env python3
"""Render metrics.json as one self-contained HTML report (no scripts, light and dark).

Usage: report.py --dir DIR [--title "..."]   writes DIR/odometer.html
"""
import argparse, datetime as dt, html, json, os

e = html.escape


def money(v):
    return "—" if v is None else (f"${v:,.0f}" if abs(v) >= 10 else f"${v:,.2f}")


def hrs(v):
    return "—" if v is None else (f"{v * 60:.0f} min" if v < 1 else f"{v:.1f} h")


def mins(v):
    return "—" if v is None else (f"{v:.1f} min" if v < 60 else f"{v / 60:.1f} h")


def num(v):
    return "—" if v is None else (f"{v:,.0f}" if isinstance(v, (int, float)) and float(v).is_integer() else f"{v:,.1f}")


def big_tokens(v):
    return f"{v / 1e9:.1f} B" if v >= 1e9 else f"{v / 1e6:.0f} M"


def count(v):
    return f"{v:,.0f}"


def bars(rows, label, value, fmt, title, horizontal=False, every=1, axis=None):
    axis = axis or fmt
    if not rows:
        return '<p class="note">No data.</p>'
    mx = max(value(r) for r in rows) or 1
    if horizontal:
        h = 28 * len(rows) + 8
        out = [f'<svg viewBox="0 0 600 {h}" role="img" aria-label="{e(title)}">']
        for i, r in enumerate(rows):
            y = 4 + i * 28
            w = max(1, 360 * value(r) / mx)
            out.append(f'<text x="170" y="{y + 15}" text-anchor="end" class="t">{e(label(r))}</text>'
                       f'<rect x="180" y="{y + 3}" width="{w:.1f}" height="18" rx="2" class="b"><title>{e(label(r))}: {e(fmt(value(r)))}</title></rect>'
                       f'<text x="{186 + w:.1f}" y="{y + 15}" class="t">{e(fmt(value(r)))}</text>')
        return '<div class="chart">' + "".join(out) + "</svg></div>"
    W, H, L, B = 600, 200, 44, 22
    bw = (W - L) / len(rows)
    out = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{e(title)}">']
    for f in (0.5, 1.0):
        y = H - B - (H - B - 8) * f
        out.append(f'<line x1="{L}" x2="{W}" y1="{y:.1f}" y2="{y:.1f}" class="g"/><text x="{L - 6}" y="{y + 4:.1f}" text-anchor="end" class="t">{e(axis(mx * f))}</text>')
    for i, r in enumerate(rows):
        hgt = (H - B - 8) * value(r) / mx
        x = L + i * bw
        out.append(f'<rect x="{x + bw * 0.12:.1f}" y="{H - B - hgt:.1f}" width="{bw * 0.76:.1f}" height="{max(0, hgt):.1f}" class="b"><title>{e(label(r))}: {e(fmt(value(r)))}</title></rect>')
        if i % every == 0:
            out.append(f'<text x="{x + bw / 2:.1f}" y="{H - 6}" text-anchor="middle" class="t">{e(label(r))}</text>')
    out.append(f'<line x1="{L}" x2="{W}" y1="{H - B}" y2="{H - B}" class="a"/>')
    return '<div class="chart">' + "".join(out) + "</svg></div>"


def table(head, rows, wrap_cols=()):
    th = "".join(f'<th class="{"w" if i in wrap_cols else ""}">{e(h)}</th>' for i, h in enumerate(head))
    body = "".join("<tr>" + "".join(f'<td class="{"w" if i in wrap_cols else ""}">{c}</td>' for i, c in enumerate(r)) + "</tr>" for r in rows)
    return f'<div class="tw"><table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table></div>'


CSS = """
:root{color-scheme:light dark;--bg:#fbfaf7;--panel:#ffffff;--fg:#1f1e1c;--muted:#6b6862;--line:#e4e1da;--bar:#c96442;--grid:#ece9e2;--ok:#2f7d4f}
@media (prefers-color-scheme:dark){:root{--bg:#1b1a18;--panel:#24231f;--fg:#ece9e2;--muted:#a19d94;--line:#3a3833;--bar:#d97757;--grid:#2f2d29;--ok:#5fb383}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1120px;margin:0 auto;padding:32px 16px 48px;display:flex;flex-direction:column;gap:32px}
h1{font:400 34px/1.15 ui-serif,Georgia,"Times New Roman",serif;margin:0}
h2{font-size:18px;font-weight:600;margin:0 0 4px}
h3{font-size:15px;font-weight:600;margin:0}
.lede{color:var(--muted);margin:8px 0 0;max-width:70ch}.lede b{color:var(--fg)}
.cards{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}@media (max-width:700px){.cards{grid-template-columns:repeat(2,minmax(0,1fr))}}
.card,.act{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:16px;min-width:0}
.card{display:flex;flex-direction:column;gap:4px}
.lab,.sub,.note{font-size:12.5px;color:var(--muted)}
.big{font:400 30px/1.15 ui-serif,Georgia,serif;font-variant-numeric:tabular-nums}
.acts{display:grid;grid-template-columns:repeat(auto-fit,minmax(290px,1fr));gap:12px}
.act{display:flex;flex-direction:column;gap:8px}.act p{margin:0;color:var(--muted)}.act .do{color:var(--fg)}.act .imp{color:var(--fg);font-size:13px}.act .imp span{color:var(--muted)}
.two{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:24px}
.note{margin:0 0 12px;max-width:75ch}
.chart{overflow-x:auto}.chart svg{min-width:520px}
svg{width:100%;height:auto;display:block}
svg .b{fill:var(--bar)}svg .g{stroke:var(--grid)}svg .a{stroke:var(--line)}svg .t{fill:var(--muted);font-size:11px}
.tw{overflow-x:auto;border:1px solid var(--line);border-radius:10px}
table{width:100%;border-collapse:collapse;font-size:13px;font-variant-numeric:tabular-nums}
th,td{padding:8px 12px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
th{background:var(--panel);color:var(--muted);font-weight:600}
th:first-child,td:first-child{text-align:left}
td.w,th.w{white-space:normal;min-width:200px;text-align:left}
td ol{margin:0;padding-left:1.2em}td li{margin:2px 0}
.narrow{max-width:640px}
tbody tr:last-child td{border-bottom:none}
a{color:inherit}
details{color:var(--muted);font-size:13px}details summary{cursor:pointer;color:var(--fg);font-size:15px}
details li{margin:4px 0}
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--title", default="Coding agent delivery metrics")
    a = ap.parse_args()
    M = json.load(open(os.path.join(a.dir, "metrics.json")))
    k = M["kpis"]
    label = M["window"]["label"]
    days = max(1, (dt.datetime.fromisoformat(M["window"]["until"]) - dt.datetime.fromisoformat(M["window"]["since"])).days)
    cards = [
        ("PRs merged", num(k["prs_merged"]), f"of {k['prs_opened']} opened, {k['prs_linked']} traced to a session"),
        ("API-equivalent cost", money(k["cost_total"]), f"{big_tokens(k['tokens'])} tokens"),
        ("Cost per merged PR", money(k["cost_per_merged_pr"]), "mean, PRs traced to a session"),
        ("Your prompts", num(k["prompts"]), f"{k['sessions']} sessions, {k['active_hours']} agent-active hours"),
        ("First prompt to PR", hrs(k.get("first_prompt_to_pr_p50_h")), f"median; 90th percentile {hrs(k.get('first_prompt_to_pr_p90_h'))}"),
        ("Prompt to PR", hrs(k.get("prompt_to_pr_p50_h")), f"median from the last PR in the session; 90th {hrs(k.get('prompt_to_pr_p90_h'))}"),
        ("Agent time per prompt", mins(k["agent_min_p50"]), f"median; 90th percentile {mins(k['agent_min_p90'])}"),
        ("Your reply time", mins(k["reply_min_p50"]), f"median; 90th percentile {mins(k['reply_min_p90'])}"),
    ]
    cards_html = "".join(f'<div class="card"><span class="lab">{e(l)}</span><span class="big">{e(v)}</span><span class="sub">{e(s)}</span></div>' for l, v, s in cards)
    acts = "".join(f'<article class="act"><h3>{e(f["title"])}</h3><p>{e(f["finding"])}</p><p class="imp"><span>Impact: </span>{e(f.get("impact", ""))}</p><p class="do">{e(f["action"])}</p></article>' for f in M["findings"]) \
        or '<p class="note">No pattern crossed a threshold in this window.</p>'
    plan_rows = [[str(i + 1), e(f["title"]), "<ol>" + "".join(f"<li>{e(st)}</li>" for st in f.get("steps", [])) + "</ol>", e(f.get("target", ""))]
                 for i, f in enumerate(M["findings"]) if f.get("steps")]
    plan_html = table(["#", "Area", "Steps", "Check next run"], plan_rows, wrap_cols=(1, 2, 3)) if plan_rows else ""
    every = max(1, len(M["daily"]) // 10)
    daily_cost = bars(M["daily"], lambda r: r["day"][5:].replace("-", "/"), lambda r: r["cost"], money, "Cost per day", every=every)
    daily_merged = bars(M["daily"], lambda r: r["day"][5:].replace("-", "/"), lambda r: r["merged"], num, "PRs merged per day", every=every, axis=count)
    sub_chart = bars(M["subagents"], lambda r: r["kind"], lambda r: r["cost"], money, "Subagent cost by kind", horizontal=True)
    hour_rows = [dict(h=f"{i:02d}", n=n) for i, n in enumerate(M["hours"])]
    hours_chart = bars(hour_rows, lambda r: r["h"], lambda r: r["n"], num, "Prompts by hour of day", every=3, axis=count)
    repos = table(["Repo", "Merged", "Open to merge, median", "90th", "First prompt to PR, median", "Prompt to PR, median", "Prompts before PR", "Cost per PR, median", "Mean", "Fix commits after open", "PRs with 5+ fix commits", "Cost per 100 lines"],
                  [[e(r["repo"]), num(r["merged"]), hrs(r["merge_p50_h"]), hrs(r["merge_p90_h"]), hrs(r.get("first_prompt_to_pr_p50_h")), hrs(r["prompt_to_pr_p50_h"]), num(r["prompts_p50"]), money(r["cost_p50"]), money(r["cost_mean"]), num(r["fix_commits_p50"]), num(r["churn_prs"]), money(r["cost_per_100_lines"])] for r in M["repos"]])
    size = table(["Lines added", "PRs", "Cost, median", "Open to merge", "Fix commits after open"],
                 [[e(r["size"]), num(r["prs"]), money(r["cost_p50"]), hrs(r["merge_p50_h"]), num(r["fix_commits_p50"])] for r in M["size"]])
    top_prs = table(["PR", "Title", "Cost", "Lines added", "Fix commits", "Open to merge", "Prompts before PR"],
                    [[f'<a href="{e(r["url"])}">{e(r["pr"])}</a>', e(r["title"]), money(r["cost"]), num(r["lines"]), num(r["fix_commits"]), hrs(r["merge_h"]), num(r["prompts"])] for r in M["top_prs"]], wrap_cols=(1,))
    top_s = table(["Session", "Cost", "Of which subagents", "PRs", "Prompts", "Check-ins", "Subagents", "Compactions"],
                  [[e(r["title"]), money(r["cost"]), money(r["sub_cost"]), num(r["prs"]), num(r["prompts"]), num(r["checkins"]), num(r["subagents"]), num(r["compactions"])] for r in M["top_sessions"]], wrap_cols=(0,))
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(a.title)}</title><style>{CSS}</style></head><body><main>
<header><h1>{e(a.title)}</h1>
<p class="lede">{e(label)}: <b>{num(k['prs_merged'])}</b> PRs merged for about <b>{money(k['cost_total'])}</b> of API-equivalent usage, <b>{money(k['cost_per_merged_pr'])}</b> per merged PR. Subagents spent <b>{k['subagent_share']:.0%}</b> of it.</p></header>
<section class="cards">{cards_html}</section>
<section><h2>What to change</h2><p class="note">Each card is one pattern in the logs and the change it suggests.</p><div class="acts">{acts}</div></section>
<section><h2>Action plan</h2><p class="note">Concrete steps for each finding, with the number to check on the next run.</p>{plan_html}</section>
<section class="two"><div><h2>Daily spend</h2><p class="note">API-equivalent cost per day ({e(M['window']['tz'])}).</p>{daily_cost}</div>
<div><h2>PRs merged per day</h2><p class="note">All repos, by merge day.</p>{daily_merged}</div></section>
<section><h2>By repo</h2><p class="note">First prompt to PR runs from the first prompt of the session that opened the PR to the PR opening. Prompt to PR starts instead at the first prompt after that session's previous PR. Cost per PR splits a session's spend over the PRs it was working on at each moment.</p>{repos}</section>
<section class="two"><div><h2>Subagent spend by kind</h2><p class="note">Named agents are custom or teammate agents started by name.</p>{sub_chart}</div>
<div><h2>PR size against cost and churn</h2><p class="note">Medians per size band, merged PRs traced to a session.</p>{size}</div></section>
<section><h2>Most expensive PRs</h2>{top_prs}</section>
<section><h2>Most expensive sessions</h2>{top_s}</section>
<section><h2>When you prompt</h2><p class="note">Prompts by hour of day ({e(M['window']['tz'])}) over {days} days.</p><div class="narrow">{hours_chart}</div></section>
<details><summary>How these numbers were worked out</summary><ul>
<li>Source: Claude Code session logs on this machine ({k['sessions']} sessions, {k['subagent_runs']} subagent runs) and the author's PRs on GitHub. {M['coverage']['prs_without_session']} PRs have no logged session (another machine or tool), so they have no cost or prompt counts.</li>
<li>Cost is each API response's token counts at list prices from pricing.json, subagent and advisor calls included. It is what the usage would cost on the API, not what a subscription bills.</li>
<li>A prompt is a message you typed; background notifications ({k['notifications']}) are counted apart. Check-ins are short status questions matched by pattern.</li>
<li>A PR belongs to the session that first linked it. Work before it opens counts toward it; work while several PRs are open is split between them.</li>
<li>Agent time per prompt runs from your prompt to the agent's last reply before your next one. Active hours count gaps under 15 minutes.</li>
</ul></details>
</main></body></html>"""
    path = os.path.join(a.dir, "odometer.html")
    open(path, "w").write(page)
    print(path)


if __name__ == "__main__":
    main()
