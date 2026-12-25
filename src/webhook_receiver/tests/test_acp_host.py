"""Tests for the ACP host (webhook_receiver.acp_host) — mock-based, no real
opencode: the spawn point is monkeypatched with a canned connection.

Sync tests driving the async host via ``asyncio.run`` (suite convention —
no pytest-asyncio dependency)."""

from __future__ import annotations

import asyncio
import os
import contextlib
import hashlib
import json
import logging
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from acp.schema import (
    AgentMessageChunk,
    AgentPlanContentUpdate,
    AgentPlanRemovedUpdate,
    AgentPlanUpdate,
    AgentThoughtChunk,
    AvailableCommand,
    AvailableCommandsUpdate,
    ConfigOptionUpdate,
    Cost,
    CurrentModeUpdate,
    PermissionOption,
    PlanEntry,
    PlanUpdateItems,
    SessionConfigOptionBoolean,
    SessionInfoUpdate,
    TextContentBlock,
    ToolCallProgress,
    ToolCallStart,
    UsageUpdate,
    UserMessageChunk,
)

import webhook_receiver.acp_host as acp_host_module
from webhook_receiver.acp_host import (
    AcpHost,
    AcpHostError,
    AcpRunResult,
    HostClient,
    SessionWatchdogTimeout,
    _resolve_prompt_race,
    build_prompt,
    build_session_env,
    model_from_config_options,
    resolve_opencode_bin,
)
from webhook_receiver.config import (
    SESSION_CREDENTIAL_VARS,
    SESSION_SYSTEM_VARS,
    Settings,
)
from webhook_receiver.event_store import EventStore
from webhook_receiver.prompt_queue import PromptInfo

VALID_PAYLOAD = {
    "action": "labeled",
    "repository": {"full_name": "owner/repo"},
}


def make_settings(tmp_path: Path, **acp: object) -> Settings:
    # acp_opencode_bin defaults to a stub so run-path tests never depend on a
    # real opencode binary (CI has none — resolve_opencode_bin returns the
    # explicit setting without checking existence; spawn is monkeypatched).
    params: dict[str, object] = {
        "host": "testserver",
        "port": 80,
        "github_webhook_secret": "FAKE-WEBHOOK-SECRET-FOR-TESTING",
        "max_body_bytes": 25 * 1024 * 1024,
        "log_level": "info",
        "acp_workspace_root": str(tmp_path / "ws"),
        "acp_step_timeout": 1.0,
        "acp_prompt_timeout": 1.0,
        "acp_opencode_bin": "opencode-test-stub",
        # Keep trace artifacts inside tmp_path: the default root is relative to
        # the cwd, which would write into the repo's own logs/ tree.
        "acp_trace_root": str(tmp_path / "trace"),
    }
    params.update(acp)
    return Settings(**params)  # type: ignore[arg-type]


def make_info(**overrides: object) -> PromptInfo:
    fields: dict[str, object] = {
        "delivery_id": "d-1",
        "repo": "owner/repo",
        "event": "issues",
        "action": "labeled",
        "label": "orchestration:plan",
        "payload": dict(VALID_PAYLOAD),
    }
    fields.update(overrides)
    return PromptInfo(**fields)  # type: ignore[arg-type]


def make_clone(path: Path, repo: str) -> None:
    """Create a real git checkout whose ``origin`` points at ``owner/repo``.

    Clone-root sessions verify the checkout's origin against the envelope
    (identity check), so tests drive the real git plumbing — ``git init``
    and ``remote add`` are local-only metadata writes, no credentials or
    network involved.
    """
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    subprocess.run(
        ["git", "-C", str(path), "remote", "add", "origin",
         f"https://github.com/{repo}.git"],
        check=True,
    )


class FakeProc:
    """Mimics the asyncio subprocess surface the host touches.

    ``stderr_text`` is materialized into a real StreamReader when the fake
    spawn enters its (running) event loop — constructing a StreamReader
    outside a loop binds to the deprecated global loop and breaks under
    ``asyncio.run``.
    """

    def __init__(self, stderr_text: str | None = None,
                 stderr_stream: object | None = None) -> None:
        self.returncode: int | None = None
        self.killed = False
        self._stderr_text = stderr_text
        self._stderr_stream = stderr_stream
        self.stderr: asyncio.StreamReader | None = None

    def materialize_stderr(self) -> None:
        if self.stderr is not None:
            return
        if self._stderr_stream is not None:
            self.stderr = self._stderr_stream  # type: ignore[assignment]
            return
        if self._stderr_text is not None:
            reader = asyncio.StreamReader()
            reader.feed_data(self._stderr_text.encode())
            reader.feed_eof()
            self.stderr = reader

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9

    async def wait(self) -> int:
        return self.returncode or 0


class TimedStderr:
    """StreamReader stand-in for the stderr-drain path: yields one line
    per ``interval`` (a harness still logging), then EOF — fuel for the
    idle-watchdog secondary-liveness-signal tests."""

    def __init__(self, text: str, interval: float) -> None:
        self._lines = text.encode().splitlines(keepends=True)
        self._interval = interval

    async def readline(self) -> bytes:
        if not self._lines:
            return b""
        await asyncio.sleep(self._interval)
        return self._lines.pop(0)


class FakeConn:
    """Canned ACP connection: initialize/new_session/prompt + updates."""

    def __init__(
        self,
        stop_reason: str = "end_turn",
        prompt_exc: Exception | None = None,
        delay: float = 0.0,
        update_interval: float | None = None,
        init_delay: float = 0.0,
        model: str | None = None,
    ) -> None:
        self.client: object | None = None
        self.stop_reason = stop_reason
        # When set, new_session reports this resolved model in its ACP
        # configOptions (model-category select) — the observed-model path.
        self.model = model
        self.prompt_exc = prompt_exc
        self.delay = delay
        # When set, emit a session_update heartbeat every interval while the
        # delay elapses (idle-watchdog tests: a live-but-slow session).
        self.update_interval = update_interval
        # Handshake latency (initialize): a slow spawn+handshake must not
        # debit the idle watchdog's budget (PR #50 review).
        self.init_delay = init_delay
        self.calls: list[tuple] = []
        self.prompt_texts: list[str] = []

    async def initialize(self, protocol_version: int, **_: object):
        self.calls.append(("initialize", protocol_version))
        # Yield so scheduled tasks (stderr drainer) get a loop turn, like
        # real I/O would.
        await asyncio.sleep(self.init_delay or 0)
        return SimpleNamespace(protocol_version=protocol_version)

    async def new_session(self, cwd: str, **_: object):
        self.calls.append(("new_session", cwd))
        config_options = None
        if self.model is not None:
            config_options = [
                SimpleNamespace(
                    category="model",
                    id="model",
                    type="select",
                    current_value=self.model,
                )
            ]
        return SimpleNamespace(session_id="sess-1", config_options=config_options)

    async def prompt(self, session_id: str, prompt: list, **_: object):
        self.calls.append(("prompt", session_id))
        self.prompt_texts = [b.text for b in prompt]
        if self.delay:
            if self.update_interval:
                # heartbeat while working: resets the idle watchdog's clock
                elapsed = 0.0
                while elapsed < self.delay:
                    await asyncio.sleep(self.update_interval)
                    elapsed += self.update_interval
                    if self.client is not None:
                        await self.client.session_update(
                            session_id,
                            AgentMessageChunk(
                                session_update="agent_message_chunk",
                                content=TextContentBlock(type="text", text="tick"),
                            ),
                        )
            else:
                await asyncio.sleep(self.delay)
        if self.prompt_exc is not None:
            raise self.prompt_exc
        # Real SDK: session/update notifications drain before prompt returns.
        if self.client is not None:
            await self.client.session_update(
                session_id,
                AgentMessageChunk(
                    session_update="agent_message_chunk",
                    content=TextContentBlock(type="text", text="ACP-OK"),
                ),
            )
            await self.client.session_update(
                session_id,
                ToolCallStart(
                    session_update="tool_call",
                    tool_call_id="tc-1",
                    kind="read",
                    status="pending",
                    title="read x",
                ),
            )
            await self.client.session_update(
                session_id,
                ToolCallProgress(
                    session_update="tool_call_update",
                    tool_call_id="tc-1",
                    kind="read",
                    status="completed",
                    title="read x",
                ),
            )
            await self.client.session_update(
                session_id, UsageUpdate(session_update="usage_update", used=5, size=1000)
            )
        return SimpleNamespace(stop_reason=self.stop_reason)


