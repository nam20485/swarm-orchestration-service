"""Child-session visibility probe for issue #78 (attribute worker models).

Question, measured not assumed: when the dispatched session spawns a child via
Code Mode (``execute`` + ``agent()``, Decision 15), does opencode surface that
child over ACP as its OWN session — i.e. do ``session/update`` notifications
arrive carrying a session_id different from the parent's?

Why it matters: ``HostClient.session_update`` (acp_host.py:372) receives
``session_id`` but never records it, so every event is tagged only with run_id.
If children DO surface, per-child attribution is reachable and the missing piece
is recording the id; if they do NOT, the parent's ACP stream can never name a
worker's model and the limitation must be documented instead.

Guards against a false negative: "only one session id" is meaningless unless the
child actually ran. The probe therefore requires BOTH an ``execute`` tool call
and the child's marker in the run's output before it will report NOT-SURFACED.
A run where the child never executed is INCONCLUSIVE, never a negative result.

Scratch only: a fresh private 0700 mkdtemp under ~/.cache (the PR #77 review
rule). The repo and the frozen config are never written.

Usage (from the repo root):
    ACP_CLONE_ROOT= OS_WEBHOOK_SECRET=probe-unused \
        .venv/bin/python spikes/acp/child_session_probe.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from webhook_receiver.acp_host import AcpHost, HostClient, resolve_opencode_bin
from webhook_receiver.config import Settings
from webhook_receiver.event_store import EventStore
from webhook_receiver.prompt_queue import PromptInfo

CHILD_MARKER = "CHILD-OK"
PARENT_MODEL = "alibaba-token-plan/qwen4-max"
CHILD_MODEL = "alibaba-token-plan/qwen3.8-flash"

PROMPT = (
    "Use the execute tool exactly once, running this JavaScript:\n"
    "const r = await agent('Reply with exactly " + CHILD_MARKER + " and end your "
    "turn. Do not use any tools.', { agent: 'probe-child' });\n"
    "return r;\n"
    "Then reply with the value the child returned and end your turn. "
    "Do not use any other tool."
)

CHILD_DEF = """---
description: Probe child worker. Replies with one word.
mode: subagent
model: {model}
permission:
  read: allow
  edit: deny
  glob: allow
  grep: allow
  list: allow
  external_directory: deny
  skill: deny
  question: deny
  task:
    "*": deny
  bash:
    "*": deny
---

Reply with exactly {marker} and end your turn. Use no tools.
"""


def _fresh_scratch() -> Path:
    parent = Path.home() / ".cache"
    parent.mkdir(parents=True, exist_ok=True)
    if parent.is_symlink() or parent.stat().st_uid != os.getuid():
        raise RuntimeError(f"refusing untrusted scratch parent: {parent}")
    return Path(tempfile.mkdtemp(prefix="child-session-probe-", dir=parent))


def _settings(trace_root: Path, workspace_root: Path) -> Settings:
    os.environ["ACP_TRACE_ROOT"] = str(trace_root)
    os.environ["ACP_WORKSPACE_ROOT"] = str(workspace_root)
    os.environ.pop("ACP_CLONE_ROOT", None)
    os.environ.setdefault("OS_WEBHOOK_SECRET", "probe-unused")
    return Settings.from_env()


def _plant_workspace(ws: Path) -> None:
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "opencode.json").write_text(
        json.dumps(
            {
                "$schema": "https://opencode.ai/config.json",
                "model": PARENT_MODEL,
                "permission": {"edit": "allow", "bash": "allow", "webfetch": "deny"},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    agents = ws / ".opencode" / "agents"
    agents.mkdir(parents=True, exist_ok=True)
    (agents / "probe-child.md").write_text(
        CHILD_DEF.format(model=CHILD_MODEL, marker=CHILD_MARKER), encoding="utf-8"
    )


def surfaces(distinct_ids: list[str], parent_id: str | None) -> bool:
    """The comparator under test: any observed id other than the parent's."""
    if not parent_id:
        return False
    return any(sid and sid != parent_id for sid in distinct_ids)


async def main() -> int:
    scratch = _fresh_scratch()
    print(f"[scratch] {scratch}")
    cfg = _settings(scratch / "trace", scratch / "ws")
    resolve_opencode_bin(cfg)  # fail early if the frozen bundle is missing

    info = PromptInfo(
        delivery_id="child-probe-1", repo="owner/repo", event="issues",
        action="labeled", label="gh-issue-tracking:direct-body",
        payload={"probe": True}, prompt=PROMPT,
    )
    _plant_workspace(scratch / "ws" / info.id)

    store = EventStore()
    seen: list[tuple[str, str]] = []
    original = HostClient.session_update

    async def recording_session_update(self, session_id, update, **kw):
        kind = getattr(update, "session_update", type(update).__name__)
        seen.append((session_id, kind))
        return await original(self, session_id, update, **kw)

    HostClient.session_update = recording_session_update
    try:
        await asyncio.wait_for(AcpHost(cfg, store).run(info), timeout=600)
    except Exception as exc:  # noqa: BLE001 - a probe reports, never hides
        print(f"[run] raised {type(exc).__name__}: {exc}")
    finally:
        HostClient.session_update = original

    events = store.recent()
    started = [e for e in events if e["type"] == "agent_session_started"]
    parent_id = started[0]["data"].get("session_id") if started else None
    distinct = sorted({sid for sid, _ in seen if sid})
    tool_calls = [e for e in events if e["type"] == "agent_tool_call"]
    titles = [str(e["data"].get("title") or "") for e in tool_calls]
    executed = any("execute" in t.lower() for t in titles)
    text = "".join(
        str(e["data"].get("text") or "")
        for e in events
        if e["type"] in ("agent_message_chunk", "user_message_chunk")
    )
    marker_seen = CHILD_MARKER in text

    print(f"[parent] session_id={parent_id!r}")
    print(f"[observed] {len(seen)} session_update notifications, "
          f"{len(distinct)} distinct session_id(s): {distinct}")
    for sid in distinct:
        kinds = sorted({k for s, k in seen if s == sid})
        n = sum(1 for s, _ in seen if s == sid)
        print(f"  {sid}: {n} updates, kinds={kinds}")
    print(f"[child-ran] execute tool call={executed} | marker in output={marker_seen}")
    print(f"[tool-titles] {titles[:12]}")

    # Negative control: the comparator must be able to go red AND green.
    neg = surfaces([parent_id or "p"], parent_id or "p") is False
    pos = surfaces([parent_id or "p", "other"], parent_id or "p") is True
    print(f"[negative-control] single-id -> not surfaced: {neg} | "
          f"two-id -> surfaced: {pos}")

    manifest_path = scratch / "trace" / info.id / "manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text())
        print(f"[manifest] model={manifest.get('model_provider')}/"
              f"{manifest.get('model_id')} source={manifest.get('model_source')!r}")

    if not (neg and pos):
        print("VERDICT: INCONCLUSIVE — comparator failed its own control")
        return 2
    if not (executed and marker_seen):
        print("VERDICT: INCONCLUSIVE — the child did not demonstrably run; "
              "a single session id here is NOT evidence of non-surfacing")
        return 2
    if surfaces(distinct, parent_id):
        print("VERDICT: SURFACED — child sessions arrive over ACP with their own "
              "session_id; per-child attribution is reachable")
        return 0
    print("VERDICT: NOT-SURFACED — the child ran but every session_update carried "
          "the parent's session_id; the parent's ACP stream cannot name a worker")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
