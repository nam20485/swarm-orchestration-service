#!/usr/bin/env python3
# pair-template: 0.55.0 prod
"""
Build project - universal build script for Claude Code sessions.

Auto-detects project type and runs the appropriate build steps.
Captures output and returns a compact summary to minimize token usage.

Supported project types:
- Nuxt/Vue (pnpm generate)
- Rust/Tauri (cargo build)
- Combined Nuxt + Tauri

Usage:
    python3 ~/.claude/scripts/build-project.py              # Auto-detect & build all (debug)
    python3 ~/.claude/scripts/build-project.py --dev         # Launch app in dev mode (tauri dev)
    python3 ~/.claude/scripts/build-project.py --prod        # Production build (DMG/installer)
    python3 ~/.claude/scripts/build-project.py --intel       # Production DMG for macOS Intel (cross-compiled)
    python3 ~/.claude/scripts/build-project.py --frontend    # Frontend only
    python3 ~/.claude/scripts/build-project.py --backend     # Backend (Rust) only
    python3 ~/.claude/scripts/build-project.py --release     # Release build
    python3 ~/.claude/scripts/build-project.py --check       # Type-check only, no build
    python3 ~/.claude/scripts/build-project.py --strict-warnings  # List every cargo warning, exit 1 if any
    python3 ~/.claude/scripts/build-project.py -C /path      # Specify project dir
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

# ---------------------------------------------------------------------------
# Ensure cargo/rustup are in PATH (not always inherited in subprocess)
# ---------------------------------------------------------------------------
_cargo_bin = Path.home() / ".cargo" / "bin"
if _cargo_bin.is_dir() and str(_cargo_bin) not in os.environ.get("PATH", ""):
    os.environ["PATH"] = f"{_cargo_bin}:{os.environ.get('PATH', '')}"

# ---------------------------------------------------------------------------
# ANSI colors
# ---------------------------------------------------------------------------
GREEN = "\033[32m"
YELLOW = "\033[33m"
RED = "\033[31m"
CYAN = "\033[36m"
BOLD = "\033[1m"
DIM = "\033[2m"
RESET = "\033[0m"


# ---------------------------------------------------------------------------
# Project detection
# ---------------------------------------------------------------------------

def detect_project(project_dir: Path) -> dict:
    """Detect project type and available build targets."""
    info = {
        "dir": str(project_dir),
        "has_nuxt": (project_dir / "nuxt.config.ts").exists() or (project_dir / "nuxt.config.js").exists(),
        "has_tauri": (project_dir / "src-tauri" / "Cargo.toml").exists(),
        "has_cargo": (project_dir / "Cargo.toml").exists(),
        "has_package_json": (project_dir / "package.json").exists(),
        "has_node_modules": (project_dir / "node_modules").exists(),
        "pkg_manager": "pnpm",  # default
    }

    # Detect package manager
    if (project_dir / "pnpm-lock.yaml").exists():
        info["pkg_manager"] = "pnpm"
    elif (project_dir / "yarn.lock").exists():
        info["pkg_manager"] = "yarn"
    elif (project_dir / "bun.lockb").exists():
        info["pkg_manager"] = "bun"
    elif (project_dir / "package-lock.json").exists():
        info["pkg_manager"] = "npm"

    # Determine project type
    if info["has_nuxt"] and info["has_tauri"]:
        info["type"] = "nuxt-tauri"
    elif info["has_nuxt"]:
        info["type"] = "nuxt"
    elif info["has_tauri"]:
        info["type"] = "tauri"
    elif info["has_cargo"]:
        info["type"] = "rust"
    elif info["has_package_json"]:
        info["type"] = "node"
    else:
        info["type"] = "unknown"

    return info


# ---------------------------------------------------------------------------
# Warning analysis
# ---------------------------------------------------------------------------

# Cargo's per-crate recap ("warning: `x` (bin "x") generated 2 warnings ...") is not a warning.
_WARN_SUMMARY = re.compile(r"^warning: .*generated \d+ warnings?\b")
_WARN_SUMMARY_COUNT = re.compile(r"^warning: .*generated (\d+) warnings?\b(?:.*?\((\d+) duplicates?\))?")
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_WARN_LOCATION = re.compile(r"^\s*-->\s+(.+?):(\d+):(\d+)\s*$")


def strip_ansi(text: str) -> str:
    return _ANSI.sub("", text)


def expected_warning_count(text: str) -> int | None:
    """Total announced by cargo's recap lines (duplicates are shown once), None without recap."""
    total = None
    for line in strip_ansi(text).splitlines():
        m = _WARN_SUMMARY_COUNT.match(line)
        if m:
            total = (total or 0) + int(m.group(1)) - int(m.group(2) or 0)
    return total