def install_spawn(
    monkeypatch: pytest.MonkeyPatch,
    conn: FakeConn,
    proc: FakeProc,
    calls: list,
) -> None:
    @contextlib.asynccontextmanager
    async def fake_spawn(
        client: object,
        command: str,
        *args: str,
        cwd: str | None = None,
        env: dict | None = None,
    ):
        calls.append((client, command, args, cwd, env))
        conn.client = client
        proc.materialize_stderr()  # bind the reader to the running loop
        try:
            yield conn, proc
        except BaseException:
            # Body raised (e.g. timeout): leave returncode unset so the
            # host's own kill-on-exit path is exercised.
            raise
        else:
            # The real context manager terminates the agent on clean exit.
            proc.returncode = proc.returncode or 0

    monkeypatch.setattr(acp_host_module, "spawn_agent_process", fake_spawn)


async def _settle(
    result: Any = None, exc: BaseException | None = None, delay: float = 0.0
) -> Any:
    """Complete — immediately or after ``delay`` — with ``result`` or by
    raising ``exc``: task fuel for the prompt/watchdog race tests."""
    if delay:
        await asyncio.sleep(delay)
    if exc is not None:
        raise exc
    return result


def events_of_type(store: EventStore, type_: str) -> list[dict]:
    return [e for e in store.recent() if e["type"] == type_]


class TestRunHappyPath:
    def test_streams_events_and_returns_result(self, tmp_path, monkeypatch) -> None:
        store = EventStore()
        cfg = make_settings(tmp_path)
        conn, proc, calls = FakeConn(), FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)
        info = make_info()

        result = asyncio.run(AcpHost(cfg, store).run(info))

        assert isinstance(result, AcpRunResult)
        assert result.session_id == "sess-1"
        assert result.stop_reason == "end_turn"
        assert str(tmp_path / "ws" / info.id) == result.workspace

        kinds = [e["type"] for e in store.recent()]
        assert kinds == [
            "agent_session_started",
            "agent_message_chunk",
            "agent_tool_call",
            "agent_tool_call",
            "agent_usage",
            "agent_finished",
        ]
        started = events_of_type(store, "agent_session_started")[0]["data"]
        assert started["run_id"] == info.id
        assert started["session_id"] == "sess-1"
        assert started["protocol_version"] == 1
        assert events_of_type(store, "agent_message_chunk")[0]["data"]["text"] == "ACP-OK"
        tool_calls = events_of_type(store, "agent_tool_call")
        assert [tc["data"]["status"] for tc in tool_calls] == ["pending", "completed"]
        assert tool_calls[0]["data"]["run_id"] == info.id
        assert events_of_type(store, "agent_usage")[0]["data"]["used"] == 5
        finished = events_of_type(store, "agent_finished")[0]["data"]
        assert finished == {
            "run_id": info.id,
            "session_id": "sess-1",
            "stop_reason": "end_turn",
            "ok": True,
        }

    def test_spawns_opencode_acp_in_workspace(self, tmp_path, monkeypatch) -> None:
        cfg = make_settings(tmp_path, acp_opencode_bin="/bin/opencode-fake")
        conn, proc, calls = FakeConn(), FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)

        asyncio.run(AcpHost(cfg, EventStore()).run(make_info()))

        (client, command, args, cwd, env) = calls[0]
        assert isinstance(client, HostClient)
        assert command == "/bin/opencode-fake"
        assert args[0] == "acp"  # trace flags may follow; --cwd never does
        assert Path(cwd).is_dir()
        # the full parent env rides along (the SDK trims it otherwise),
        # minus the receiver's own webhook signing secret
        assert env is not None and env.get("PATH") == os.environ.get("PATH")
        assert "OS_WEBHOOK_SECRET" not in env
        # PaiR kill switch overrides any inherited value (pair-integrations
        # I1): a receiver run from a PaiR-managed terminal must not leak
        # dispatched sessions' tool events into the dev's PaiR feed.
        assert env.get("PAIR_NOTIFY") == "0"
        # new_session received the same workspace cwd
        assert conn.calls[1][1] == cwd

    def test_spawns_with_pair_notify_zero_even_when_parent_sets_it(
        self, tmp_path, monkeypatch
    ) -> None:
        # The dangerous shape: parent says PAIR_NOTIFY=1 (PaiR active) and
        # PAIR_TERMINAL points at the dev's pane — the child must still get
        # the kill switch; PAIR_TERMINAL riding along is harmless once
        # PAIR_NOTIFY=0 (the plugin gates on notify first).
        monkeypatch.setenv("PAIR_NOTIFY", "1")
        monkeypatch.setenv("PAIR_TERMINAL", "pty-probe")
        cfg = make_settings(tmp_path)
        conn, proc, calls = FakeConn(), FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)

        asyncio.run(AcpHost(cfg, EventStore()).run(make_info()))

        (_, _, _, _, env) = calls[0]
        assert env["PAIR_NOTIFY"] == "0"

    def test_spawns_with_codemode_agents_even_when_parent_disables_it(
        self, tmp_path, monkeypatch
    ) -> None:
        # Decision 15: the map starts its reviewers and verifiers through
        # agent(), which exists only behind this flag — the dangerous shape
        # is a parent that switched it off for interactive use.
        monkeypatch.setenv("OPENCODE_FLAGS", "-codemode_agents")
        cfg = make_settings(tmp_path)
        conn, proc, calls = FakeConn(), FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)

        asyncio.run(AcpHost(cfg, EventStore()).run(make_info()))

        (_, _, _, _, env) = calls[0]
        assert env["OPENCODE_FLAGS"] == "codemode_agents"

    def test_prompt_derived_from_envelope(self, tmp_path, monkeypatch) -> None:
        cfg = make_settings(tmp_path)
        conn, proc, calls = FakeConn(), FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)

        asyncio.run(AcpHost(cfg, EventStore()).run(make_info()))

        text = conn.prompt_texts[0]
        assert "owner/repo" in text
        assert "orchestration:plan" in text
        assert "d-1" in text

    def test_envelope_prompt_wins_when_present(self, tmp_path, monkeypatch) -> None:
        cfg = make_settings(tmp_path)
        conn, proc, calls = FakeConn(), FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)

        asyncio.run(AcpHost(cfg, EventStore()).run(make_info(prompt="custom prompt body")))

        assert conn.prompt_texts == ["custom prompt body"]

    def test_workspace_deny_config_written(self, tmp_path, monkeypatch) -> None:
        cfg = make_settings(tmp_path, acp_denied_tools=("bash", "write"))
        conn, proc, calls = FakeConn(), FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)

        asyncio.run(AcpHost(cfg, EventStore()).run(make_info()))

        config_path = Path(conn.calls[1][1]) / "opencode.json"
        config = json.loads(config_path.read_text())
        assert config["permission"] == {"bash": "deny", "write": "deny"}

    def test_workspace_without_denied_tools_has_no_config(
        self, tmp_path, monkeypatch
    ) -> None:
        cfg = make_settings(tmp_path)
        conn, proc, calls = FakeConn(), FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)

        asyncio.run(AcpHost(cfg, EventStore()).run(make_info()))

        assert not (Path(conn.calls[1][1]) / "opencode.json").exists()

    def test_deny_config_skipped_when_workspace_manages_own_config(
        self, tmp_path, monkeypatch
    ) -> None:
        # Bare-workspace skip: a scratch workspace that already manages its
        # own opencode config (e.g. materialized from a repo that ships one)
        # is left alone — the deny file must not fight it. (The clone-root
        # sibling never even reaches this branch: it returns at the
        # unconditional lived-in-checkout skip.)
        cfg = make_settings(tmp_path, acp_denied_tools=("bash",))
        info = make_info()
        (Path(cfg.acp_workspace_root) / info.id / ".opencode").mkdir(parents=True)
        conn, proc, calls = FakeConn(), FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)

        asyncio.run(AcpHost(cfg, EventStore()).run(info))

        assert not (Path(conn.calls[1][1]) / "opencode.json").exists()

    def test_workspace_root_tilde_expanded(self, tmp_path, monkeypatch) -> None:
        # .env.example documents the ~/ convention for the workspace knobs; a
        # directory literally named '~' under the process cwd would be the
        # failure mode without expansion.
        monkeypatch.setenv("HOME", str(tmp_path))
        cfg = make_settings(tmp_path, acp_workspace_root="~/swarm-acp-workspaces")
        conn, proc, calls = FakeConn(), FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)

        asyncio.run(AcpHost(cfg, EventStore()).run(make_info()))

        assert calls[0][3].startswith(str(tmp_path / "swarm-acp-workspaces"))

    def test_stderr_drained_with_redaction(self, tmp_path, monkeypatch, caplog) -> None:
        cfg = make_settings(tmp_path)
        conn = FakeConn()
        proc = FakeProc(stderr_text="connecting token=supersecret ok\n")
        calls: list = []
        install_spawn(monkeypatch, conn, proc, calls)

        with caplog.at_level("DEBUG", logger="webhook_receiver.acp_host"):
            asyncio.run(AcpHost(cfg, EventStore()).run(make_info()))

        assert "supersecret" not in caplog.text
        assert "token=<redacted>" in caplog.text

    def test_non_end_turn_stop_reason_still_succeeds(self, tmp_path, monkeypatch) -> None:
        cfg = make_settings(tmp_path)
        conn, proc, calls = FakeConn(stop_reason="refusal"), FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)

        result = asyncio.run(AcpHost(cfg, EventStore()).run(make_info()))

        assert result.stop_reason == "refusal"


