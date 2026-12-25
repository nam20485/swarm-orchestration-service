"""Live acceptance probe for model attribution (docs/plans/model-attribution-in-run-trace.md).

Runs the plan's Verification section against the REAL frozen opencode bundle —
the hermetic CI tests in tests/test_acp_host.py cover the host's recording logic;
this script proves the observation is real, not mock-shaped. Three criteria:

  agreement   — a cold AcpHost run records a model equal to one observed by a
                DIFFERENT mechanism (`opencode run --standalone` prints the
                `> <agent> · <model>` banner on stderr).
  divergence  — a session-level model override (ACP session/set_config_option)
                that differs from every configured pin moves the observed value
                to the OVERRIDE. A config-copier reads opencode.json and would
                still report the pin, failing this. THE acceptance criterion.
  negative    — the agreement comparator run against a deliberately wrong
                expected value reports a mismatch (a green that cannot go red
                is not evidence).

Exits non-zero if any criterion fails. Scratch workspaces only; the repo and the
frozen config are never written. Requires the frozen bundle (ACP_FROZEN_CLIENT_DIR)
and a provider key in the environment; ACP_CLONE_ROOT must be unset.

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
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from acp import PROTOCOL_VERSION, spawn_agent_process
from acp.schema import ClientCapabilities, Implementation, TextContentBlock

from webhook_receiver.acp_host import (
    AcpHost,
    build_session_env,
    model_from_config_options,
    resolve_opencode_bin,
)
from webhook_receiver.config import Settings
from webhook_receiver.event_store import EventStore
from webhook_receiver.prompt_queue import PromptInfo

SCRATCH = Path("/tmp/kilo/swarm-orchestration-service/model-attribution-probe")
OVERRIDE = "alibaba-token-plan/qwen3.8-flash"  # differs from the qwen4-max pin
TRIVIAL = "Reply with the single word OK and end your turn. Do not use any tools."


def _settings(trace_root: Path, workspace_root: Path) -> Settings:
    os.environ["ACP_TRACE_ROOT"] = str(trace_root)
    os.environ["ACP_WORKSPACE_ROOT"] = str(workspace_root)
    os.environ.pop("ACP_CLONE_ROOT", None)
    os.environ.setdefault("OS_WEBHOOK_SECRET", "probe-unused")
    return Settings.from_env()


def _envelope(prompt: str = TRIVIAL) -> PromptInfo:
    return PromptInfo(
        delivery_id="probe-1", repo="owner/repo", event="issues",
        action="labeled", label="gh-issue-tracking:init-success",
        payload={"probe": True}, prompt=prompt,
    )


def agreement_check(observed: str | None, expected: str) -> bool:
    """The comparator under test: observed model_id must equal expected."""
    return observed is not None and observed == expected


async def observe_session_model(override: str | None) -> tuple[str | None, str | None]:
    """Drive a cold session; return (provider, model_id) from the session's own
    configOptions. With override, apply session/set_config_option first and read
    the model from that response — the session-level override path."""
    cfg = Settings.from_env()
    bin_path = resolve_opencode_bin(cfg)
    ws = SCRATCH / ("override" if override else "plain")
    ws.mkdir(parents=True, exist_ok=True)

    class Cap:
        async def session_update(self, *a, **k):
            pass

        async def request_permission(self, session_id, tool_call, options, **_):
            from webhook_receiver.acp_policy import PermissionDecision, respond
            return respond(options, PermissionDecision(action="reject", reason="probe"))

    async with spawn_agent_process(
        Cap(), bin_path, "acp", env=build_session_env(cfg), cwd=str(ws),
    ) as (conn, proc):
        await asyncio.wait_for(conn.initialize(
            PROTOCOL_VERSION, client_capabilities=ClientCapabilities(),
            client_info=Implementation(name="probe", version="0.0.1")), 30)
        sess = await asyncio.wait_for(conn.new_session(cwd=str(ws)), 30)
        if override is None:
            return model_from_config_options(sess.config_options)
        resp = await asyncio.wait_for(
            conn.set_config_option(config_id="model", session_id=sess.session_id, value=override), 30)
        return model_from_config_options(resp.config_options)


def banner_model(bin_path: str, cfg: Settings) -> str | None:
    """Independent observation: `run --standalone` default-format banner."""
    ws = SCRATCH / "banner"
    ws.mkdir(parents=True, exist_ok=True)
    env = build_session_env(cfg)
    proc = subprocess.run(
        [bin_path, "run", "--standalone", "--format", "default", TRIVIAL],
        cwd=str(ws), env=env, capture_output=True, text=True, timeout=120,
    )
    m = re.search(r"^>\s*\S+\s*·\s*(\S+)", proc.stderr, re.MULTILINE)
    return m.group(1) if m else None


async def main() -> int:
    SCRATCH.mkdir(parents=True, exist_ok=True)
    cfg = _settings(SCRATCH / "trace", SCRATCH / "ws")
    bin_path = resolve_opencode_bin(cfg)
    failures: list[str] = []

    # 1. AGREEMENT — host-recorded model vs independent run --standalone banner.
    store = EventStore()
    info = _envelope()
    await AcpHost(cfg, store).run(info)
    manifest = json.loads((SCRATCH / "trace" / info.id / "manifest.json").read_text())
    recorded = manifest.get("model_id")
    model_events = [e for e in store.recent() if e["type"] == "agent_model"]
    independent = banner_model(bin_path, cfg)
    ok = agreement_check(recorded, independent or "") and len(model_events) == 1
    print(f"[agreement] host manifest model_id={recorded!r} source={manifest.get('model_source')!r} "
          f"| agent_model events={len(model_events)} data={model_events[0]['data'] if model_events else None} "
          f"| run --standalone banner model={independent!r} -> {'PASS' if ok else 'FAIL'}")
    if not ok:
        failures.append("agreement")

    # 2. DIVERGENCE — session override moves the observed value off every pin.
    plain = await observe_session_model(None)
    overridden = await observe_session_model(OVERRIDE)
    pin_model = plain[1] if plain else None
    div_ok = (
        overridden is not None
        and f"{overridden[0]}/{overridden[1]}" == OVERRIDE
        and overridden[1] != pin_model
    )
    print(f"[divergence] session pin={plain} | after override={overridden} "
          f"(override={OVERRIDE}) -> {'PASS' if div_ok else 'FAIL'}")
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