def parse_warnings(text: str, prefix: str = "") -> list[dict]:
    """Warnings of a cargo output: one {"location", "message"} per line STARTING with `warning:`.

    The recap line is skipped. The location comes from the next ` --> path:line:col`
    line (before the next warning); `prefix` is the cargo cwd relative to the project
    root (`src-tauri/` for Tauri), so the path is relative to the project root.
    """
    items: list[dict] = []
    pending: dict | None = None
    for line in strip_ansi(text).splitlines():
        if line.startswith("warning:"):
            pending = None
            if _WARN_SUMMARY.match(line):
                continue
            pending = {"location": "(sans position)", "message": line[len("warning:"):].strip()}
            items.append(pending)
            continue
        m = _WARN_LOCATION.match(line)
        if m and pending is not None and pending["location"] == "(sans position)":
            path = m.group(1).replace("\\", "/")
            if not os.path.isabs(path) and not re.match(r"^[A-Za-z]:/", path):
                path = prefix + path
            pending["location"] = f"{path}:{m.group(2)}"
    return items


def format_warning(item: dict) -> str:
    return f"{item['location']} : warning: {item['message']}"


# ---------------------------------------------------------------------------
# Build steps
# ---------------------------------------------------------------------------

def run_step(label: str, cmd: list[str], cwd: str, timeout: int = 600, env: dict | None = None,
             warn_prefix: str = "") -> dict:
    """Run a build step, capture output, return summary."""
    print(f"{CYAN}{BOLD}▸ {label}{RESET}", flush=True)
    start = time.time()
    if cmd and cmd[0] == "cargo":
        # ANSI codes in front of `warning:` would hide every warning (belt and braces with strip_ansi)
        env = {**(os.environ if env is None else env), "CARGO_TERM_COLOR": "never"}

    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            cwd=cwd,
            timeout=timeout,
            env=env,
        )
        elapsed = time.time() - start
        success = result.returncode == 0

        # Extract only error/warning lines for compact output
        stderr_lines = result.stderr.strip().split("\n") if result.stderr.strip() else []
        stdout_lines = result.stdout.strip().split("\n") if result.stdout.strip() else []

        errors = [l for l in stderr_lines if "error" in l.lower() and "warning" not in l.lower()]
        combined = result.stderr + "\n" + result.stdout
        warning_items = parse_warnings(combined, warn_prefix)
        expected = expected_warning_count(combined)

        if success:
            print(f"  {GREEN}✓ OK{RESET} {DIM}({elapsed:.1f}s){RESET}")
        else:
            print(f"  {RED}✗ FAILED{RESET} {DIM}({elapsed:.1f}s){RESET}")
            # Show last 20 lines of output for debugging
            all_output = (result.stdout + "\n" + result.stderr).strip().split("\n")
            tail = all_output[-20:]
            for line in tail:
                print(f"  {DIM}{line}{RESET}")

        return {
            "step": label,
            "success": success,
            "elapsed_s": round(elapsed, 1),
            "exit_code": result.returncode,
            "error_count": len(errors),
            "warning_count": len(warning_items),
            "errors": errors[:10],  # Cap at 10
            "warnings": [format_warning(w) for w in warning_items[:5]],  # Cap at 5
            "warning_items": warning_items,
            "warning_expected": expected,
        }

    except subprocess.TimeoutExpired:
        elapsed = time.time() - start
        print(f"  {RED}✗ TIMEOUT{RESET} {DIM}(>{timeout}s){RESET}")
        return {
            "step": label,
            "success": False,
            "elapsed_s": round(elapsed, 1),
            "exit_code": -1,
            "error_count": 1,
            "warning_count": 0,
            "errors": [f"Timeout after {timeout}s"],
            "warnings": [],
        }
    except FileNotFoundError as e:
        print(f"  {RED}✗ NOT FOUND{RESET}: {e}")
        return {
            "step": label,
            "success": False,
            "elapsed_s": 0,
            "exit_code": -1,
            "error_count": 1,
            "warning_count": 0,
            "errors": [str(e)],
            "warnings": [],
        }