class TestHarnessTrace:
    """S1 — the harness log tap (docs/plans/harness-trace-parity.md D1/D7)."""

    def test_spawn_requests_print_logs_at_info_by_default(
        self, tmp_path, monkeypatch
    ) -> None:
        cfg = make_settings(tmp_path)
        conn, proc, calls = FakeConn(), FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)

        asyncio.run(AcpHost(cfg, EventStore()).run(make_info()))

        args = calls[0][2]
        assert args[0] == "acp"
        assert args[1:] == ("--print-logs", "--log-level", "info")

    def test_harness_log_level_setting_reaches_the_spawn(
        self, tmp_path, monkeypatch
    ) -> None:
        cfg = make_settings(tmp_path, acp_harness_log_level="DEBUG")
        conn, proc, calls = FakeConn(), FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)

        asyncio.run(AcpHost(cfg, EventStore()).run(make_info()))

        # a legacy uppercase value still reaches the CLI lowercased
        assert calls[0][2][1:] == ("--print-logs", "--log-level", "debug")

    def test_trace_disabled_spawns_no_log_flags(self, tmp_path, monkeypatch) -> None:
        cfg = make_settings(tmp_path, acp_trace_enabled=False)
        conn, proc, calls = FakeConn(), FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)

        asyncio.run(AcpHost(cfg, EventStore()).run(make_info()))

        args = calls[0][2]
        assert args == ("acp",)  # no --print-logs / --log-level

    def test_stderr_surfaced_at_info_with_harness_label(
        self, tmp_path, monkeypatch, caplog
    ) -> None:
        cfg = make_settings(tmp_path)
        conn, calls = FakeConn(), []
        proc = FakeProc(stderr_text="message=loop session.id=ses-1 step=2\n")
        install_spawn(monkeypatch, conn, proc, calls)

        with caplog.at_level("INFO", logger="webhook_receiver.acp_host"):
            asyncio.run(AcpHost(cfg, EventStore()).run(make_info()))

        harness = [r for r in caplog.records if "[harness]" in r.getMessage()]
        assert harness, "the harness line never reached the logger"
        assert all(r.levelno == logging.INFO for r in harness)
        assert "message=loop session.id=ses-1 step=2" in harness[0].getMessage()

    def test_trace_disabled_keeps_stderr_at_debug(
        self, tmp_path, monkeypatch, caplog
    ) -> None:
        cfg = make_settings(tmp_path, acp_trace_enabled=False)
        conn, calls = FakeConn(), []
        proc = FakeProc(stderr_text="message=loop step=2\n")
        install_spawn(monkeypatch, conn, proc, calls)

        with caplog.at_level("DEBUG", logger="webhook_receiver.acp_host"):
            asyncio.run(AcpHost(cfg, EventStore()).run(make_info()))

        harness = [r for r in caplog.records if "[harness]" in r.getMessage()]
        assert harness, "stderr must still be drained when trace capture is off"
        assert all(r.levelno == logging.DEBUG for r in harness)

    def test_harness_lines_are_redacted(self, tmp_path, monkeypatch, caplog) -> None:
        cfg = make_settings(tmp_path)
        conn, calls = FakeConn(), []
        proc = FakeProc(stderr_text="connecting token=supersecret ok\n")
        install_spawn(monkeypatch, conn, proc, calls)

        with caplog.at_level("INFO", logger="webhook_receiver.acp_host"):
            asyncio.run(AcpHost(cfg, EventStore()).run(make_info()))

        assert "supersecret" not in caplog.text
        assert "token=<redacted>" in caplog.text

    def test_run_writes_trace_artifacts(self, tmp_path, monkeypatch) -> None:
        """S2: one run leaves harness.log + manifest.json under the trace root."""
        cfg = make_settings(tmp_path)
        conn, calls = FakeConn(), []
        proc = FakeProc(stderr_text="message=loop step=0\nmessage=stream modelID=x\n")
        install_spawn(monkeypatch, conn, proc, calls)
        info = make_info()

        asyncio.run(AcpHost(cfg, EventStore()).run(info))

        run_dir = tmp_path / "trace" / info.id
        lines = (run_dir / "harness.log").read_text(encoding="utf-8").splitlines()
        assert lines == ["message=loop step=0", "message=stream modelID=x"]

        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["run_id"] == info.id
        assert manifest["delivery_id"] == "d-1"
        assert manifest["repo"] == "owner/repo"
        assert manifest["label"] == "orchestration:plan"
        assert manifest["session_id"] == "sess-1"
        assert manifest["ok"] is True
        assert manifest["stop_reason"] == "end_turn"
        assert manifest["started_at"] and manifest["ended_at"]
        assert manifest["workspace"]  # the session cwd, for joining back

    def test_trace_disabled_writes_no_artifacts(self, tmp_path, monkeypatch) -> None:
        cfg = make_settings(tmp_path, acp_trace_enabled=False)
        conn, calls = FakeConn(), []
        proc = FakeProc(stderr_text="message=loop step=0\n")
        install_spawn(monkeypatch, conn, proc, calls)

        asyncio.run(AcpHost(cfg, EventStore()).run(make_info()))

        assert not (tmp_path / "trace").exists()

    def test_failed_run_records_the_error_in_the_manifest(
        self, tmp_path, monkeypatch
    ) -> None:
        cfg = make_settings(tmp_path)
        conn, calls = FakeConn(prompt_exc=RuntimeError("boom")), []
        proc = FakeProc(stderr_text="message=loop step=0\n")
        install_spawn(monkeypatch, conn, proc, calls)
        info = make_info()

        with pytest.raises(AcpHostError):
            asyncio.run(AcpHost(cfg, EventStore()).run(info))

        run_dir = tmp_path / "trace" / info.id
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["ok"] is False
        assert "boom" in manifest["error"]
        assert manifest["ended_at"]
        # The lines written before the failure survive.
        assert (run_dir / "harness.log").read_text(encoding="utf-8").startswith(
            "message=loop step=0"
        )

    def test_harness_log_file_is_redacted(self, tmp_path, monkeypatch) -> None:
        cfg = make_settings(tmp_path)
        conn, calls = FakeConn(), []
        proc = FakeProc(stderr_text="connecting token=supersecret ok\n")
        install_spawn(monkeypatch, conn, proc, calls)
        info = make_info()

        asyncio.run(AcpHost(cfg, EventStore()).run(info))

        text = (tmp_path / "trace" / info.id / "harness.log").read_text(
            encoding="utf-8"
        )
        assert "supersecret" not in text
        assert "token=<redacted>" in text


