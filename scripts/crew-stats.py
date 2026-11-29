#!/usr/bin/env python3
# pair-template: 0.55.0 prod
"""Compare crew-mode days with the preceding solo period of a PaiR project.

For each project, reads the Claude Code transcripts (~/.claude/projects/<slug>)
and the PaiR journal, splits activity into "avant" (solo) and "crew" (the given
dates), and prints a markdown table: sessions, incoming prompts, tool calls,
cross-session messages, output tokens, active hours, closed tickets and the
derived ratios (tokens per ticket, tickets per active hour, tickets per day),
plus the lines added/deleted by the code commits of the same days.

Cost is an API-price equivalent (not what a subscription pays): input, output,
cache writes (5 min x1.25, 1 h x2) and cache reads, per model, subagents
included. A second table splits it by model; --by-session lists each session
(turns, cache read/written, cost, turns per active hour, write/read ratio: a
high ratio means frequent context reloads).

Lines come from every local and remote branch except the PaiR tracker, without
merges, lockfiles, minified files or paths matching --exclude-path (e.g. a
legacy site imported in bulk). Unpushed work is counted.

Incoming prompts include text injected by a crew lead through tmux send-keys:
transcripts cannot tell it apart from user typing.

By default "crew" = every session active on the given dates, i.e. the whole project those days.
--sessions ID,ID restricts "crew" to the crew's own sessions (cost summed per session, per model);
tickets are then those closed by those sessions (journal field agent_session when present, otherwise
during their active time: approximate), and the line counts
stay date-based (commits cannot be tied to a session).

Usage:
    python3 crew-stats.py --crew /path/to/repo=2026-10-26,2026-10-27 [--crew ...] [--sessions ID,ID]
                          [--since 2026-09-27] [--gap 600] [--exclude-path REGEX ...] [--by-session] [--save FILE]
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

TRANSCRIPTS = Path.home() / ".claude" / "projects"
GENERATED = re.compile(r"(lock(\.json|\.yaml)?|\.lock|\.map)$|\.min\.")
# $/MTok input, output, cache-read multiplier (claude-api skill, cached 2026-10-06). Haiku 5.5: rate for prompts <= 100K.
PRICES = {"claude-fable-5": (10, 50, .025), "claude-opus-5-5": (4, 20, .05), "claude-opus-5": (5, 25, .1),
          "claude-opus-4": (5, 25, .1), "claude-sonnet-5": (2, 10, .1), "claude-sonnet-4-6": (3, 15, .1),
          "claude-haiku-5-5": (.1, .5, .1), "claude-haiku-4-5": (1, 5, .1)}


def cost(model: str, u: dict) -> float | None:
    price = next((v for k, v in sorted(PRICES.items(), key=lambda kv: -len(kv[0])) if model.startswith(k)), None)
    if not price:
        return None
    inp, out, read = price
    cw = u.get("cache_creation") or {}
    w1h = cw.get("ephemeral_1h_input_tokens", 0)
    w5m = u.get("cache_creation_input_tokens", 0) - w1h
    return (inp * (u.get("input_tokens", 0) + 1.25 * w5m + 2 * w1h + read * u.get("cache_read_input_tokens", 0))
            + out * u.get("output_tokens", 0)) / 1e6


def slug(repo: Path) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", str(repo))  # Claude Code slug: every non-alphanumeric becomes "-"


def incoming_text(content) -> str:
    if isinstance(content, list):
        content = " ".join(x.get("text", "") for x in content if x.get("type") == "text")
    return (content or "").strip()


def lines(repo: Path, crew: set[str], since: str, skip: re.Pattern | None) -> dict:
    # --exclude must precede the ref option it filters.
    out = subprocess.run(["git", "-C", str(repo), "log", "--exclude=*pair-tracker*", "--branches", "--exclude=*pair-tracker*",
                          "--remotes", "--no-merges", f"--since={since}", "--date=short", "--format=@%ad", "--numstat"],
                         capture_output=True, text=True).stdout
    per, cur = defaultdict(lambda: [0, 0]), None
    for line in out.splitlines():
        if line.startswith("@"):
            cur = per["crew" if line[1:] in crew else "avant"]
            continue
        parts = line.split("\t")
        if len(parts) == 3 and parts[0] != "-" and not GENERATED.search(parts[2]) and not (skip and skip.search(parts[2])):
            cur[0] += int(parts[0])
            cur[1] += int(parts[1])
    return per


def group(t: str, sid: str, crew: set[str], sids: list[str]) -> str | None:
    """"crew" or "avant"; None = ignored (non-listed session on a crew day, with --sessions)."""
    if sids:
        if any(sid.startswith(x) for x in sids):
            return "crew"
        return None if t[:10] in crew else "avant"
    return "crew" if t[:10] in crew else "avant"


def scan(repo: Path, crew: set[str], since: str, gap: int, skip: re.Pattern | None, sids: list[str]) -> dict:
    per = defaultdict(lambda: {"sessions": [], "tokens": 0, "stamps": [], "days": set(), "cread": 0, "cwrite": 0,
                               "cost": 0.0, "models": Counter(), "unpriced": set(), "unlisted": []})
    seen, by_id = set(), {}
    root = TRANSCRIPTS / slug(repo)
    # Main transcripts first, so subagent costs find their parent session.
    for f in [*root.glob("*.jsonl"), *root.glob("*/subagents/*.jsonl")]:
        sub = f.parent.name == "subagents"
        s = by_id.get(f.parent.parent.name) if sub else None
        s = s or {"id": f.stem, "title": "", "prompts": 0, "pmsg": 0, "tools": 0, "start": None, "turns": 0,
                  "cread": 0, "cwrite": 0, "cost": 0.0, "models": Counter(), "stamps": [],
                  "by": defaultdict(lambda: {"cost": 0.0, "cread": 0, "cwrite": 0, "turns": 0, "stamps": []})}
        by_id.setdefault(s["id"], s)
        for line in open(f):
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("type") == "ai-title" and not sub:  # carries no timestamp
                s["title"] = e.get("aiTitle") or s["title"]
            t = e.get("timestamp")
            if not t or t[:10] < since:
                continue
            g = group(t, s["id"], crew, sids)
            if g is None:
                continue
            p = per[g]
            s["start"] = s["start"] or t[:10]
            p["stamps"].append(datetime.fromisoformat(t.replace("Z", "+00:00")).timestamp())
            p["days"].add(t[:10])
            m = e.get("message") or {}
            b = s["by"][g]  # metrics of the session INSIDE this group only (same bounds as the group totals)
            if not sub:
                s["stamps"].append(p["stamps"][-1])
                b["stamps"].append(p["stamps"][-1])
            if e.get("type") == "user" and not e.get("isMeta") and not sub:
                c = incoming_text(m.get("content"))
                if "<pair-message" in c:
                    s["pmsg"] += 1
                elif c and c[0] not in "<#[":
                    s["prompts"] += 1
            elif e.get("type") == "assistant" and m.get("id") not in seen:
                seen.add(m.get("id"))
                u, model = m.get("usage") or {}, m.get("model") or "?"
                p["tokens"] += u.get("output_tokens", 0)
                s["tools"] += sum(1 for x in m.get("content") or [] if isinstance(x, dict) and x.get("type") == "tool_use")
                if model == "<synthetic>":
                    continue
                c = cost(model, u)
                if c is None:
                    p["unpriced"].add(model)
                    c = 0.0
                s["turns"] += not sub
                b["turns"] += not sub
                for d in (p, s, b):
                    d["cread"] += u.get("cache_read_input_tokens", 0)
                    d["cwrite"] += u.get("cache_creation_input_tokens", 0)
                    d["cost"] += c
                    if "models" in d:
                        d["models"][model] += c
    # A session is listed in EVERY group where it has events (a session straddling two days or two groups shows in both,
    # with the cost of that group only); one without any incoming prompt is kept apart so the gap stays visible.
    for s in by_id.values():
        for g in s["by"]:
            if s["prompts"] + s["pmsg"]:
                per[g]["sessions"].append(s)
            else:
                per[g]["unlisted"].append(s)
    # `pair journal --since` does not filter: filter the window here.
    out = subprocess.run(["pair", "-C", str(repo), "journal", "--last", "100000", "--json"], capture_output=True, text=True).stdout
    journal = [e for e in json.loads(out or "[]") if e["ts"][:10] >= since]
    # Only tickets closed with a commit summary: bulk closures (epic cleanup) carry none.
    with_commits = {e.get("ref") for e in journal if e["action"] == "comment_added" and "Commits" in (e.get("summary") or "")}
    # With --sessions: closure entries carry no session id, so a closure is "crew" when it falls inside the
    # active time of a listed session (approximation: a non-listed session running at the same time is counted).
    windows = []
    # Stamps of ALL listed sessions sorted together: merging per session left the windows unordered and shrank them.
    for x in sorted(x for s in per["crew"]["sessions"] if sids for x in s["by"]["crew"]["stamps"]):
        if windows and x - windows[-1][1] <= gap:
            windows[-1][1] = x
        else:
            windows.append([x, x])

    def closed_group(e: dict) -> str | None:
        ts = e["ts"]
        if not sids:
            return "crew" if ts[:10] in crew else "avant"
        if e.get("agent_session"):  # exact attribution (pair-0d3q); older entries fall back to the time window
            if any(e["agent_session"].startswith(x) for x in sids):
                return "crew"
            return None if ts[:10] in crew else "avant"
        t = datetime.fromisoformat(ts).replace(tzinfo=timezone.utc).timestamp()  # journal timestamps are UTC
        if any(a <= t <= b + gap for a, b in windows):
            return "crew"
        return None if ts[:10] in crew else "avant"
    # Closures: issue_closed, or a status change to closed (pair update --status closed). One count per ticket and group.
    is_closure = lambda e: e["action"] == "issue_closed" or (
        e["action"] == "status_changed" and (e.get("summary") or "").rstrip().endswith("closed"))
    closed = Counter(g for g, _ in {(closed_group(e), e.get("ref")) for e in journal
                                    if is_closure(e) and e.get("ref") in with_commits})
    added = lines(repo, crew, since, skip)
    for k, p in per.items():
        p["added"], p["deleted"] = added[k]
        st = sorted(p["stamps"])
        p["hours"] = sum(b - a for a, b in zip(st, st[1:]) if b - a <= gap) / 3600
        p["closed"] = closed[k]
    return per, by_id


def row(label: str, p: dict) -> str:
    ss = p["sessions"]
    prompts = sum(s["prompts"] for s in ss) or 1
    closed, hours, days = p["closed"], p["hours"], len(p["days"]) or 1
    med = statistics.median(s["prompts"] for s in ss) if ss else 0
    return (f"| {label} | {len(ss)} | {med:.0f} | {sum(s['tools'] for s in ss) / prompts:.1f} | "
            f"{sum(s['pmsg'] for s in ss)} | {p['tokens'] / 1e3:.0f}k | {hours:.1f} | {closed} | "
            f"{p['tokens'] / max(closed, 1) / 1e3:.0f}k | {closed / hours if hours else 0:.1f} | {closed / days:.1f} | "
            f"+{p['added']} / -{p['deleted']} | {p['added'] / hours if hours else 0:.0f} | {p['added'] / max(closed, 1):.0f} | "
            f"{p['cread'] / 1e6:.1f}M | {p['cwrite'] / 1e6:.1f}M | ${p['cost']:.0f} | ${p['cost'] / max(closed, 1):.1f} |")


def active_hours(stamps: list[float], gap: int) -> float:
    st = sorted(stamps)
    return sum(b - a for a, b in zip(st, st[1:]) if b - a <= gap) / 3600


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--crew", action="append", required=True, help="REPO=DATE[,DATE...] (crew days, YYYY-MM-DD)")
    ap.add_argument("--since", help="start of the solo baseline (default: 30 days before the first crew day)")
    ap.add_argument("--gap", type=int, default=600, help="pauses longer than this many seconds are not active time")
    ap.add_argument("--exclude-path", action="append", default=[], help="regex of paths left out of the line count (repeatable)")
    ap.add_argument("--save", help="also write the report to this file (transcripts are purged after 30 days)")
    ap.add_argument("--sessions", help="comma-separated transcript session IDs (prefixes ok) of the crew (lead + satellites): only these "
                    "count as \"crew\", other sessions of the crew days are ignored")
    ap.add_argument("--by-session", action="store_true", help="also list each session of the crew days")
    args = ap.parse_args()
    out = []

    def emit(line: str) -> None:
        print(line)
        out.append(line)
    skip = re.compile("|".join(f"(?:{x})" for x in args.exclude_path)) if args.exclude_path else None
    specs = [(Path(r).expanduser().resolve(), set(d.split(","))) for r, d in (c.split("=", 1) for c in args.crew)]
    sids = [x for x in (args.sessions or "").split(",") if x]
    for repo, _ in specs:
        if not (TRANSCRIPTS / slug(repo)).is_dir():
            ap.error(f"{repo}: no transcripts in {TRANSCRIPTS / slug(repo)} (--crew expects the repo PATH, e.g. /Users/me/dev/proj=2026-11-02)")
    since = args.since or str(date.fromisoformat(min(min(d) for _, d in specs)) - timedelta(days=30))
    emit("| Groupe | Sessions | Prompts entrants / session (médiane) | Outils / prompt | Messages cross-session | Tokens sortie | Heures actives | Tickets fermés (avec commits) | Tokens / ticket | Tickets / h | Tickets / jour | Lignes +/- | Lignes + / h | Lignes + / ticket | Cache lu | Cache écrit | Coût ≈ | Coût / ticket |")
    emit("|" + "---|" * 18)
    scans = [(repo, *scan(repo, crew, since, args.gap, skip, sids)) for repo, crew in specs]
    for repo, per, _ in scans:
        for k in ("avant", "crew"):
            if k in per:
                emit(row(f"{repo.name} {k}", per[k]))
    emit("\n| Groupe | Coût par modèle |\n|---|---|")
    for repo, per, _ in scans:
        for k in ("avant", "crew"):
            if k in per:
                ms = " · ".join(f"{m.removeprefix('claude-')} ${c:.0f}" for m, c in per[k]["models"].most_common())
                emit(f"| {repo.name} {k} | {ms} |")
                if per[k]["unpriced"]:
                    emit(f"| | sans tarif (compté 0) : {', '.join(sorted(per[k]['unpriced']))} |")
    # Reconciliation: the group total vs the sessions listed below it.
    emit("\n| Rapprochement | Coût groupe | Sessions listées | Sessions sans prompt | À cheval sur 2 groupes |\n|---|---|---|---|---|")
    for repo, per, _ in scans:
        for k in ("avant", "crew"):
            if k not in per:
                continue
            listed = sum(s["by"][k]["cost"] for s in per[k]["sessions"])
            unl = per[k]["unlisted"]
            both = [s["id"][:8] for s in per[k]["sessions"] if len(s["by"]) > 1]
            emit(f"| {repo.name} {k} | ${per[k]['cost']:.0f} | ${listed:.0f} ({len(per[k]['sessions'])}) | "
                 f"${sum(s['by'][k]['cost'] for s in unl):.0f} ({len(unl)}) | {', '.join(both) or '-'} |")
    # --sessions: every requested prefix must match exactly one session, otherwise the totals are not the crew's.
    if sids:
        for (repo, per, ids), (_, crew_days) in zip(scans, specs):
            matched = {i for i in ids if any(i.startswith(x) for x in sids)}
            emit(f"\n{repo.name}: {len(sids)} identifiants demandés, {len(matched)} sessions trouvées.")
            for x in sids:
                hit = sorted(i for i in ids if i.startswith(x))
                if len(hit) != 1:
                    emit(f"ATTENTION identifiant `{x}` : {len(hit)} correspondance(s) {', '.join(h[:12] for h in hit) or '(aucune)'}")
            for ss in per.get("crew", {}).get("sessions", []):
                if ss["start"] not in crew_days:
                    emit(f"ATTENTION session {ss['id'][:8]} commence le {ss['start']} (hors jours de crew {', '.join(sorted(crew_days))}), "
                         f"coût ${ss['by']['crew']['cost']:.0f} compté dans le groupe crew")
    if args.by_session:
        emit("\n| Session | Titre | Début | Modèles | Appels | Appels / h | Cache lu | Cache écrit | Écrit / lu | Coût ≈ |")
        emit("|" + "---|" * 10)
        for repo, per, _ in scans:
            for s in sorted(per.get("crew", {}).get("sessions", []), key=lambda s: -s["by"]["crew"]["cost"]):
                b = s["by"]["crew"]
                h = active_hours(b["stamps"], args.gap)
                emit(f"| {s['id'][:8]} | {s['title'][:40]} | {s['start']} | "
                      f"{', '.join(m.removeprefix('claude-') for m in s['models'])} | {b['turns']} | "
                      f"{b['turns'] / h if h else 0:.0f} | {b['cread'] / 1e6:.1f}M | {b['cwrite'] / 1e6:.1f}M | "
                      f"{b['cwrite'] / b['cread'] if b['cread'] else 0:.0%} | ${b['cost']:.1f} |")

    if args.save:
        Path(args.save).write_text("\n".join(out) + "\n")


if __name__ == "__main__":
    main()