def install_deps(project: dict) -> dict | None:
    """Install dependencies if node_modules is missing."""
    if not project["has_package_json"]:
        return None
    if project["has_node_modules"]:
        return None

    pkg = project["pkg_manager"]
    return run_step(
        f"Install dependencies ({pkg})",
        [pkg, "install"],
        project["dir"],
    )


def build_frontend(project: dict, check_only: bool = False) -> dict | None:
    """Build frontend (Nuxt generate or type-check)."""
    if not project["has_nuxt"]:
        return None

    pkg = project["pkg_manager"]
    if check_only:
        return run_step(
            "Type-check (vue-tsc)",
            ["npx", "vue-tsc", "--noEmit"],
            project["dir"],
        )

    return run_step(
        "Build frontend (nuxt generate)",
        [pkg, "generate"],
        project["dir"],
        timeout=300,
    )


def build_backend(project: dict, release: bool = False) -> dict | None:
    """Build Rust/Tauri backend."""
    if project["has_tauri"]:
        cwd = str(Path(project["dir"]) / "src-tauri")
        cargo_toml = Path(cwd) / "Cargo.toml"
    elif project["has_cargo"]:
        cwd = project["dir"]
        cargo_toml = Path(cwd) / "Cargo.toml"
    else:
        return None

    if not cargo_toml.exists():
        return None

    cmd = ["cargo", "build"]
    if release:
        cmd.append("--release")

    label = f"Build backend (cargo {'release' if release else 'debug'})"
    return run_step(label, cmd, cwd, timeout=600, warn_prefix="src-tauri/" if project["has_tauri"] else "")


def chmod_debug_pair(project: dict) -> Path | None:
    """chmod +x target/debug/pair of a Tauri project (else the dev sessions' hooks break)."""
    if not project["has_tauri"]:
        return None
    debug_bin = Path(project["dir"]) / "src-tauri" / "target" / "debug" / "pair"
    if not debug_bin.exists():
        return None
    debug_bin.chmod(debug_bin.stat().st_mode | 0o111)
    return debug_bin


def run_dev(project: dict) -> None:
    """Launch the app in dev mode (interactive, blocks until stopped)."""
    if not project["has_package_json"]:
        print(f"{RED}✗ No package.json found - cannot run dev mode{RESET}")
        sys.exit(1)

    # Install deps first if needed
    if not project["has_node_modules"]:
        r = install_deps(project)
        if r and not r["success"]:
            sys.exit(1)

    pkg = project["pkg_manager"]

    # Rebuild the CLI sidecar before launching dev, so /usr/local/bin/pair
    # (symlinked to target/debug/pair) stays in sync with the Rust sources.
    # tauri dev only rebuilds the main app binary, not auxiliary bins.
    if project["has_tauri"]:
        print(f"\n{BOLD}Rebuilding debug CLI (keep symlink in sync){RESET}")
        print(f"{'─' * 50}")
        r = run_step(
            "Rebuild debug binary (cargo build --bin pair)",
            ["cargo", "build", "--bin", "pair"],
            str(Path(project["dir"]) / "src-tauri"),
            timeout=600,
        )
        if not r["success"]:
            print(f"{RED}✗ CLI rebuild failed - aborting dev launch{RESET}")
            sys.exit(1)
        debug_bin = Path(project["dir"]) / "src-tauri" / "target" / "debug" / "pair"
        if debug_bin.exists():
            debug_bin.chmod(debug_bin.stat().st_mode | 0o111)
            print(f"  {GREEN}✓ chmod +x{RESET} {DIM}{debug_bin}{RESET}")
        if (Path(project["dir"]) / "src-tauri" / "binaries").is_dir():
            refresh_sidecar(project["dir"], debug_bin)

    env = None
    if project["has_tauri"]:
        cmd = [pkg, "tauri", "dev"]
        label = "Launching Tauri dev mode"
        # Dev identity overlay (PaiR pair-4eb3.1): when the project ships a
        # src-tauri/tauri.dev.conf.json, run dev under its own identifier and
        # channel so it can live next to the installed app. Other projects: no-op.
        dev_conf = Path(project["dir"]) / "src-tauri" / "tauri.dev.conf.json"
        if dev_conf.is_file():
            cmd += ["--config", str(dev_conf.relative_to(project["dir"]))]
            env = {**os.environ, "PAIR_CHANNEL": "dev"}
            label += " (dev identity, PAIR_CHANNEL=dev)"
    elif project["has_nuxt"]:
        cmd = [pkg, "dev"]
        label = "Launching Nuxt dev mode"
    else:
        cmd = [pkg, "dev"]
        label = "Launching dev mode"

    print(f"\n{CYAN}{BOLD}▸ {label}{RESET}")
    print(f"  {DIM}Command: {' '.join(cmd)}{RESET}")
    print(f"  {DIM}Press Ctrl+C to stop{RESET}\n")

    # Run interactively - pass through stdio
    try:
        proc = subprocess.run(cmd, cwd=project["dir"], env=env)
        sys.exit(proc.returncode)
    except KeyboardInterrupt:
        print(f"\n{YELLOW}▸ Dev server stopped{RESET}")
        sys.exit(0)


