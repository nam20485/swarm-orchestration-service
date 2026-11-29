#!/usr/bin/env python3
# pair-template: 0.55.0 prod
"""check-memory-size.py : taille des fichiers chargés en contexte (lecture seule).

Mesure, sous un dossier racine (par défaut le dossier personnel) :
  - .claude/CLAUDE.md             (global, lu à chaque session)
  - .claude/model-rules.md        (lu au démarrage sur consigne)
  - .claude/rules-on-demand/*.md  (premier niveau, chargés à la demande)
  - .claude/projects/*/memory/MEMORY.md  (un par projet découvert)

Statuts : OK, ALERTE (>= 90 % d'un plafond), DEPASSE (> 100 %), ABSENT, ILLISIBLE.
Avertissement non bloquant : code de sortie 0, sauf --strict (1 si DEPASSE).
N'écrit rien : uniquement la sortie standard. Tokens bruts = octets / 4.

Usage : python3 check-memory-size.py [--root DIR] [--strict]
"""
import argparse
import sys
from pathlib import Path

# Plafonds retenus (pair-53ro). (lignes, octets) ; None = non mesuré.
LIMITS = {
    "claude": (330, 30000),
    "model-rules": (None, 12000),
    "memory": (120, 16000),
    "rule": (None, 16384),  # au-delà, PaiR ignore le fichier
}
RULES_TOTAL_BYTES = 32768
ALERT_RATIO = 0.9


def measure(path):
    """(lignes, octets) d'un fichier, ou None s'il est illisible."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    return data.count(b"\n"), len(data)


def status_for(lines, size, limits):
    max_lines, max_bytes = limits
    ratios = []
    if max_lines:
        ratios.append(lines / max_lines)
    if max_bytes:
        ratios.append(size / max_bytes)
    ratio = max(ratios) if ratios else 0.0
    if ratio > 1.0:
        return ratio, "DEPASSE"
    if ratio >= ALERT_RATIO:
        return ratio, "ALERTE"
    return ratio, "OK"


def row(label, path, kind):
    """Une ligne de rapport : (label, lignes, octets, ratio, statut)."""
    if not path.exists():
        return (label, None, None, None, "ABSENT")
    m = measure(path)
    if m is None:
        return (label, None, None, None, "ILLISIBLE")
    lines, size = m
    ratio, status = status_for(lines, size, LIMITS[kind])
    return (label, lines, size, ratio, status)


def collect(root):
    base = root / ".claude"
    rows = [
        row("CLAUDE.md global", base / "CLAUDE.md", "claude"),
        row("model-rules.md", base / "model-rules.md", "model-rules"),
    ]
    rules_dir = base / "rules-on-demand"
    total = 0
    found = False
    if rules_dir.is_dir():
        for f in sorted(rules_dir.glob("*.md")):
            if not f.is_file():
                continue
            r = row("rules-on-demand/" + f.name, f, "rule")
            rows.append(r)
            if r[2] is not None:
                total += r[2]
                found = True
    if found:
        ratio = total / RULES_TOTAL_BYTES
        status = "DEPASSE" if ratio > 1.0 else "ALERTE" if ratio >= ALERT_RATIO else "OK"
        rows.append(("rules-on-demand (total)", None, total, ratio, status))
    projects = base / "projects"
    if projects.is_dir():
        for mem in sorted(projects.glob("*/memory/MEMORY.md")):
            rows.append(row("MEMORY.md " + mem.parent.parent.name, mem, "memory"))
    return rows


def render(rows):
    out = []
    head = f"{'fichier':<64} {'lignes':>6} {'octets':>8} {'tok~':>6} {'plafond':>8}  statut"
    out.append(head)
    out.append("-" * len(head))
    for label, lines, size, ratio, status in rows:
        label = label if len(label) <= 64 else "..." + label[-61:]
        ln = "-" if lines is None else str(lines)
        sz = "-" if size is None else str(size)
        tk = "-" if size is None else str(size // 4)
        pc = "-" if ratio is None else f"{ratio * 100:.1f}%"
        out.append(f"{label:<64} {ln:>6} {sz:>8} {tk:>6} {pc:>8}  {status}")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Taille des fichiers mémoire chargés en contexte.")
    ap.add_argument("--root", default=str(Path.home()), help="dossier racine (défaut : dossier personnel)")
    ap.add_argument("--strict", action="store_true", help="code de sortie 1 si un fichier dépasse son plafond")
    args = ap.parse_args(argv)
    rows = collect(Path(args.root))
    print(render(rows))
    over = [r for r in rows if r[4] == "DEPASSE"]
    alert = [r for r in rows if r[4] == "ALERTE"]
    print(f"\n{len(over)} dépassement(s), {len(alert)} alerte(s). Tokens bruts = octets / 4 (réel estimé x1,5).")
    return 1 if (args.strict and over) else 0


if __name__ == "__main__":
    sys.exit(main())