class TestCloneRootWorkspace:
    """ACP_CLONE_ROOT: the session cwd is the envelope repo's checkout."""

    def test_both_environment_knobs_fail_fast(self, tmp_path) -> None:
        # Dual agent environments (dispatch-in-live-checkout plan): clone and
        # sandbox are mutually exclusive — the bridge would silently shadow
        # the clone checkout, so construction fails instead.
        cfg = make_settings(
            tmp_path,
            sandbox_enabled=True,
            sandbox_api_url="http://sandbox.test",
            acp_clone_root=str(tmp_path / "clones"),
        )

        with pytest.raises(AcpHostError, match="mutually exclusive"):
            AcpHost(cfg, EventStore())

    def test_injected_bridge_with_clone_root_fails_fast(self, tmp_path) -> None:
        # The injected-bridge DI seam counts as the sandbox environment: a
        # caller passing both must fail at construction, or the bridge would
        # silently shadow the clone exactly as SANDBOX_ENABLED would.
        cfg = make_settings(tmp_path, acp_clone_root=str(tmp_path / "clones"))

        with pytest.raises(AcpHostError, match="mutually exclusive"):
            AcpHost(cfg, EventStore(), bridge=object())

    def test_session_runs_in_repo_checkout(self, tmp_path, monkeypatch) -> None:
        clones = tmp_path / "clones"
        make_clone(clones / "repo", "owner/repo")
        cfg = make_settings(tmp_path, acp_clone_root=str(clones))
        conn, proc, calls = FakeConn(), FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)

        result = asyncio.run(AcpHost(cfg, EventStore()).run(make_info()))

        assert result.workspace == str(clones / "repo")
        # spawn cwd and new_session both point at the checkout
        assert calls[0][3] == str(clones / "repo")
        assert conn.calls[1][1] == str(clones / "repo")

    def test_owner_prefix_stripped_from_repo_name(self, tmp_path, monkeypatch) -> None:
        clones = tmp_path / "clones"
        make_clone(clones / "repo", "intel-agency/repo")
        cfg = make_settings(tmp_path, acp_clone_root=str(clones))
        conn, proc, calls = FakeConn(), FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)

        asyncio.run(AcpHost(cfg, EventStore()).run(make_info(repo="intel-agency/repo")))

        assert calls[0][3] == str(clones / "repo")

    def test_traversal_repo_name_fails_closed(self, tmp_path, monkeypatch) -> None:
        # The name segment is validated before path composition: a
        # non-webhook caller (acp_smoke takes --repo verbatim) must not be
        # able to resolve above the clone root.
        cfg = make_settings(tmp_path, acp_clone_root=str(tmp_path / "clones"))
        conn, proc, calls = FakeConn(), FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)

        with pytest.raises(AcpHostError, match="invalid repo name"):
            asyncio.run(AcpHost(cfg, EventStore()).run(make_info(repo="x/..")))
        # fail-closed pre-spawn: nothing ran, no scratch dir created
        assert calls == []
        assert not (tmp_path / "ws").exists()

    def test_clone_identity_mismatch_fails_closed(self, tmp_path, monkeypatch) -> None:
        # Same-named checkouts of different owners (e.g. a fork — the app
        # can cover multiple accounts/orgs) must not receive each other's
        # sessions: the checkout's origin must match the envelope's repo.
        clones = tmp_path / "clones"
        make_clone(clones / "repo", "someone-else/repo")
        cfg = make_settings(tmp_path, acp_clone_root=str(clones))
        conn, proc, calls = FakeConn(), FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)

        with pytest.raises(AcpHostError, match="identity mismatch"):
            asyncio.run(AcpHost(cfg, EventStore()).run(make_info()))
        assert calls == []

    def test_git_worktree_checkout_accepted(self, tmp_path, monkeypatch) -> None:
        # A `git worktree add` checkout has .git as a FILE (gitdir: pointer),
        # so the existence check must not require a directory (M2
        # worktree-per-impl lands exactly here). The identity check is
        # orthogonal — mocked here, a real worktree of a temp repo is overkill.
        clones = tmp_path / "clones"
        repo = clones / "repo"
        repo.mkdir(parents=True)
        (repo / ".git").write_text("gitdir: /elsewhere/repo/.git/worktrees/w\n")
        async def checkout_ok(self, workspace, expected):
            return True

        monkeypatch.setattr(AcpHost, "_checkout_is_repo", checkout_ok)
        cfg = make_settings(tmp_path, acp_clone_root=str(clones))
        conn, proc, calls = FakeConn(), FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)

        result = asyncio.run(AcpHost(cfg, EventStore()).run(make_info()))

        assert result.workspace == str(repo)

    def test_missing_checkout_fails_closed(self, tmp_path, monkeypatch) -> None:
        cfg = make_settings(tmp_path, acp_clone_root=str(tmp_path / "clones"))
        conn, proc, calls = FakeConn(), FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)
        store = EventStore()

        with pytest.raises(AcpHostError, match="clone checkout not found"):
            asyncio.run(AcpHost(cfg, store).run(make_info()))
        # fail-closed pre-session: nothing spawned, no scratch dir created
        assert calls == []
        assert not (tmp_path / "ws").exists()
        # _prepare_workspace raises before run()'s try, so unlike every
        # post-spawn failure no agent_finished {ok: false} is emitted —
        # pinned so moving it inside the try is a reviewed decision.
        assert store.recent() == []

    def test_deny_config_skipped_for_clone_root_without_own_config(
        self, tmp_path, monkeypatch, caplog
    ) -> None:
        # A checkout the launcher did not seed (no .opencode/opencode.json)
        # is still lived-in: the host never writes into it — the runtime
        # permission policy is the backstop there, not a stray config file
        # that would dirty git status. ACP_DENIED_TOOLS is enforced only via
        # that deny file (the runtime policy never consults the knob), so
        # the skip must say so instead of silently dropping it.
        clones = tmp_path / "clones"
        make_clone(clones / "repo", "owner/repo")
        cfg = make_settings(
            tmp_path, acp_clone_root=str(clones), acp_denied_tools=("bash",)
        )
        conn, proc, calls = FakeConn(), FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)

        with caplog.at_level("WARNING", logger="webhook_receiver.acp_host"):
            asyncio.run(AcpHost(cfg, EventStore()).run(make_info()))

        assert not (clones / "repo" / "opencode.json").exists()
        assert "ACP_DENIED_TOOLS not applied" in caplog.text