def check_linux_vm_available() -> bool:
    """Check if the OrbStack pair-builder VM is running and available."""
    try:
        result = subprocess.run(
            ["orb", "list"],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode != 0:
            return False
        return "pair-builder" in result.stdout
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def ask_linux_build() -> bool:
    """Ask the user if they want to also build the Linux .deb package."""
    print(f"\n{CYAN}{BOLD}?{RESET} {BOLD}Also build Linux .deb package via OrbStack?{RESET} (y/N) ", end="", flush=True)
    try:
        answer = input().strip().lower()
        return answer in ("y", "yes", "o", "oui")
    except (EOFError, KeyboardInterrupt):
        return False


def build_linux_deb(project: dict, env: dict | None = None) -> dict:
    """Build Linux .deb via OrbStack pair-builder VM."""
    script_path = Path(project["dir"]) / "scripts" / "build-linux.sh"
    if not script_path.exists():
        return {
            "step": "Linux .deb (OrbStack)",
            "success": False,
            "elapsed_s": 0,
            "exit_code": -1,
            "error_count": 1,
            "warning_count": 0,
            "errors": [f"Script not found: {script_path}"],
            "warnings": [],
        }

    return run_step(
        "Linux .deb (OrbStack pair-builder)",
        ["bash", str(script_path)],
        project["dir"],
        timeout=900,
        env=env,
    )


def host_triple() -> str | None:
    out = subprocess.run(["rustc", "-vV"], capture_output=True, text=True).stdout
    return next((l.split(":", 1)[1].strip() for l in out.splitlines() if l.startswith("host:")), None)


def sidecar_path(project_dir: str, triple: str) -> Path:
    ext = ".exe" if "windows" in triple else ""
    return Path(project_dir) / "src-tauri" / "binaries" / f"pair-{triple}{ext}"


def refresh_sidecar(project_dir: str, built_bin: Path, triple: str | None = None) -> None:
    """Copy a freshly built CLI onto src-tauri/binaries/pair-<triple> (pair-p7lx).

    Tauri copies that sidecar over target/<profile>/pair on every app build, so a
    stale one silently replaces the debug CLI behind /usr/local/bin/pair.
    `triple` defaults to the host; pass it for a cross build (pair-ut9o).
    """
    import shutil
    host = triple or host_triple()
    if not host or not built_bin.exists():
        print(f"  {YELLOW}! sidecar not refreshed (host triple or binary missing){RESET}")
        return
    dest = sidecar_path(project_dir, host)
    shutil.copy2(built_bin, dest)
    dest.chmod(dest.stat().st_mode | 0o111)
    print(f"  {GREEN}✓ sidecar refreshed{RESET} {DIM}{dest}{RESET}")


PROD_ENV_PREFIXES = ("TAURI_", "CARGO_PKG_", "CARGO_MANIFEST", "CARGO_CRATE", "CARGO_BIN")
PROD_ENV_NAMES = ("PAIR_CHANNEL", "PAIR_CLI")


def clean_prod_env() -> dict | None:
    """Environment for a distribution build, without the dev identity.

    A session launched from the dev app inherits TAURI_CONFIG (dev identifier),
    PAIR_CHANNEL=dev, PAIR_CLI and CARGO_PKG_*: a prod build compiled from it
    embeds the dev identity. Returns None (and prints why) if TAURI_CONFIG
    would survive, which must never happen.
    """
    env, removed = {}, 0
    for k, v in os.environ.items():
        if k.startswith(PROD_ENV_PREFIXES) or k in PROD_ENV_NAMES:
            removed += 1
        else:
            env[k] = v
    if "TAURI_CONFIG" in env:
        print(f"{RED}Refus de builder: TAURI_CONFIG est encore présent dans l'environnement.{RESET}")
        return None
    print(f"  {DIM}environnement propre : {removed} variables retirées{RESET}", flush=True)
    return env


def build_prod(project: dict, target: str | None = None) -> list[dict]:
    """Production build (creates DMG/installer for Tauri apps).

    `target` cross-compiles for another triple (x86_64-apple-darwin for the Intel
    DMG, pair-ut9o). It goes through this script so cargo is on PATH: the bare
    `pnpm tauri build --target ...` recipe failed on it at every release.
    """
    results = []
    target_args = ["--target", target] if target else []

    env = clean_prod_env()
    if env is None:
        return [{"step": "Environnement de production", "success": False, "elapsed_s": 0,
                 "exit_code": -1, "error_count": 1, "warning_count": 0,
                 "errors": ["TAURI_CONFIG présent dans l'environnement"], "warnings": []}]

    # Install deps first if needed
    if not project["has_node_modules"]:
        r = install_deps(project)
        if r:
            results.append(r)
            if not r["success"]:
                return results

    pkg = project["pkg_manager"]

    has_sidecar = (Path(project["dir"]) / "src-tauri" / "binaries").is_dir() and \
        (Path(project["dir"]) / "src-tauri" / "src" / "bin" / "pair").is_dir()
    if project["has_tauri"] and has_sidecar:
        # Release CLI first: the DMG embeds binaries/pair-<triple> as its sidecar
        if target:
            # Tauri's build script refuses to compile while the target's sidecar
            # file is missing, even for the CLI that will fill it.
            placeholder = sidecar_path(project["dir"], target)
            if not placeholder.exists():
                placeholder.touch()
        r = run_step(
            f"Release CLI sidecar (cargo build --release --bin pair{' --target ' + target if target else ''})",
            ["cargo", "build", "--release", "--bin", "pair", *target_args],
            str(Path(project["dir"]) / "src-tauri"),
            timeout=900,
            env=env,
        )
        results.append(r)
        if not r["success"]:
            return results
        built = Path(project["dir"]) / "src-tauri" / "target" / (target or "") / "release" / "pair"
        refresh_sidecar(project["dir"], built, target)

    if project["has_tauri"]:
        # macOS DMG
        r = run_step(
            f"Production build (tauri build - DMG only{', ' + target if target else ''})",
            [pkg, "tauri", "build", "--bundles", "dmg", *target_args],
            project["dir"],
            timeout=900,
            env=env,
        )
        results.append(r)

        # Propose Linux .deb build if OrbStack VM is available
        if target:
            pass  # a cross build is one leg of the release, Linux has its own step
        elif r["success"] and check_linux_vm_available():
            if ask_linux_build():
                r_linux = build_linux_deb(project, env)
                results.append(r_linux)
            else:
                print(f"  {DIM}Skipping Linux build.{RESET}")
        elif r["success"]:
            print(f"  {DIM}Linux build skipped (OrbStack pair-builder VM not found).{RESET}")
    else:
        # Frontend-only prod build
        if project["has_nuxt"]:
            r = build_frontend(project)
            if r:
                results.append(r)

    return results


def run_tests(project: dict) -> dict | None:
    """Run project tests."""
    if not project["has_package_json"]:
        return None

    pkg = project["pkg_manager"]
    return run_step(
        "Run tests",
        [pkg, "test"],
        project["dir"],
        timeout=120,
    )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Build project for Claude Code")
    parser.add_argument("-C", "--project-dir", default=os.getcwd(),
                        help="Project directory (default: cwd)")
    parser.add_argument("--dev", action="store_true",
                        help="Launch app in dev mode (interactive)")
    parser.add_argument("--prod", action="store_true",
                        help="Production build (DMG/installer)")
    parser.add_argument("--intel", action="store_true",
                        help="Production DMG for macOS Intel (x86_64-apple-darwin), implies --prod")
    parser.add_argument("--frontend", action="store_true",
                        help="Build frontend only")
    parser.add_argument("--backend", action="store_true",
                        help="Build backend only")
    parser.add_argument("--release", action="store_true",
                        help="Release build (optimized)")
    parser.add_argument("--check", action="store_true",
                        help="Type-check only, no build")
    parser.add_argument("--test", action="store_true",
                        help="Run tests after build")
    parser.add_argument("--json", action="store_true",
                        help="Output results as JSON only")
    parser.add_argument("--strict-warnings", action="store_true",
                        help="Debug build: print every cargo warning (path:line : warning: message), exit 1 if any")
    args = parser.parse_args()

    project_dir = Path(args.project_dir).resolve()
    project = detect_project(project_dir)

    if project["type"] == "unknown":
        print(f"{RED}✗ Could not detect project type in {project_dir}{RESET}")
        sys.exit(1)

    # --dev: launch app interactively (blocks until stopped)
    if args.dev:
        print(f"\n{BOLD}Dev mode: {project_dir.name}{RESET} ({project['type']})")
        print(f"{'─' * 50}")
        run_dev(project)
        return  # run_dev calls sys.exit

    # --prod: production build (DMG/installer)
    if args.prod or args.intel:
        target = "x86_64-apple-darwin" if args.intel else None
        print(f"\n{BOLD}Production build: {project_dir.name}{RESET} ({project['type']}{', ' + target if target else ''})")
        print(f"{'─' * 50}")
        start_total = time.time()
        results = build_prod(project, target)
        prod_failed = any(not r["success"] for r in results)

        # Auto-recompile debug binary after prod build (keeps CLI symlink in sync)
        if not prod_failed and project["has_tauri"]:
            print(f"\n{BOLD}Recompiling debug binary (keep CLI in sync){RESET}")
            print(f"{'─' * 50}")
            r = run_step(
                "Rebuild debug binary (cargo build --bin pair)",
                ["cargo", "build", "--bin", "pair"],
                str(Path(project["dir"]) / "src-tauri"),
                timeout=600,
            )
            results.append(r)
            if r["success"]:
                debug_bin = Path(project["dir"]) / "src-tauri" / "target" / "debug" / "pair"
                if debug_bin.exists():
                    debug_bin.chmod(debug_bin.stat().st_mode | 0o111)
                    print(f"  {GREEN}✓ chmod +x{RESET} {DIM}{debug_bin}{RESET}")

        total_elapsed = time.time() - start_total
        print_summary(results, total_elapsed, args.json)
        print_target_hint(project, args.json)
        if prod_failed:
            sys.exit(1)
        return

    # Default: debug build (compile check)
    build_all = not args.frontend and not args.backend

    if not args.json:
        print(f"\n{BOLD}Building: {project_dir.name}{RESET} ({project['type']})")
        print(f"{'─' * 50}")

    results = []
    start_total = time.time()

    # 1. Install deps if needed
    if build_all or args.frontend:
        r = install_deps(project)
        if r:
            results.append(r)
            if not r["success"]:
                print_summary(results, time.time() - start_total, args.json)
                sys.exit(1)

    # 2. Frontend
    if build_all or args.frontend:
        r = build_frontend(project, check_only=args.check)
        if r:
            results.append(r)
            if not r["success"]:
                print_summary(results, time.time() - start_total, args.json)
                sys.exit(1)

    # 3. Backend
    if build_all or args.backend:
        r = build_backend(project, release=args.release)
        if r:
            results.append(r)
            if not r["success"]:
                print_summary(results, time.time() - start_total, args.json)
                sys.exit(1)
            if not args.release and chmod_debug_pair(project) and not args.json:
                print(f"  {GREEN}✓ chmod +x{RESET} {DIM}target/debug/pair{RESET}")

    # 4. Tests (optional)
    if args.test:
        r = run_tests(project)
        if r:
            results.append(r)

    total_elapsed = time.time() - start_total
    problems = []
    if args.strict_warnings:
        # No cap in strict mode, whatever the format
        for r in results:
            r["warnings"] = [format_warning(w) for w in r.get("warning_items", [])]
            exp = r.get("warning_expected")
            if exp is not None and exp != len(r.get("warning_items", [])):
                problems.append(f"{r['step']}: cargo annonce {exp} avertissement(s), {len(r['warning_items'])} extrait(s)")
    print_summary(results, total_elapsed, args.json, {"analysis_inconsistent": problems} if args.strict_warnings else None)
    print_target_hint(project, args.json)

    # Exit with failure if any step failed
    if any(not r["success"] for r in results):
        sys.exit(1)

    if args.strict_warnings:
        all_warnings = [w for r in results for w in r.get("warning_items", [])]
        if not args.json:
            for w in all_warnings:
                print(format_warning(w))
        if problems:
            if not args.json:
                print(f"{RED}Analyse incohérente (jamais un faux zéro): {'; '.join(problems)}{RESET}")
            sys.exit(1)
        if all_warnings:
            sys.exit(1)


def _du_kb(path: Path) -> int:
    """Disk usage in KB via du -sk (hard links counted once), 0 if absent."""
    if not path.is_dir():
        return 0
    try:
        out = subprocess.run(["du", "-sk", str(path)], capture_output=True, text=True, timeout=120).stdout
        return int(out.split()[0])
    except (subprocess.SubprocessError, ValueError, IndexError, OSError):
        return 0


def print_target_hint(project: dict, as_json: bool) -> None:
    """Print ONE instruction line when src-tauri/target is big. Asks nothing, deletes nothing."""
    if as_json or not project.get("has_tauri"):
        return
    target = Path(project["dir"]) / "src-tauri" / "target"
    debug_kb, release_kb = _du_kb(target / "debug"), _du_kb(target / "release")
    if not debug_kb and not release_kb:
        return
    gb = lambda kb: f"{kb / 1024 ** 2:.1f}".replace(".", ",")
    print(
        f"{DIM}target/ {gb(debug_kb + release_kb)} Go (debug {gb(debug_kb)}, release {gb(release_kb)}) : "
        f"pose à Laurent via pair ask : target/ occupe {gb(debug_kb + release_kb)} Go, on libère ? (oui / non). "
        f"Oui = clean-build.py --debug, dev arrêté, coût : prochain build debug environ 104 s "
        f"(build prod non mesuré).{RESET}\n"
    )


def print_summary(results: list[dict], total_elapsed: float, as_json: bool, extra: dict | None = None):
    """Print compact build summary."""
    all_ok = all(r["success"] for r in results)
    total_warnings = sum(r["warning_count"] for r in results)
    total_errors = sum(r["error_count"] for r in results)

    if as_json:
        print(json.dumps({
            "success": all_ok,
            "elapsed_s": round(total_elapsed, 1),
            "steps": [{k: v for k, v in r.items() if k not in ("warning_items", "warning_expected")} for r in results],
            "total_errors": total_errors,
            "total_warnings": total_warnings,
            **(extra or {}),
        }, indent=2))
        return

    print(f"{'─' * 50}")
    if all_ok:
        status = f"{GREEN}{BOLD}✓ BUILD OK{RESET}"
    else:
        status = f"{RED}{BOLD}✗ BUILD FAILED{RESET}"

    parts = [status, f"{DIM}{total_elapsed:.1f}s{RESET}"]
    if total_warnings > 0:
        parts.append(f"{YELLOW}{total_warnings} warnings{RESET}")
    if total_errors > 0:
        parts.append(f"{RED}{total_errors} errors{RESET}")

    print(f" {' | '.join(parts)}")

    # Show errors if any
    for r in results:
        if r["errors"]:
            print(f"\n  {RED}{r['step']}:{RESET}")
            for err in r["errors"]:
                print(f"    {err}")
    print()


if __name__ == "__main__":
    main()
