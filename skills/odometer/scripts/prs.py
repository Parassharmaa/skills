#!/usr/bin/env python3
"""Fetch the pull requests an author opened since a date, with timing, size, commits and reviews.

Usage: prs.py --since YYYY-MM-DD [--author @me] --out DIR      (needs the gh CLI, signed in)
"""
import argparse, json, os, subprocess

Q = """query($q:String!,$after:String){search(query:$q,type:ISSUE,first:50,after:$after){pageInfo{hasNextPage endCursor}
nodes{... on PullRequest{number title url state isDraft createdAt mergedAt closedAt additions deletions changedFiles
author{login} repository{nameWithOwner} comments{totalCount}
reviewThreads(first:100){totalCount nodes{isResolved}}
reviews(first:50){nodes{author{login} state submittedAt}}
commits(first:100){totalCount nodes{commit{committedDate}}}}}}}"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", required=True)
    ap.add_argument("--author", default="@me")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    nodes, after = [], None
    while True:
        args = ["gh", "api", "graphql", "-f", f"query={Q}", "-f", f"q=author:{a.author} is:pr created:>={a.since}"]
        if after:
            args += ["-f", f"after={after}"]
        r = json.loads(subprocess.check_output(args))["data"]["search"]
        nodes += [n for n in r["nodes"] if n]
        if not r["pageInfo"]["hasNextPage"]:
            break
        after = r["pageInfo"]["endCursor"]
    os.makedirs(a.out, exist_ok=True)
    json.dump(nodes, open(os.path.join(a.out, "prs.json"), "w"))
    print(f"{len(nodes)} PRs by {a.author} since {a.since}")


if __name__ == "__main__":
    main()