class TestRunFailures:
    def test_prompt_exception_raises_and_emits_failed_finished(
        self, tmp_path, monkeypatch
    ) -> None:
        store = EventStore()
        cfg = make_settings(tmp_path)
        conn = FakeConn(prompt_exc=RuntimeError("boom"))
        install_spawn(monkeypatch, conn, FakeProc(), [])

        with pytest.raises(AcpHostError, match="boom"):
            asyncio.run(AcpHost(cfg, store).run(make_info()))

        finished = events_of_type(store, "agent_finished")[0]["data"]
        assert finished["ok"] is False
        assert "boom" in finished["error"]
        assert finished["stop_reason"] is None

    def test_prompt_timeout_raises_acp_host_error(self, tmp_path, monkeypatch) -> None:
        store = EventStore()
        cfg = make_settings(tmp_path)
        conn = FakeConn(delay=5.0)
        proc = FakeProc()
        install_spawn(monkeypatch, conn, proc, [])

        with pytest.raises(AcpHostError, match="timed out"):
            asyncio.run(AcpHost(cfg, store).run(make_info()))

        assert events_of_type(store, "agent_finished")[0]["data"]["ok"] is False
        # Orphan hygiene: the stuck process was killed despite the fake
        # context manager's clean-exit simulation.
        assert proc.killed is True

    def test_idle_watchdog_kills_silent_run(self, tmp_path, monkeypatch) -> None:
        # A run that goes silent (no session updates) dies on the idle
        # limit with a precise reason — even with the hard ceiling off.
        store = EventStore()
        cfg = make_settings(tmp_path, acp_idle_timeout=0.1, acp_prompt_timeout=0.0)
        conn = FakeConn(delay=5.0)  # silent hang: delay, no heartbeats
        proc = FakeProc()
        install_spawn(monkeypatch, conn, proc, [])

        with pytest.raises(AcpHostError, match="idle watchdog"):
            asyncio.run(AcpHost(cfg, store).run(make_info()))

        finished = events_of_type(store, "agent_finished")[0]["data"]
        assert finished["ok"] is False
        assert "no session updates" in finished["error"]
        assert proc.killed is True

    def test_idle_watchdog_spares_live_run(self, tmp_path, monkeypatch) -> None:
        # Owner decision 2026-10-17: a live session is never killed on
        # elapsed time. Total runtime (0.6s) far exceeds the idle limit
        # (0.1s), but heartbeats arrive every 0.02s — the run completes.
        store = EventStore()
        cfg = make_settings(tmp_path, acp_idle_timeout=0.1, acp_prompt_timeout=0.0)
        conn = FakeConn(delay=0.6, update_interval=0.02)
        install_spawn(monkeypatch, conn, FakeProc(), [])

        result = asyncio.run(AcpHost(cfg, store).run(make_info()))

        assert result.session_id == "sess-1"
        assert result.stop_reason == "end_turn"

    def test_hard_ceiling_binds_when_set(self, tmp_path, monkeypatch) -> None:
        # The ceiling is opt-in: with it set, even a heartbeating run dies
        # at the ceiling with the ceiling reason.
        store = EventStore()
        cfg = make_settings(tmp_path, acp_idle_timeout=0.1, acp_prompt_timeout=0.3)
        conn = FakeConn(delay=5.0, update_interval=0.02)  # alive but over
        proc = FakeProc()
        install_spawn(monkeypatch, conn, proc, [])

        with pytest.raises(AcpHostError, match="hard ceiling"):
            asyncio.run(AcpHost(cfg, store).run(make_info()))

        finished = events_of_type(store, "agent_finished")[0]["data"]
        assert finished["ok"] is False
        assert "ACP_PROMPT_TIMEOUT" in finished["error"]
        assert proc.killed is True

    def test_idle_budget_starts_at_prompt_not_handshake(
        self, tmp_path, monkeypatch
    ) -> None:
        # Spawn + initialize + new_session must not debit the idle budget
        # (PR #50 review): a handshake slower than the idle limit followed
        # by a heartbeating prompt completes instead of dying on the
        # watchdog's first poll.
        store = EventStore()
        cfg = make_settings(tmp_path, acp_idle_timeout=0.15, acp_prompt_timeout=0.0)
        conn = FakeConn(delay=0.6, update_interval=0.02, init_delay=0.3)
        install_spawn(monkeypatch, conn, FakeProc(), [])

        result = asyncio.run(AcpHost(cfg, store).run(make_info()))

        assert result.session_id == "sess-1"
        assert result.stop_reason == "end_turn"

    def test_harness_stderr_keeps_silent_run_alive(
        self, tmp_path, monkeypatch
    ) -> None:
        # Secondary liveness signal (PR #50 review): harness stderr lines
        # reset the idle clock, so a run with NO session updates at all —
        # but a harness still logging — survives past the idle limit (the
        # old orchestrator-service watchdog's stderr-growth signal,
        # ported).
        store = EventStore()
        cfg = make_settings(tmp_path, acp_idle_timeout=0.1, acp_prompt_timeout=0.0)
        conn = FakeConn(delay=0.6)  # silent hang: no update_interval
        proc = FakeProc(stderr_stream=TimedStderr("model call\n" * 60, 0.02))
        install_spawn(monkeypatch, conn, proc, [])

        result = asyncio.run(AcpHost(cfg, store).run(make_info()))

        assert result.session_id == "sess-1"
        assert result.stop_reason == "end_turn"

    def test_prompt_cancelled_fails_with_no_verdict_error(
        self, tmp_path, monkeypatch
    ) -> None:
        # The SDK cancelling the prompt coroutine (connection loss) leaves
        # the watchdog pending: the run fails with the honest no-verdict
        # error instead of InvalidStateError off the pending task's
        # unset exception (PR #50 review).
        store = EventStore()
        cfg = make_settings(tmp_path, acp_idle_timeout=0.1, acp_prompt_timeout=0.0)
        conn = FakeConn(prompt_exc=asyncio.CancelledError())
        install_spawn(monkeypatch, conn, FakeProc(), [])

        with pytest.raises(
            AcpHostError, match="prompt ended cancelled with no verdict"
        ):
            asyncio.run(AcpHost(cfg, store).run(make_info()))

        finished = events_of_type(store, "agent_finished")[0]["data"]
        assert finished["ok"] is False
        assert "no verdict" in finished["error"]

    def test_spawn_failure_raises_acp_host_error(self, tmp_path, monkeypatch) -> None:
        store = EventStore()
        cfg = make_settings(tmp_path)

        @contextlib.asynccontextmanager
        async def failing_spawn(
            client: object,
            command: str,
            *args: str,
            cwd: str | None = None,
            env: dict | None = None,
        ):
            raise AcpHostError("cannot spawn")
            yield  # pragma: no cover

        monkeypatch.setattr(acp_host_module, "spawn_agent_process", failing_spawn)

        with pytest.raises(AcpHostError, match="cannot spawn"):
            asyncio.run(AcpHost(cfg, store).run(make_info()))

        finished = events_of_type(store, "agent_finished")
        assert finished[0]["data"]["ok"] is False

    def test_unexpected_session_id_missing_still_reports(self, tmp_path, monkeypatch) -> None:
        # Failure before new_session: agent_finished carries no session id.
        store = EventStore()
        cfg = make_settings(tmp_path)

        conn = FakeConn()

        async def failing_initialize(protocol_version: int, **_: object):
            raise RuntimeError("init refused")

        conn.initialize = failing_initialize  # type: ignore[method-assign]
        install_spawn(monkeypatch, conn, FakeProc(), [])

        with pytest.raises(AcpHostError, match="init refused"):
            asyncio.run(AcpHost(cfg, store).run(make_info()))

        finished = events_of_type(store, "agent_finished")[0]["data"]
        assert finished["session_id"] is None
        assert finished["ok"] is False


class TestResolvePromptRace:
    """_resolve_prompt_race (PR #50 review): the both-done prompt/watchdog
    race resolves to one honest outcome, with both tasks' outcomes read
    guarded — never InvalidStateError off a pending task."""

    def test_prompt_result_wins_with_watchdog_pending(self) -> None:
        async def scenario() -> None:
            outcome = SimpleNamespace(stop_reason="end_turn")
            prompt_task = asyncio.ensure_future(_settle(outcome))
            watchdog_task = asyncio.ensure_future(_settle(delay=60))
            await asyncio.sleep(0)  # prompt settles; watchdog mid-sleep
            assert _resolve_prompt_race(prompt_task, watchdog_task) is outcome
            watchdog_task.cancel()
            await asyncio.gather(watchdog_task, return_exceptions=True)

        asyncio.run(scenario())

    def test_prompt_exception_raises_with_watchdog_pending(self) -> None:
        async def scenario() -> None:
            prompt_task = asyncio.ensure_future(_settle(exc=RuntimeError("boom")))
            watchdog_task = asyncio.ensure_future(_settle(delay=60))
            await asyncio.sleep(0)
            with pytest.raises(RuntimeError, match="boom"):
                _resolve_prompt_race(prompt_task, watchdog_task)
            watchdog_task.cancel()
            await asyncio.gather(watchdog_task, return_exceptions=True)

        asyncio.run(scenario())

    def test_watchdog_kill_reason_wins_when_both_done(self) -> None:
        async def scenario() -> None:
            # Correlated race: the hung stream errors out right as the
            # idle deadline expires — the kill reason is the diagnosis,
            # not the follow-on channel error.
            prompt_task = asyncio.ensure_future(
                _settle(exc=RuntimeError("channel broke"))
            )
            watchdog_task = asyncio.ensure_future(
                _settle(exc=SessionWatchdogTimeout("idle watchdog killed the run"))
            )
            await asyncio.sleep(0)
            with pytest.raises(SessionWatchdogTimeout, match="idle watchdog killed"):
                _resolve_prompt_race(prompt_task, watchdog_task)
            # The sibling's outcome stays readable after resolution —
            # run()'s finally retrieves it exactly this way.
            assert isinstance(prompt_task.exception(), RuntimeError)

        asyncio.run(scenario())

    def test_finished_prompt_beats_same_turn_ceiling(self) -> None:
        async def scenario() -> None:
            # Ceiling verdict landing in the same turn the prompt answered:
            # a run that returned a result succeeded.
            outcome = SimpleNamespace(stop_reason="end_turn")
            prompt_task = asyncio.ensure_future(_settle(outcome))
            watchdog_task = asyncio.ensure_future(
                _settle(exc=SessionWatchdogTimeout("hard ceiling"))
            )
            await asyncio.sleep(0)
            assert _resolve_prompt_race(prompt_task, watchdog_task) is outcome
            watchdog_task.exception()  # consume the sibling's verdict

        asyncio.run(scenario())

    def test_cancelled_prompt_pending_watchdog_reports_no_verdict(self) -> None:
        async def scenario() -> None:
            prompt_task = asyncio.ensure_future(_settle(delay=60))
            watchdog_task = asyncio.ensure_future(_settle(delay=60))
            await asyncio.sleep(0)
            prompt_task.cancel()
            await asyncio.gather(prompt_task, return_exceptions=True)
            with pytest.raises(
                AcpHostError, match="prompt ended cancelled with no verdict"
            ):
                _resolve_prompt_race(prompt_task, watchdog_task)
            watchdog_task.cancel()
            await asyncio.gather(watchdog_task, return_exceptions=True)

        asyncio.run(scenario())


