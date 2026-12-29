"""Live acceptance probe for model attribution (docs/plans/model-attribution-in-run-trace.md).

Runs the plan's Verification section against the REAL frozen opencode bundle —
the hermetic CI tests in src/webhook_receiver/tests/test_acp_host.py cover the
host's recording logic; this script proves the observation is real, not
mock-shaped. Three criteria:

  agreement   — a cold AcpHost run records a model equal to one observed by a
                DIFFERENT mechanism (`opencode run --standalone` prints the
                `> <agent> · <model>` banner on stderr).
  divergence  — a session-level model override (ACP session/set_config_option)
                that differs from every configured pin, applied THROUGH the
                host: a probe-side seam applies the real override right after
                session/new — before the host's session-start observation
                reads configOptions (the record is scoped to session start,
                and `opencode acp` exposes no --model flag) — then the host
                sends the prompt normally. The check reads THAT run's
                manifest.json and agent_model event: a config-copier records
                the pin and fails here. THE acceptance criterion.
  negative    — the agreement comparator run against a deliberately wrong
                expected value reports a mismatch (a green that cannot go red
                is not evidence).

Exits non-zero if any criterion fails. Scratch workspaces only; the repo and the
frozen config are never written. Scratch is a fresh private directory created
exclusively (0700, unpredictable name) under the user's own ~/.cache — never a
predictable shared /tmp tree another local user could pre-create or symlink
(PR #77 review). Requires the frozen bundle (ACP_FROZEN_CLIENT_DIR) and a
provider key in the environment; ACP_CLONE_ROOT must be unset.

Usage (from the repo root):
    ACP_CLONE_ROOT= OS_WEBHOOK_SECRET=probe-unused \
        .venv/bin/python spikes/acp/model_attribution_probe.py
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from acp import spawn_agent_process

from webhook_receiver import acp_host
from webhook_receiver.acp_host import (
    AcpHost,
    build_session_env,
    resolve_opencode_bin,
)
from webhook_receiver.config import Settings
from webhook_receiver.event_store import EventStore
from webhook_receiver.prompt_queue import PromptInfo

OVERRIDE = "alibaba-token-plan/qwen3.8-flash"  # differs from the qwen4-max pin
TRIVIAL = "Reply with the single word OK and end your turn. Do not use any tools."


def _fresh_scratch() -> Path:
    """Fresh private scratch under a trusted parent (PR #77 review finding).

    A predictable tree under shared /tmp can be pre-created by another local
    user, who would then control the workspace handed to credentialed opencode
    (project config) and the trace writes. mkdtemp creates exclusively — 0700,
    unpredictable name, refusing an existing directory or symlink — under the
    user's own ~/.cache, which only this user can write into.
    """
    parent = Path.home() / ".cache"
    parent.mkdir(parents=True, exist_ok=True)
    if parent.is_symlink() or parent.stat().st_uid != os.getuid():
        raise RuntimeError(f"refusing untrusted scratch parent: {parent}")
    return Path(tempfile.mkdtemp(prefix="model-attribution-probe-", dir=parent))


def _settings(trace_root: Path, workspace_root: Path) -> Settings:
    os.environ["ACP_TRACE_ROOT"] = str(trace_root)
    os.environ["ACP_WORKSPACE_ROOT"] = str(workspace_root)
    os.environ.pop("ACP_CLONE_ROOT", None)
    os.environ.setdefault("OS_WEBHOOK_SECRET", "probe-unused")
    return Settings.from_env()


def _envelope(delivery_id: str = "probe-1") -> PromptInfo:
    return PromptInfo(
        delivery_id=delivery_id, repo="owner/repo", event="issues",
        action="labeled", label="gh-issue-tracking:init-success",
        payload={"probe": True}, prompt=TRIVIAL,
    )


def agreement_check(observed: str | None, expected: str) -> bool:
    """The comparator under test: observed model_id must equal expected."""
    return observed is not None and observed == expected


@asynccontextmanager
async def _spawn_with_model_override(*args, **kwargs):
    """The host's real spawn, with the override applied right after session/new.

    The host observes the served model once, at session start, so the override
    must land before that read; `opencode acp` has no --model flag (measured on
    the frozen 2.4.3 bundle), so session/set_config_option is the only path.
    The value handed to the host is the live session's own post-override
    report — nothing is fabricated. Prompt, watchdog, trace and manifest stay
    the host's own code path.
    """
    async with spawn_agent_process(*args, **kwargs) as (conn, proc):
        real_new_session = conn.new_session

        async def new_session_then_override(*a, **k):
            sess = await real_new_session(*a, **k)
            resp = await asyncio.wait_for(
                conn.set_config_option(
                    config_id="model", session_id=sess.session_id, value=OVERRIDE),
                30)
            if resp is None:
                raise RuntimeError("set_config_option returned no response")
            sess.config_options = resp.config_options
            return sess

        conn.new_session = new_session_then_override
        yield conn, proc


def banner_model(bin_path: str, cfg: Settings, scratch: Path) -> str | None:
    """Independent observation: `run --standalone` default-format banner."""
    ws = scratch / "banner"
    ws.mkdir(parents=True, exist_ok=True)
    env = build_session_env(cfg)
    proc = subprocess.run(
        [bin_path, "run", "--standalone", "--format", "default", TRIVIAL],
        cwd=str(ws), env=env, capture_output=True, text=True, timeout=120,
    )
    m = re.search(r"^>\s*\S+\s*·\s*(\S+)", proc.stderr, re.MULTILINE)
    return m.group(1) if m else None


async def main() -> int:
    scratch = _fresh_scratch()
    print(f"[scratch] {scratch}")
    cfg = _settings(scratch / "trace", scratch / "ws")
    bin_path = resolve_opencode_bin(cfg)
    failures: list[str] = []

    # 1. AGREEMENT — host-recorded model vs independent run --standalone banner.
    store = EventStore()
    info = _envelope()
    await AcpHost(cfg, store).run(info)
    manifest = json.loads((scratch / "trace" / info.id / "manifest.json").read_text())
    recorded = manifest.get("model_id")
    model_events = [e for e in store.recent() if e["type"] == "agent_model"]
    independent = banner_model(bin_path, cfg, scratch)
    ok = agreement_check(recorded, independent or "") and len(model_events) == 1
    print(f"[agreement] host manifest model_id={recorded!r} source={manifest.get('model_source')!r} "
          f"| agent_model events={len(model_events)} data={model_events[0]['data'] if model_events else None} "
          f"| run --standalone banner model={independent!r} -> {'PASS' if ok else 'FAIL'}")
    if not ok:
        failures.append("agreement")

    # 2. DIVERGENCE — the override goes THROUGH the host: applied right after
    # session/new (before the host's session-start read), the prompt sent by
    # the host, and the check reads THAT run's saved record — manifest.json
    # and agent_model event — not the raw override response (PR #77 review).
    override_info = _envelope(delivery_id="probe-2")
    override_store = EventStore()
    div_error: str | None = None
    try:
        with patch.object(acp_host, "spawn_agent_process", _spawn_with_model_override):
            await AcpHost(cfg, override_store).run(override_info)
    except Exception as exc:
        div_error = f"{type(exc).__name__}: {exc}"
    override_manifest: dict = {}
    manifest_path = scratch / "trace" / override_info.id / "manifest.json"
    if manifest_path.exists():
        override_manifest = json.loads(manifest_path.read_text())
    recorded_override = override_manifest.get("model_id")
    override_events = [
        e for e in override_store.recent()
        if e["type"] == "agent_model" and e["data"].get("run_id") == override_info.id
    ]
    finished = [
        e for e in override_store.recent()
        if e["type"] == "agent_finished" and e["data"].get("run_id") == override_info.id
    ]
    div_ok = (
        div_error is None
        and f"{override_manifest.get('model_provider')}/{recorded_override}" == OVERRIDE
        and override_manifest.get("model_source") == "observed"
        and recorded_override != recorded  # not the pin the plain run recorded
        and len(override_events) == 1
        and override_events[0]["data"].get("model_id") == recorded_override
        and len(finished) == 1
        and finished[0]["data"].get("ok") is True
    )
    print(f"[divergence] host run under override: manifest={override_manifest.get('model_provider')}/{recorded_override} "
          f"source={override_manifest.get('model_source')!r} | agent_model events={len(override_events)} "
          f"| prompt finished ok={finished[0]['data'].get('ok') if finished else None} "
          f"| plain-run pin={recorded!r} (override={OVERRIDE})"
          + (f" | run error: {div_error}" if div_error else "")
          + f" -> {'PASS' if div_ok else 'FAIL'}")
    if not div_ok:
        failures.append("divergence")

    # 3. NEGATIVE CONTROL — the comparator must go red on a wrong expectation.
    wrong = "deliberately-wrong-model"
    neg_ok = not agreement_check(recorded, wrong)
    print(f"[negative] agreement_check({recorded!r}, {wrong!r}) -> "
          f"{'PASS (reported mismatch)' if neg_ok else 'FAIL (could not go red)'}")
    if not neg_ok:
        failures.append("negative")

    if failures:
        print(f"\nFAILED criteria: {', '.join(failures)}")
        return 1
    print("\nAll acceptance criteria PASS.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
