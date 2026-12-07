---
name: odometer
description: Reads the miles your coding agent put on. Mines Claude Code session logs and your GitHub pull requests to measure delivery - cost and tokens per PR, prompt to PR time, interventions per PR, PR open to merge time, rework after opening, subagent spend, check-in prompts, agent wait versus your wait - and turns the patterns into ranked, actionable findings in a self-contained HTML report. Use for "odometer", "how am I using Claude Code", "agent metrics", "cost per PR", "tokens per PR", "prompt to PR", "how many interventions", "time to merge", "analyze my Claude logs", "where does my agent spend go", "AI coding productivity report", or a weekly or sprint retro on agent-assisted work. Needs Python 3 and the gh CLI, signed in.
---

# Odometer: what your coding agent actually delivered

Odometer reads two things you already have, the Claude Code session logs in `~/.claude/projects` and your pull requests on GitHub, and answers the questions people guess at: what a merged PR costs, how much steering it took, where the waiting happens, and what to change. The output is one HTML page with headline cards, a "What to change" section, charts and tables. The bundled scripts do the counting; your job is to run them, check the numbers make sense, and sharpen the findings.

## 1. Scope

- Window: default the last 14 days. Take "this sprint", "last month" or explicit dates from the request.
- Author: default `@me`. Another person's PRs make sense only with their own logs.
- Timezone for days and hours: the user's, if you know it (`--tz +09:00`); otherwise the machine's.
- Repo focus: all repos by default; `--project <text>` limits the logs to project folders whose path contains the text.

## 2. Run

```bash
S=<this skill's folder>/scripts
OUT=$(mktemp -d)/odometer          # keep outputs outside any repository
python3 $S/collect.py --days 14 --out $OUT            # or --since 2026-11-23
python3 $S/prs.py --since <same date as collect> --out $OUT
python3 $S/metrics.py --dir $OUT --tz +09:00
python3 $S/report.py --dir $OUT --title "Claude Code delivery metrics"
```

`collect.py` prints the sessions and subagent runs it read and any model it had to price with the default; add missing models to `scripts/pricing.json` and rerun. `prs.py` needs `gh auth status` to be green. Each step writes JSON into `$OUT`: `sessions.json`, `prs.json`, `metrics.json`, then `odometer.html`.

## 3. Check before you report

Numbers that look wrong usually are. Before presenting:

- **Coverage.** `metrics.json` → `coverage.prs_without_session`. PRs opened from another machine, another agent or by hand have no session, so they have no cost or prompt counts. Say how many.
- **Cost sanity.** Some logs carry a `cost-state` record, Claude Code's own running total, written now and then. For a session that lies wholly inside the window it can only trail the computed figure. A computed cost well below it means a model is missing from `pricing.json`.
- **Outliers.** Open the top PRs and sessions. A $500 PR with 0 prompts usually belongs to a long-running agent session that opened many PRs; say so rather than calling the PR expensive.
- **Thresholds.** Findings appear only past a threshold (see the table below). If the user expected one that is missing, report the number anyway.

## 4. Present

1. Open the report (`open $OUT/odometer.html` on macOS) or publish it where the user shares things: an artifact or dashboard tool, a wiki page, a docs folder. Read it before sharing: it contains PR titles and session titles, which can be internal.
2. In chat, give: the headline line (PRs merged, cost, cost per merged PR, subagent share), a short table of the user's sample metrics by repo, and the findings as a numbered list of "pattern, number, change". Keep caveats to one line each: API-equivalent cost, coverage.
3. Offer the next step that fits: rerun on another window, compare two windows, or a scheduled weekly run.

## Metrics

| Metric | How it is counted |
|---|---|
| Cost | Every API response's tokens (input, output, cache read, 5 minute and 1 hour cache writes) at `pricing.json` list prices, including subagent and advisor calls. It is what the usage would cost on the API, not what a subscription bills. |
| Cost and tokens per PR | A PR belongs to the session that first linked it (Claude Code writes a `pr-link` record). Spend before a PR opens counts toward it; spend while several of the session's PRs are open is split evenly between them. Spend with no PR to go to is unattributed. |
| Prompt to PR | From the first prompt after the session's previous PR to this PR's creation. |
| Prompts before PR (interventions) | Your typed prompts in that same stretch. Background task notifications are not prompts. |
| Open to merge | GitHub `createdAt` to `mergedAt`. |
| Fix commits after open | Commits dated after the PR opened: review rounds and CI fixes. |
| Check-ins | Short status prompts ("status?", "done?", "what's next") matched by pattern. |
| Corrections | Prompts with "no", "wrong", "instead", "revert" and similar near the start. A rough signal only. |
| Agent time per prompt | From your prompt to the agent's last reply before your next prompt. |
| Your reply time | From that last reply to your next prompt, when under 12 hours. |
| Active hours | Time with activity gaps under 15 minutes, summed per session; parallel sessions add up. |
| Approvals before and after merge | First human approval (not the author, not a bot) against the merge time. |
| Subagent kinds | `fork` (inherits the conversation), built-in types (general-purpose, Explore, ...) and "named agents" (custom or teammate agents started by name). |

## Findings and their thresholds

`metrics.py` writes a finding only when the pattern is strong enough to act on. Tune the numbers in the script for a team.

| Finding | Fires when | Suggested change |
|---|---|---|
| Subagents are most of the bill | subagent share ≥ 40% | Fresh agents with a tight brief for side tasks; forks only for full-context work |
| Big PRs churn | median fix commits of 2,000+ line PRs ≥ 2 × (small PRs + 1) | Stacked PRs of a few hundred lines |
| Status check-ins | ≥ 5% of prompts | Notifications or a status line |
| A few long sessions carry the cost | top two sessions ≥ 35% of cost | A fresh session per ticket or stack |
| Approvals after merge | more after than before, at least 5 | Hold risky PRs for approval |
| Agent waits on long runs | ≥ 20 turns over 30 min while your median reply < 5 min | Run the next task in parallel |
| Many corrections | ≥ 10% of prompts | Constraints up front, plan before code |
| Tool calls fail often | error rate ≥ 5% or ≥ 50 denials | Allow-list the safe commands, fix the failing ones |

When you add a finding of your own from the data (for example a model mix that costs more than it needs to), give it the same shape: title, the number, the change.

## Customize

- `scripts/pricing.json`: per-model prices. Unknown models use `_default` and are listed after `collect.py` runs.
- `metrics.py`: `BOTS` (review logins that are not people), `BUILTIN_KINDS`, size bands, thresholds, `--repos N` named repos before "other".
- `report.py --title`: the page title. The look follows the reader's light or dark theme; colors are CSS variables at the top of `CSS`.

## Privacy

- `collect.py` keeps no prompt text: only each prompt's time, length and check-in or correction flag.
- The report shows PR titles, links and session titles. Strip or rename them before sharing outside the team.
- Everything runs locally; the only network call is `gh` reading your own PRs.

## Limits

- Claude Code logs only. Other agents' logs (Codex, Cursor) need their own collector writing the same `sessions.json` shape; `metrics.py` and `report.py` then work unchanged.
- Logs live per machine. Run on each machine and compare, or merge the `sessions.json` files.
- Pattern-matched signals (check-ins, corrections) are approximate. Present them as rough counts.