class TestResolveOpencodeBin:
    def test_explicit_setting_wins(self, tmp_path: Path) -> None:
        cfg = make_settings(tmp_path, acp_opencode_bin="/opt/oc")
        assert resolve_opencode_bin(cfg) == "/opt/oc"

    def test_path_lookup_second(self, tmp_path: Path, monkeypatch) -> None:
        cfg = make_settings(tmp_path, acp_opencode_bin="")
        monkeypatch.setattr(acp_host_module.shutil, "which", lambda name: "/usr/bin/oc")
        assert resolve_opencode_bin(cfg) == "/usr/bin/oc"

    def test_home_default_third(self, tmp_path: Path, monkeypatch) -> None:
        cfg = make_settings(tmp_path, acp_opencode_bin="")
        monkeypatch.setattr(acp_host_module.shutil, "which", lambda name: None)
        monkeypatch.setenv("HOME", str(tmp_path))
        (tmp_path / ".opencode" / "bin").mkdir(parents=True)
        (tmp_path / ".opencode" / "bin" / "opencode").write_text("#!/bin/sh\n")
        assert resolve_opencode_bin(cfg) == str(tmp_path / ".opencode" / "bin" / "opencode")

    def test_missing_binary_raises(self, tmp_path: Path, monkeypatch) -> None:
        cfg = make_settings(tmp_path, acp_opencode_bin="")
        monkeypatch.setattr(acp_host_module.shutil, "which", lambda name: None)
        monkeypatch.setenv("HOME", str(tmp_path / "nonexistent-home"))
        with pytest.raises(AcpHostError, match="opencode binary not found"):
            resolve_opencode_bin(cfg)


class TestBuildPrompt:
    def test_derived_prompt_names_repo_event_label(self) -> None:
        text = build_prompt(make_info())
        assert "owner/repo" in text
        assert "issues" in text
        assert "labeled" in text
        assert "orchestration:plan" in text

    def test_envelope_prompt_preferred(self) -> None:
        assert build_prompt(make_info(prompt="p")) == "p"


class TestHostClientMapping:
    """session_update kinds -> EventStore contract (module docstring table)."""

    def make_client(self) -> tuple[HostClient, EventStore]:
        store = EventStore()
        return HostClient(make_settings(Path("/tmp")), store, run_id="run-1"), store

    def test_chunk_without_text_passes_through_as_agent_update(self) -> None:
        client, store = self.make_client()

        async def main() -> None:
            await client.session_update(
                "s",
                SimpleNamespace(session_update="agent_message_chunk", content=SimpleNamespace()),
            )

        asyncio.run(main())
        data = events_of_type(store, "agent_update")[0]["data"]
        assert data["kind"] == "agent_message_chunk"  # never silently dropped

    def test_user_and_thought_chunks_emit_with_text(self) -> None:
        client, store = self.make_client()

        async def main() -> None:
            await client.session_update(
                "s",
                UserMessageChunk(
                    session_update="user_message_chunk",
                    content=TextContentBlock(type="text", text="the prompt"),
                ),
            )
            await client.session_update(
                "s",
                AgentThoughtChunk(
                    session_update="agent_thought_chunk",
                    content=TextContentBlock(type="text", text="reasoning"),
                ),
            )

        asyncio.run(main())
        user = events_of_type(store, "user_message_chunk")[0]["data"]
        thought = events_of_type(store, "agent_thought_chunk")[0]["data"]
        assert user == {"run_id": "run-1", "text": "the prompt"}
        assert thought == {"run_id": "run-1", "text": "reasoning"}

    def test_plan_kinds_emit_wire_shaped_payloads(self) -> None:
        client, store = self.make_client()
        entry = PlanEntry(content="write plan", priority="high", status="pending")

        async def main() -> None:
            await client.session_update(
                "s", AgentPlanUpdate(session_update="plan", entries=[entry])
            )
            await client.session_update(
                "s",
                AgentPlanContentUpdate(
                    session_update="plan_update",
                    plan=PlanUpdateItems(
                        plan_id="p-1", entries=[entry], type="items"
                    ),
                ),
            )
            await client.session_update(
                "s",
                AgentPlanRemovedUpdate(
                    session_update="plan_removed", plan_id="p-1"
                ),
            )

        asyncio.run(main())
        plan = events_of_type(store, "agent_plan")[0]["data"]
        update = events_of_type(store, "agent_plan_update")[0]["data"]
        removed = events_of_type(store, "agent_plan_removed")[0]["data"]
        assert plan["entries"] == [
            {
                "content": "write plan",
                "priority": "high",
                "status": "pending",
                "_meta": None,
            }
        ]
        assert update["plan"]["planId"] == "p-1"  # wire field names, one-to-one
        assert update["plan"]["type"] == "items"
        assert removed["plan_id"] == "p-1"

    def test_commands_mode_session_info_config_emit(self) -> None:
        client, store = self.make_client()

        async def main() -> None:
            await client.session_update(
                "s",
                AvailableCommandsUpdate(
                    session_update="available_commands_update",
                    available_commands=[
                        AvailableCommand(name="research_codebase", description="d")
                    ],
                ),
            )
            await client.session_update(
                "s",
                CurrentModeUpdate(
                    session_update="current_mode_update", current_mode_id="build"
                ),
            )
            await client.session_update(
                "s",
                SessionInfoUpdate(
                    session_update="session_info_update",
                    title="t1",
                    updated_at="2026-10-15T00:00:00Z",
                ),
            )
            await client.session_update(
                "s",
                ConfigOptionUpdate(
                    session_update="config_option_update",
                    config_options=[
                        SessionConfigOptionBoolean(
                            id="opt-1",
                            name="Opt",
                            value=True,
                            currentValue=True,
                            type="boolean",
                        )
                    ],
                ),
            )

        asyncio.run(main())
        commands = events_of_type(store, "agent_commands_update")[0]["data"]
        mode = events_of_type(store, "agent_mode_update")[0]["data"]
        info = events_of_type(store, "agent_session_info")[0]["data"]
        config = events_of_type(store, "agent_config_update")[0]["data"]
        assert commands["commands"][0]["name"] == "research_codebase"
        assert mode["mode_id"] == "build"
        assert info == {
            "run_id": "run-1",
            "title": "t1",
            "updated_at": "2026-10-15T00:00:00Z",
        }
        assert config["options"][0]["id"] == "opt-1"

    def test_unknown_kind_passes_through_as_agent_update(self) -> None:
        client, store = self.make_client()

        async def main() -> None:
            await client.session_update(
                "s", SimpleNamespace(session_update="future_kind", custom=1)
            )

        asyncio.run(main())
        data = events_of_type(store, "agent_update")[0]["data"]
        assert data["run_id"] == "run-1"
        assert data["kind"] == "future_kind"
        assert "payload" in data  # never dropped, always inspectable

    def test_usage_fallback_signature_warns_once_with_event(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        # D4 canary: the 2026-10-23 authless free-tier fallback's live
        # signature (262144-token window, cost 0.0) warns once and surfaces
        # as an agent_update so the run detail shows it.
        client, store = self.make_client()
        update = UsageUpdate(
            session_update="usage_update",
            used=1,
            size=262144,
            cost=Cost(amount=0.0, currency="USD"),
        )

        async def main() -> None:
            await client.session_update("s", update)
            await client.session_update("s", update)

        with caplog.at_level("WARNING", logger="webhook_receiver.acp_host"):
            asyncio.run(main())

        canary = events_of_type(store, "agent_update")
        assert len(canary) == 1  # once per run, not per usage update
        assert canary[0]["data"]["kind"] == "fallback_model_canary"
        assert canary[0]["data"]["run_id"] == "run-1"
        assert canary[0]["data"]["payload"] == {"size": 262144, "cost": 0.0}
        assert "fallback model canary" in caplog.text
        # every usage update still maps to agent_usage untouched
        assert len(events_of_type(store, "agent_usage")) == 2

    def test_usage_pinned_signature_does_not_warn(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        client, store = self.make_client()

        async def main() -> None:
            await client.session_update(
                "s",
                UsageUpdate(
                    session_update="usage_update",
                    used=5,
                    size=1000000,
                    cost=Cost(amount=0.024, currency="USD"),
                ),
            )

        with caplog.at_level("WARNING", logger="webhook_receiver.acp_host"):
            asyncio.run(main())

        assert not events_of_type(store, "agent_update")
        assert "fallback model canary" not in caplog.text

    _EXPECTED_EVENTS = {
        "user_message_chunk": "user_message_chunk",
        "agent_message_chunk": "agent_message_chunk",
        "agent_thought_chunk": "agent_thought_chunk",
        "tool_call": "agent_tool_call",
        "tool_call_update": "agent_tool_call",
        "usage_update": "agent_usage",
        "plan": "agent_plan",
        "plan_update": "agent_plan_update",
        "plan_removed": "agent_plan_removed",
        "available_commands_update": "agent_commands_update",
        "current_mode_update": "agent_mode_update",
        "session_info_update": "agent_session_info",
        "config_option_update": "agent_config_update",
    }

    def test_every_sdk_kind_maps_to_a_typed_event(self) -> None:
        client, store = self.make_client()

        async def main() -> None:
            for kind in self._EXPECTED_EVENTS:
                update: Any = SimpleNamespace(session_update=kind)
                if "chunk" in kind:  # chunk kinds carry their text on .content
                    update.content = SimpleNamespace(text="x")
                await client.session_update("s", update)

        asyncio.run(main())
        emitted = {item["type"] for item in store.recent()}
        for kind, event in self._EXPECTED_EVENTS.items():
            assert event in emitted, f"{kind} did not emit {event}"
        assert "agent_update" not in emitted  # nothing fell through

    def test_mapping_covers_the_pinned_sdk(self) -> None:
        """ALL-traces drift guard: when the pinned SDK grows a new
        ``session_update`` discriminator, this fails until the mapping is
        taught (the new kind would otherwise arrive as ``agent_update``)."""
        import typing

        from acp import schema

        kinds: set[str] = set()
        for name in dir(schema):
            cls = getattr(schema, name)
            if not isinstance(cls, type):
                continue
            try:
                hints = typing.get_type_hints(cls)
            except Exception:
                continue
            for literal in typing.get_args(hints.get("session_update") or ()):
                if isinstance(literal, str):
                    kinds.add(literal)
        assert kinds == set(self._EXPECTED_EVENTS)

    def test_request_permission_applies_policy_and_emits(self) -> None:
        client, store = self.make_client()
        tool_call = ToolCallStart(
            session_update="tool_call",
            tool_call_id="tc-9",
            kind="read",
            status="pending",
            title="read notes.md",
        )
        options = [
            PermissionOption(option_id="allow", name="Allow", kind="allow_always"),
            PermissionOption(option_id="reject", name="Reject", kind="reject_once"),
        ]

        response = asyncio.run(client.request_permission("s", tool_call, options))

        assert response.outcome.option_id == "allow"
        emitted = events_of_type(store, "agent_permission")[0]["data"]
        assert emitted["run_id"] == "run-1"
        assert emitted["title"] == "read notes.md"
        assert emitted["action"] == "allow_always"

    def test_request_permission_deny_pattern_rejects(self) -> None:
        store = EventStore()
        cfg = make_settings(Path("/tmp"), acp_deny_patterns=("rm\\s+-rf",))
        client = HostClient(cfg, store, run_id="run-1")
        tool_call = ToolCallStart(
            session_update="tool_call",
            tool_call_id="tc-9",
            kind="execute",
            status="pending",
            title="bash",
            raw_input={"command": "rm -rf /"},
        )
        options = [
            PermissionOption(option_id="allow", name="Allow", kind="allow_once"),
            PermissionOption(option_id="reject", name="Reject", kind="reject_once"),
        ]

        response = asyncio.run(client.request_permission("s", tool_call, options))

        assert response.outcome.option_id == "reject"
        emitted = events_of_type(store, "agent_permission")[0]["data"]
        assert emitted["action"] == "reject"
        assert "deny pattern" in emitted["reason"]


class TestBuildSessionEnv:
    """The environment handed to a dispatched opencode process."""

    @staticmethod
    def _frozen_settings(
        tmp_path: Path, bundle: Path, **extra: object
    ) -> Settings:
        return make_settings(
            tmp_path, acp_opencode_bin="", acp_frozen_client_dir=str(bundle), **extra
        )

    def test_unfrozen_mode_passes_the_whole_environment_minus_the_secret(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("OS_WEBHOOK_SECRET", "fake-secret-for-testing")
        monkeypatch.setenv("PAIR_NOTIFY", "1")
        monkeypatch.setenv("SOME_INHERITED_VARIABLE", "rides-along")
        monkeypatch.setenv("OPENCODE_FLAGS", "-codemode_agents")

        env = build_session_env(make_settings(tmp_path))

        assert env["SOME_INHERITED_VARIABLE"] == "rides-along"
        assert "OS_WEBHOOK_SECRET" not in env
        assert env["PAIR_NOTIFY"] == "0"
        # Decision 15: the map starts child sessions through agent(), which
        # exists only behind this flag — never left to the inherited value
        assert env["OPENCODE_FLAGS"] == "codemode_agents"

    def test_frozen_mode_is_the_allowlist_plus_the_freeze_overrides(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("Z_AI_API_KEY", "fake-zai-key-for-testing")
        monkeypatch.setenv("ALIBABA_TOKEN_PLAN_API_KEY", "fake-alibaba-key-for-testing")
        monkeypatch.setenv("AN_UNRELATED_PERSONAL_TOKEN", "must-not-leak")
        monkeypatch.setenv("OS_WEBHOOK_SECRET", "fake-secret-for-testing")
        # inherited values must not undo the freeze
        monkeypatch.setenv("OPENCODE_CONFIG_DIR", "/inherited")
        monkeypatch.setenv("OPENCODE_DISABLE_AUTOUPDATE", "0")
        monkeypatch.setenv("PAIR_NOTIFY", "1")
        monkeypatch.setenv("OPENCODE_FLAGS", "todo")
        bundle = tmp_path / "acp" / "2.4.3"

        env = build_session_env(self._frozen_settings(tmp_path, bundle))

        assert env["OPENCODE_DISABLE_AUTOUPDATE"] == "1"
        assert env["OPENCODE_CONFIG_DIR"] == str(bundle / "config")
        assert env["OPENCODE_FLAGS"] == "codemode_agents"
        assert env["PAIR_NOTIFY"] == "0"
        assert env["Z_AI_API_KEY"] == "fake-zai-key-for-testing"
        assert env["ALIBABA_TOKEN_PLAN_API_KEY"] == "fake-alibaba-key-for-testing"
        assert env["PATH"] == os.environ["PATH"]
        assert "AN_UNRELATED_PERSONAL_TOKEN" not in env
        assert "OS_WEBHOOK_SECRET" not in env
        # nothing outside the two allowlists plus the four overrides
        allowed = (
            set(SESSION_SYSTEM_VARS)
            | set(SESSION_CREDENTIAL_VARS)
            | {
                "OPENCODE_DISABLE_AUTOUPDATE",
                "OPENCODE_CONFIG_DIR",
                "OPENCODE_FLAGS",
                "PAIR_NOTIFY",
            }
        )
        assert set(env) <= allowed
        # a credential the service was not given is simply absent
        assert "CLINE_API_KEY" in SESSION_CREDENTIAL_VARS
        monkeypatch.delenv("CLINE_API_KEY", raising=False)
        env = build_session_env(self._frozen_settings(tmp_path, bundle))
        assert "CLINE_API_KEY" not in env


class TestFrozenClient:
    """``ACP_FROZEN_CLIENT_DIR``: the bundle's binary is the one dispatched —
    hash-checked against the committed pin before anything is spawned."""

    @staticmethod
    def _bundle(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> tuple[Path, Path]:
        bundle = tmp_path / "acp" / "2.4.3"
        (bundle / "bin").mkdir(parents=True)
        binary = bundle / "bin" / "opencode"
        binary.write_bytes(b"fake-frozen-opencode")
        (bundle / "config").mkdir()
        (bundle / "config" / "opencode.json").write_text("{}")
        pin = tmp_path / "pin.json"
        pin.write_text(
            json.dumps(
                {
                    "opencode_version": "2.4.3",
                    "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
                }
            )
        )
        monkeypatch.setattr(acp_host_module, "_FROZEN_CLIENT_PIN", pin)
        return bundle, binary

    @staticmethod
    def _settings(tmp_path: Path, bundle: Path) -> Settings:
        return make_settings(
            tmp_path, acp_opencode_bin="", acp_frozen_client_dir=str(bundle)
        )

    def test_frozen_binary_is_resolved_without_consulting_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bundle, binary = self._bundle(tmp_path, monkeypatch)
        monkeypatch.setattr(
            acp_host_module.shutil, "which", lambda name: "/usr/bin/must-not-win"
        )
        assert resolve_opencode_bin(self._settings(tmp_path, bundle)) == str(binary)

    def test_replaced_binary_refuses_to_dispatch(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bundle, binary = self._bundle(tmp_path, monkeypatch)
        binary.write_bytes(b"silently-replaced-by-an-update")
        with pytest.raises(AcpHostError, match="does not match the pin"):
            resolve_opencode_bin(self._settings(tmp_path, bundle))

    def test_unreadable_pin_refuses_to_dispatch(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bundle, _ = self._bundle(tmp_path, monkeypatch)
        monkeypatch.setattr(
            acp_host_module, "_FROZEN_CLIENT_PIN", tmp_path / "no-pin-here.json"
        )
        with pytest.raises(AcpHostError, match="frozen client pin unreadable"):
            resolve_opencode_bin(self._settings(tmp_path, bundle))

    @pytest.mark.parametrize("damage", ["missing", "a directory named bin/opencode"])
    def test_unreadable_binary_refuses_to_dispatch_as_a_host_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: str
    ) -> None:
        # The boot check only tests existence; what cannot be hashed must
        # still fail as AcpHostError carrying the remedy, never as a raw
        # OSError out of run() (review of PR #67).
        bundle, binary = self._bundle(tmp_path, monkeypatch)
        binary.unlink()
        if damage.startswith("a directory"):
            binary.mkdir()
        with pytest.raises(AcpHostError, match="unreadable.*re-run scripts/freeze-acp-client"):
            resolve_opencode_bin(self._settings(tmp_path, bundle))

    def test_missing_binary_fails_the_run_with_a_host_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bundle, binary = self._bundle(tmp_path, monkeypatch)
        binary.unlink()
        conn, proc, calls = FakeConn(), FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)

        with pytest.raises(AcpHostError, match="unreadable"):
            asyncio.run(AcpHost(self._settings(tmp_path, bundle), EventStore()).run(make_info()))

        assert calls == []

    def test_mismatch_is_caught_before_anything_is_spawned(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bundle, binary = self._bundle(tmp_path, monkeypatch)
        binary.write_bytes(b"silently-replaced-by-an-update")
        conn, proc, calls = FakeConn(), FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)

        with pytest.raises(AcpHostError, match="does not match the pin"):
            asyncio.run(AcpHost(self._settings(tmp_path, bundle), EventStore()).run(make_info()))

        assert calls == []

    def test_session_runs_the_frozen_binary_with_the_frozen_environment(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bundle, binary = self._bundle(tmp_path, monkeypatch)
        monkeypatch.setenv("AN_UNRELATED_PERSONAL_TOKEN", "must-not-leak")
        conn, proc, calls = FakeConn(), FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)

        asyncio.run(AcpHost(self._settings(tmp_path, bundle), EventStore()).run(make_info()))

        (_, command, _, _, env) = calls[0]
        assert command == str(binary)
        assert env["OPENCODE_DISABLE_AUTOUPDATE"] == "1"
        assert env["OPENCODE_CONFIG_DIR"] == str(bundle / "config")
        assert env["OPENCODE_FLAGS"] == "codemode_agents"
        assert "AN_UNRELATED_PERSONAL_TOKEN" not in env


class TestModelAttribution:
    """docs/plans/model-attribution-in-run-trace.md — the served model is
    OBSERVED from the session's own ACP configOptions, once at session start,
    and labelled ``observed``. The divergence test is the acceptance criterion:
    a session forced onto a model that differs from every configured pin must
    record the override, not the pin (a config-copier fails it)."""

    def test_extracts_provider_and_model_from_model_option(self) -> None:
        opts = [SimpleNamespace(category="model", current_value="prov/model-x")]
        assert model_from_config_options(opts) == ("prov", "model-x")

    def test_ignores_non_model_options(self) -> None:
        opts = [
            SimpleNamespace(category="mode", current_value="build"),
            SimpleNamespace(category="thought_level", current_value="default"),
            SimpleNamespace(category="model", current_value="prov/model-x"),
        ]
        assert model_from_config_options(opts) == ("prov", "model-x")

    def test_absent_or_malformed_model_is_none(self) -> None:
        assert model_from_config_options(None) is None
        assert model_from_config_options([]) is None
        assert model_from_config_options("not-a-list") is None
        # No model-category option.
        assert model_from_config_options(
            [SimpleNamespace(category="mode", current_value="build")]
        ) is None
        # A model option whose value is not provider/model.
        for bad in ("bare-model", "", "/model", "prov/", None, 42):
            assert model_from_config_options(
                [SimpleNamespace(category="model", current_value=bad)]
            ) is None

    def test_observed_model_emits_one_event_and_writes_manifest(
        self, tmp_path, monkeypatch
    ) -> None:
        cfg = make_settings(tmp_path)
        conn = FakeConn(model="alibaba-token-plan/qwen4-max")
        proc, calls = FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)
        store = EventStore()
        info = make_info()

        asyncio.run(AcpHost(cfg, store).run(info))

        models = events_of_type(store, "agent_model")
        assert len(models) == 1
        assert models[0]["data"] == {
            "run_id": info.id,
            "model_provider": "alibaba-token-plan",
            "model_id": "qwen4-max",
            "model_source": "observed",
        }
        # One event at session start: immediately after agent_session_started.
        kinds = [e["type"] for e in store.recent()]
        assert kinds.index("agent_model") == kinds.index("agent_session_started") + 1

        manifest = json.loads(
            (tmp_path / "trace" / info.id / "manifest.json").read_text()
        )
        assert manifest["model_provider"] == "alibaba-token-plan"
        assert manifest["model_id"] == "qwen4-max"
        assert manifest["model_source"] == "observed"

    def test_divergence_session_override_beats_config_pin(
        self, tmp_path, monkeypatch
    ) -> None:
        # THE acceptance criterion. The workspace's opencode.json pins qwen4-max
        # (a configured pin); the session reports qwen3.8-flash — a session-level
        # override that differs from every pin. The recorded value must follow
        # the OVERRIDE. A config-copier reads opencode.json and records qwen4-max,
        # failing this test; an observer records the session's qwen3.8-flash.
        pin = "alibaba-token-plan/qwen4-max"
        override = "alibaba-token-plan/qwen3.8-flash"
        cfg = make_settings(tmp_path)
        info = make_info()
        workspace = Path(cfg.acp_workspace_root) / info.id
        workspace.mkdir(parents=True)
        (workspace / "opencode.json").write_text(json.dumps({"model": pin}))

        conn = FakeConn(model=override)
        proc, calls = FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)
        store = EventStore()

        asyncio.run(AcpHost(cfg, store).run(info))

        manifest = json.loads(
            (tmp_path / "trace" / info.id / "manifest.json").read_text()
        )
        assert manifest["model_id"] == "qwen3.8-flash"
        assert manifest["model_provider"] == "alibaba-token-plan"
        assert manifest["model_source"] == "observed"
        assert manifest["model_id"] != "qwen4-max"  # not the config pin
        assert events_of_type(store, "agent_model")[0]["data"]["model_id"] == "qwen3.8-flash"
        # The config pin is untouched on disk — the override was session-level.
        assert json.loads((workspace / "opencode.json").read_text())["model"] == pin

    def test_no_model_option_records_nothing(
        self, tmp_path, monkeypatch
    ) -> None:
        # Graceful absence: a session exposing no model option records no model
        # event and no manifest model fields — never a guess.
        cfg = make_settings(tmp_path)
        conn, proc, calls = FakeConn(), FakeProc(), []  # model=None
        install_spawn(monkeypatch, conn, proc, calls)
        store = EventStore()
        info = make_info()

        asyncio.run(AcpHost(cfg, store).run(info))

        assert events_of_type(store, "agent_model") == []
        manifest = json.loads(
            (tmp_path / "trace" / info.id / "manifest.json").read_text()
        )
        assert "model_id" not in manifest
        assert "model_provider" not in manifest
        assert "model_source" not in manifest

    def test_manifest_write_failure_never_fails_the_dispatch(
        self, tmp_path, monkeypatch
    ) -> None:
        # Best-effort: a trace write failure while recording the model is logged
        # and swallowed — the run still succeeds and the model event still fires.
        def boom(self, **fields):
            raise OSError("disk full")

        monkeypatch.setattr("webhook_receiver.trace_log.RunTrace.update", boom)
        cfg = make_settings(tmp_path)
        conn = FakeConn(model="prov/model-x")
        proc, calls = FakeProc(), []
        install_spawn(monkeypatch, conn, proc, calls)
        store = EventStore()

        result = asyncio.run(AcpHost(cfg, store).run(make_info()))

        assert result.stop_reason == "end_turn"
        assert events_of_type(store, "agent_model")[0]["data"]["model_id"] == "model-x"
