"""ACP host (Phase 2): drives one cold ``opencode`` session per PromptInfo.

Plan §7 Phase 2 / §3.2: for each dequeued envelope the host spawns
``<opencode> acp`` over stdio JSON-RPC (Agent Client Protocol) with the
workspace as the process cwd (opencode >= 2.0 removed the ``--cwd`` flag;
the cwd is set on the process and again on ``session/new``), initializes,
opens a session, sends one prompt, streams the
``session/update`` notifications into the :class:`EventStore`, and collects
the stop reason. No ``opencode serve`` container exists anywhere; the
process is killed on every exit path (idle watchdog + optional hard
ceiling + context-manager kill, per ``spikes/acp/host_spike.py``). One
client only (opencode) — this
is deliberately not a plugin system (Simplicity First).

**Model/agent config is never pinned host-side** (plan §5 Decision 10):
model, tools, and MCP servers come from opencode's own config (global +
the workspace ``opencode.json`` written here for bare workspaces only —
never a lived-in checkout — carrying the fail-closed ``permission``
deny-list from ``Settings.acp_denied_tools``).

**EventStore contract (plan §5 Decision 7 — protocol events only; stable
names; every event carries ``run_id`` = the PromptInfo id). ALL-traces
(``docs/plans/webui-plan.md`` W0): every ``session/update`` kind maps to an
event and nothing is filtered server-side — the UI filters; unrecognized
kinds pass through as ``agent_update`` instead of being dropped:**

===========================  =====================================================
Event type                   Data
===========================  =====================================================
``user_message_chunk``       text (the dispatch prompt echo)
``agent_session_started``    session_id, protocol_version
``agent_model``              model_provider, model_id, model_source (the served
                             model observed once at session start; absent when
                             the session exposes no model option)
``agent_message_chunk``      text (agent reply deltas)
``agent_thought_chunk``      text (agent reasoning deltas)
``agent_tool_call``          tool_call_id, title, kind, status
``agent_plan``               entries (full plan snapshot)
``agent_plan_update``        plan (items/file/markdown delta, wire names)
``agent_plan_removed``       plan_id
``agent_commands_update``    commands (available-commands list)
``agent_mode_update``        mode_id
``agent_session_info``       title, updated_at
``agent_config_update``      options (config-option list, wire names)
``agent_update``             kind, payload (unrecognized kinds — never dropped;
                             host notices too, e.g. the D4 ``fallback_model_canary``)
``agent_usage``              used, size, cost
``agent_permission``         title, action, reason (policy decision)
``agent_finished``           session_id, stop_reason, ok, error (on failure)
===========================  =====================================================

Structured payloads (``entries``, ``plan``, ``commands``, ``options``) are
JSON-safe dumps with the protocol's wire aliases, so event data mirrors the
wire shapes one-to-one.

**Harness trace (``docs/plans/harness-trace-parity.md`` D1/D2/D3/D7):** the agent
is spawned with ``--print-logs --log-level <ACP_HARNESS_LOG_LEVEL>`` so its own
log stream — model calls, loop steps, context/skill loading — arrives on stderr
while stdout stays the JSON-RPC channel, and ``drain_stderr`` surfaces each line
at INFO with a ``[harness]`` label so journald is the single interleaved pane.
Every line is also appended, redacted but otherwise unfiltered, to
``<ACP_TRACE_ROOT>/<run_id>/harness.log`` with a ``manifest.json`` beside it
(``trace_log``): journald rotates in about a day here and the event ring is
volatile, so the run directory is the record. ``ACP_TRACE_ENABLED=false`` drops
the flags, the files and the INFO logging together; nothing else changes.

**Prompt seam (Phase 3):** the envelope's own ``prompt`` wins when present —
the listener fills it with the open-ended orchestration prompt at enqueue
time (``prompt_builder.build_orchestration_prompt``). The derived
pipeline-check instruction below remains only as the fallback for
envelopes built outside the listener (smoke overrides, direct host use).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from acp import PROTOCOL_VERSION, spawn_agent_process
from acp.schema import (
    ClientCapabilities,
    Implementation,
    TextContentBlock,
)

from webhook_receiver.acp_policy import PermissionDecision, decide, respond
from webhook_receiver.config import SESSION_CREDENTIAL_VARS, SESSION_SYSTEM_VARS
from webhook_receiver.prompt_queue import PromptInfo
from webhook_receiver.sandbox_bridge import SandboxBridge, SandboxWorkspace
from webhook_receiver.trace_log import RunTrace, open_run_trace, redact

if TYPE_CHECKING:
    from webhook_receiver.config import Settings
    from webhook_receiver.event_store import EventStore

logger = logging.getLogger(__name__)

# Grace window for killing the agent process during shutdown/cleanup.
_KILL_GRACE_SECONDS = 5.0

# D4 fallback-model canary (docs/plans/charlie68-incident-followups.md, owner
# decision (c) 2026-10-24): opencode v2.1.3's version-dependent default model
# fell back to the authless free-tier endpoint — three dispatched runs died on
# intermittent capacity errors (2026-10-23) — and its live usage signature was
# exactly this pair: a 262144-token window at cost 0.0 (the paid coding-plan
# pin reports a 1M window and nonzero cost). The first usage update carrying
# the signature warns loudly and surfaces as an ``agent_update`` event so the
# run detail shows it.
#
# INERT under the Qwen pins (owner decision D5, docs/plans/qwen-min-model-swap.md,
# 2026-12-24): this signature is specific to opencode's authless GLM free-tier
# fallback. A cold smoke on the alibaba-token-plan pin measured ``size=1000000``
# with ``cost=0.0``, so ``size == 262144`` matches nothing a Qwen session returns
# and the canary stays silent whether or not the pin resolved. Note cost 0.0 is
# NORMAL on this token plan, so a re-base must not use cost as the signal either.
# Retained unchanged pending a re-base on a measured Qwen fallback signature —
# do not read its silence as fallback coverage.
_FALLBACK_MODEL_SIZE = 262144


class AcpHostError(RuntimeError):
    """The ACP session failed to launch, timed out, or broke protocol."""


class SessionWatchdogTimeout(TimeoutError):
    """The idle watchdog (or the optional hard ceiling) ended the session.

    Owner decision 2026-10-17: a live session is never killed on elapsed
    time — only inactivity (no ``session/update`` for ``ACP_IDLE_TIMEOUT``)
    ends a run, unless an operator opts into a hard ceiling.
    """


@dataclass(frozen=True)
class AcpRunResult:
    """Outcome of one cold session, merged into ``prompt_consumed``."""

    session_id: str
    stop_reason: str
    workspace: str


def _resolve_prompt_race(
    prompt_task: asyncio.Task[Any], watchdog_task: asyncio.Task[None]
) -> Any:
    """Resolve the prompt/watchdog race into one honest outcome.

    ``asyncio.wait(..., FIRST_COMPLETED)`` can return with both tasks done
    in the same loop turn — correlated in practice: a hung agent's stream
    errors out right as the idle deadline expires — so both outcomes are
    read guarded before one is chosen:

    - a prompt that finished (result or exception) speaks for the run: its
      result is the run's result, its exception the run's failure — even
      against a same-turn ceiling verdict, a run that answered, succeeded;
    - otherwise a watchdog verdict wins over the prompt's follow-on error:
      the kill reason is the precise diagnosis, not the symptom of the
      channel the kill tore down;
    - a prompt that ended cancelled (e.g. the SDK cancelling the prompt
      coroutine on connection loss) while the watchdog is still pending
      fails honestly here instead of raising ``InvalidStateError`` off a
      pending task's not-yet-set exception.
    """
    prompt_exc = (
        prompt_task.exception()
        if prompt_task.done() and not prompt_task.cancelled()
        else None
    )
    watchdog_exc = (
        watchdog_task.exception()
        if watchdog_task.done() and not watchdog_task.cancelled()
        else None
    )
    if prompt_exc is None and prompt_task.done() and not prompt_task.cancelled():
        return prompt_task.result()
    if watchdog_exc is not None:
        raise watchdog_exc
    if prompt_exc is not None:
        raise prompt_exc
    # Reachable in practice only when the prompt ended cancelled with the
    # watchdog still pending — name that event, not the watchdog.
    raise AcpHostError(
        "prompt ended cancelled with no verdict (idle watchdog still pending)"
    )


# Committed pin of the frozen (dispatch-owned) ACP client — the single source
# of truth shared with scripts/freeze-acp-client.ps1, which refuses to freeze
# a binary whose SHA-256 differs.
_FROZEN_CLIENT_PIN = Path(__file__).resolve().parents[2] / "acp-client" / "pin.json"


def _frozen_client_bin(settings: Settings) -> str:
    """Path of the frozen bundle's binary, after checking it against the pin.

    A binary that does not match — replaced by hand or by an update — or
    that cannot be read (missing, a directory, unreadable) refuses the
    dispatch: nothing is spawned on an unverified harness.
    """
    try:
        pin = json.loads(_FROZEN_CLIENT_PIN.read_text(encoding="utf-8"))
        expected = str(pin["binary_sha256"]).lower()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise AcpHostError(
            f"frozen client pin unreadable at {_FROZEN_CLIENT_PIN}: {exc}"
        ) from exc
    binary = Path(settings.acp_frozen_client_dir) / "bin" / "opencode"
    digest = hashlib.sha256()
    try:
        with binary.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        # The boot check only tests existence: a directory named bin/opencode,
        # an unreadable file, or a bundle removed after boot lands here.
        raise AcpHostError(
            f"frozen opencode binary unreadable at {binary}: {exc} — "
            "refusing to dispatch; re-run scripts/freeze-acp-client.ps1"
        ) from exc
    actual = digest.hexdigest()
    if actual != expected:
        raise AcpHostError(
            "frozen opencode binary does not match the pin "
            f"(acp-client/pin.json: opencode {pin.get('opencode_version')}, "
            f"sha256 {expected[:12]}…; {binary}: sha256 {actual[:12]}…) — "
            "refusing to dispatch; re-run scripts/freeze-acp-client.ps1"
        )
    return str(binary)


def resolve_opencode_bin(settings: Settings) -> str:
    """Resolve the opencode binary: the frozen bundle, else the explicit
    setting, PATH, then default."""
    if settings.acp_frozen_client_dir:
        return _frozen_client_bin(settings)
    if settings.acp_opencode_bin:
        return settings.acp_opencode_bin
    found = shutil.which("opencode")
    if found:
        return found
    default = str(Path.home() / ".opencode" / "bin" / "opencode")
    if Path(default).is_file():
        return default
    raise AcpHostError(
        "opencode binary not found (set ACP_OPENCODE_BIN or install opencode)"
    )


def build_session_env(settings: Settings) -> dict[str, str]:
    """Environment handed to a dispatched opencode process.

    The SDK's spawner trims the environment to an MCP-safe subset (no
    GITHUB_TOKEN / provider keys) unless the env is passed explicitly —
    sessions would run credential-less — so it is always passed explicitly.

    Unfrozen (default): the service's whole environment, minus
    OS_WEBHOOK_SECRET (the agent has no use for the webhook signing secret).
    Frozen (``ACP_FROZEN_CLIENT_DIR``): only the two allowlists from
    ``config`` — the first host to run frozen mode inherited 128 variables,
    dozens of them the operator's personal API tokens — plus the freeze
    itself: the binary's own update check is disabled and the bundle's
    ``config`` directory is the only GLOBAL opencode config directory the
    session reads (project-level config — a clone's own ``opencode.json`` —
    still applies).

    PAIR_NOTIFY=0 is the PaiR kill switch (pair-integrations I1, 2026-10-27):
    a receiver run from a PaiR-managed terminal otherwise inherits
    PAIR_TERMINAL, and every dispatched session's opencode loads the
    globally-installed pair plugin and funnels its tool events into the dev's
    PaiR feed. It is applied last in both modes so an inherited value can
    never undo it.

    OPENCODE_FLAGS=codemode_agents turns on the ``agent()`` global of the
    ``execute`` tool (opencode 2.4.3), which the state map uses to start its
    reviewers and verifiers as child sessions it waits for (Decision 15). It
    exists only behind that flag, so the receiver sets it in both modes and
    an inherited value never removes it.
    """
    if settings.acp_frozen_client_dir:
        env = {
            name: os.environ[name]
            for name in (*SESSION_SYSTEM_VARS, *SESSION_CREDENTIAL_VARS)
            if name in os.environ
        }
        env["OPENCODE_DISABLE_AUTOUPDATE"] = "1"
        env["OPENCODE_CONFIG_DIR"] = os.path.join(
            settings.acp_frozen_client_dir, "config"
        )
    else:
        env = {k: v for k, v in os.environ.items() if k != "OS_WEBHOOK_SECRET"}
    env["OPENCODE_FLAGS"] = "codemode_agents"
    env["PAIR_NOTIFY"] = "0"
    return env


def build_prompt(info: PromptInfo) -> str:
    """Prompt for one envelope.

    Phase 3 seam: a filled ``info.prompt`` (orchestration prompt) wins;
    until then derive a minimal pipeline-check instruction from the
    envelope fields.
    """
    if info.prompt is not None:
        return info.prompt
    return (
        f"GitHub webhook received for repository '{info.repo}': "
        f"event={info.event}, action={info.action}, label='{info.label}', "
        f"delivery_id={info.delivery_id}. This is an automated pipeline "
        f"check: reply with one short sentence acknowledging the event, "
        f"then end your turn. Do not modify any files."
    )


def model_from_config_options(config_options: Any) -> tuple[str, str] | None:
    """The session's resolved ``(provider_id, model_id)``, observed from its own
    ACP ``configOptions`` — the ``model``-category select's ``currentValue``
    (wire shape ``provider/model``), as reported by ``session/new``.

    This is an OBSERVED value, not a config copy: the session reports the model
    it actually resolved (config chain, agent frontmatter pin, or a session-level
    override), so a session forced onto a model that differs from every configured
    pin reports that override here. ``None`` when the agent exposes no model
    option — graceful absence, never a guess
    (``docs/plans/model-attribution-in-run-trace.md`` Option 1).
    """
    if not isinstance(config_options, (list, tuple)):
        return None
    for option in config_options:
        if getattr(option, "category", None) != "model":
            continue
        value = getattr(option, "current_value", None)
        if isinstance(value, str):
            provider, sep, model_id = value.partition("/")
            if sep and provider and model_id:
                return provider, model_id
    return None


def _json_safe(obj: Any) -> Any:
    """Best-effort JSON-safe form of a schema object for event payloads.

    Pydantic models dump with their wire aliases (protocol-faithful shapes);
    plain containers recurse; anything else stringifies rather than raising —
    serializing a payload must never break the event stream.
    """
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    dump = getattr(obj, "model_dump", None)
    if callable(dump):
        try:
            return dump(mode="json", by_alias=True)
        except Exception:  # noqa: BLE001 - payload shape is never worth a crash
            pass
    if isinstance(obj, (list, tuple)):
        return [_json_safe(item) for item in obj]
    if isinstance(obj, dict):
        return {str(key): _json_safe(value) for key, value in obj.items()}
    return str(obj)


class HostClient:
    """ACP client callbacks: session_update mapping + permission policy.

    Duck-typed like the spike client: only ``session_update`` and
    ``request_permission`` are implemented; fs/terminal/elicitation
    capabilities are declared false, so a well-behaved agent never calls
    them.
    """

    def __init__(self, settings: Settings, store: EventStore, run_id: str) -> None:
        self._settings = settings
        self._store = store
        self._run_id = run_id
        # Idle-watchdog heartbeat (owner decision 2026-10-17): every
        # session_update resets it, as does each harness stderr line (a
        # silent-but-alive tool call keeps logging); only inactivity may
        # end a live run. run() re-arms it when the prompt starts so the
        # handshake never debits the idle budget.
        self.last_activity = time.monotonic()
        # D4 canary: warn on the fallback signature at most once per run —
        # the first usage update is decisive, later ones only repeat it.
        self._fallback_warned = False

    async def session_update(self, session_id: str, update: Any, **_: Any) -> None:
        """ALL-traces mapping (webui plan W0): every ``session/update`` kind
        becomes an event; nothing is filtered server-side (the UI filters).
        Unrecognized kinds pass through as ``agent_update`` so future protocol
        additions are visible instead of silently dropped.
        """
        self.last_activity = time.monotonic()
        kind = getattr(update, "session_update", type(update).__name__)
        emit = self._store.emit
        run_id = self._run_id
        if kind in ("user_message_chunk", "agent_message_chunk", "agent_thought_chunk"):
            text = getattr(getattr(update, "content", None), "text", None)
            if text:
                emit(kind, run_id=run_id, text=text)
            else:
                # No/empty/non-text content (e.g. an image block): the update
                # still happened, so it passes through rather than dropping.
                emit("agent_update", run_id=run_id, kind=kind, payload=_json_safe(update))
            return
        if kind in ("tool_call", "tool_call_update"):
            emit(
                "agent_tool_call",
                run_id=run_id,
                tool_call_id=getattr(update, "tool_call_id", None),
                title=getattr(update, "title", None),
                kind=getattr(update, "kind", None),
                status=getattr(update, "status", None),
            )
            return
        if kind == "usage_update":
            emit(
                "agent_usage",
                run_id=run_id,
                used=getattr(update, "used", None),
                size=getattr(update, "size", None),
                cost=getattr(update, "cost", None),
            )
            self._warn_on_fallback_signature(update)
            return
        if kind == "plan":
            emit(
                "agent_plan",
                run_id=run_id,
                entries=_json_safe(getattr(update, "entries", None)),
            )
            return
        if kind == "plan_update":
            emit(
                "agent_plan_update",
                run_id=run_id,
                plan=_json_safe(getattr(update, "plan", None)),
            )
            return
        if kind == "plan_removed":
            emit(
                "agent_plan_removed",
                run_id=run_id,
                plan_id=getattr(update, "plan_id", None),
            )
            return
        if kind == "available_commands_update":
            emit(
                "agent_commands_update",
                run_id=run_id,
                commands=_json_safe(getattr(update, "available_commands", None)),
            )
            return
        if kind == "current_mode_update":
            emit(
                "agent_mode_update",
                run_id=run_id,
                mode_id=getattr(update, "current_mode_id", None),
            )
            return
        if kind == "session_info_update":
            emit(
                "agent_session_info",
                run_id=run_id,
                title=getattr(update, "title", None),
                updated_at=getattr(update, "updated_at", None),
            )
            return
        if kind == "config_option_update":
            emit(
                "agent_config_update",
                run_id=run_id,
                options=_json_safe(getattr(update, "config_options", None)),
            )
            return
        emit("agent_update", run_id=run_id, kind=kind, payload=_json_safe(update))

    def _warn_on_fallback_signature(self, update: Any) -> None:
        """D4 canary: warn once when usage matches the free-tier fallback.

        The stamped root ``opencode.json`` model pin (docs/plans/qwen-min-model-swap.md
        D4, ``alibaba-token-plan/qwen4-max``) is the intended resolution; this
        signature means the session fell back to the authless default
        instead — loud now, not three dead runs later (2026-10-23). Warn-only
        by design: the free endpoint serves intermittently so the run may
        still finish, and kill decisions stay with the idle watchdog.
        """
        if self._fallback_warned:
            return
        size = getattr(update, "size", None)
        # cost is an Optional Cost model on the wire ({amount, currency});
        # the free-tier default reports amount 0.0 — or omits cost entirely.
        # The window size is the discriminator: the paid pin reports 1M.
        cost = getattr(update, "cost", None)
        amount = getattr(cost, "amount", None) if cost is not None else None
        if size == _FALLBACK_MODEL_SIZE and (amount is None or amount == 0):
            self._fallback_warned = True
            logger.warning(
                "fallback model canary run_id=%s: usage size=%s cost=%s "
                "matches the authless free-tier default (2026-10-23 "
                "incident, D4) — the stamped root opencode.json pin is not "
                "resolving; expect intermittent provider errors",
                self._run_id,
                size,
                amount,
            )
            self._store.emit(
                "agent_update",
                run_id=self._run_id,
                kind="fallback_model_canary",
                payload={"size": size, "cost": amount},
            )

    async def request_permission(
        self, session_id: str, tool_call: Any, options: list[Any], **_: Any
    ) -> Any:
        decision: PermissionDecision = decide(tool_call, self._settings)
        title = getattr(tool_call, "title", None)
        logger.info(
            "ACP permission run_id=%s title=%s action=%s (%s)",
            self._run_id,
            title,
            decision.action,
            decision.reason,
        )
        self._store.emit(
            "agent_permission",
            run_id=self._run_id,
            title=title,
            action=decision.action,
            reason=decision.reason,
        )
        return respond(options, decision)


class AcpHost:
    """Runs one cold ACP session per :class:`PromptInfo` envelope.

    Phase 4: when the settings enable it (``SANDBOX_ENABLED``), the session
    cwd is a SwarmSandbox-materialized workspace (bridge ``prepare`` /
    ``release`` around the session, Decision 5); ``ACP_CLONE_ROOT`` maps the
    envelope onto an existing checkout of its repo; the default is the
    Phase 2 plain scratch dir. The two environment knobs are mutually
    exclusive (dual agent environments,
    ``docs/plans/dispatch-in-live-checkout.md``) — setting both fails at
    construction instead of letting the bridge silently shadow the clone.
    A bridge may be injected (tests); injection counts as the sandbox
    environment too, so it fails with ``ACP_CLONE_ROOT`` just the same.
    Without injection one is built from settings when enabled.
    """

    def __init__(
        self,
        settings: Settings,
        store: EventStore,
        bridge: SandboxBridge | None = None,
    ) -> None:
        if settings.acp_clone_root and (settings.sandbox_enabled or bridge is not None):
            raise AcpHostError(
                "SANDBOX_ENABLED (or an injected sandbox bridge) and "
                "ACP_CLONE_ROOT are mutually exclusive "
                "(dual agent environments, docs/plans/dispatch-in-live-checkout.md): "
                "the sandbox bridge would silently shadow the clone checkout"
            )
        self._settings = settings
        self._store = store
        self._bridge = (
            bridge
            if bridge is not None
            else (SandboxBridge(settings, store) if settings.sandbox_enabled else None)
        )

    async def run(self, info: PromptInfo) -> AcpRunResult:
        """Drive one prompt end-to-end; raises :class:`AcpHostError` on failure."""
        # Off the event loop: hashing the ~275 MB bundle binary is fast warm
        # but still a blocking read, and run() executes on the uvicorn loop
        # (same reason as _checkout_is_repo).
        bin_path = await asyncio.to_thread(resolve_opencode_bin, self._settings)
        sandbox: SandboxWorkspace | None = None
        if self._bridge is not None:
            try:
                sandbox = await self._bridge.prepare(info)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                # Fail closed (no scratch-dir fallback): an enabled-but-broken
                # sandbox surfaces as a failed run (prompt_consumed {ok:false}).
                raise AcpHostError(
                    f"sandbox workspace failed for delivery {info.delivery_id}: {exc}"
                ) from exc
            workspace = sandbox.path
        else:
            workspace = await self._prepare_workspace(info)
        self._write_deny_config(workspace, delivery_id=info.delivery_id)
        client = HostClient(self._settings, self._store, run_id=info.id)
        step = self._settings.acp_step_timeout
        prompt_timeout = self._settings.acp_prompt_timeout
        idle_timeout = self._settings.acp_idle_timeout
        trace_enabled = self._settings.acp_trace_enabled
        trace: RunTrace | None = (
            open_run_trace(
                self._settings.acp_trace_root,
                self._settings.acp_trace_keep_runs,
                info,
                workspace,
            )
            if trace_enabled
            else None
        )
        response: Any = None
        session_id: str | None = None
        conn: Any = None
        proc: Any = None
        drainer: asyncio.Task[None] | None = None

        async def drain_stderr() -> None:
            stream = proc.stderr if proc is not None else None
            if stream is None:
                return
            # The harness's own log stream (opencode ``--print-logs`` writes to
            # stderr) is the detail the event contract does not carry, so it is
            # surfaced at INFO — journald is the single pane (D1/D2) — and every
            # line is also appended to the run's ``harness.log``, redacted but
            # otherwise unfiltered (D3: the file is the record, the pane is the
            # readable view). With trace capture off it stays a DEBUG drain:
            # read so the pipe never blocks, not published.
            log = logger.info if trace_enabled else logger.debug
            while True:
                line = await stream.readline()
                if not line:
                    return
                # Secondary liveness signal for the idle watchdog (the old
                # orchestrator-service watchdog watched server-log growth
                # alongside its mtime heartbeat): session/update fires at
                # tool lifecycle boundaries, so a long-running tool call is
                # silent on that channel while the harness keeps logging —
                # a harness still emitting lines is alive.
                client.last_activity = time.monotonic()
                text = redact(line.decode(errors="replace").rstrip())
                if trace is not None:
                    trace.write(text)
                log("[harness] run_id=%s: %s", info.id, text)

        try:
            # opencode >= 2.0 rejects `--cwd` outright — the workspace rides
            # the process cwd (and session/new below).
            agent_args = ["acp"]
            if trace_enabled:
                agent_args += [
                    "--print-logs",
                    "--log-level",
                    self._settings.acp_harness_log_level.lower(),
                ]
            # A live session is never killed on a stopwatch (owner decision
            # 2026-10-17): the prompt runs under an idle watchdog — killed
            # only after ACP_IDLE_TIMEOUT with no session updates, protocol
            # events as the heartbeat (the old orchestrator-service
            # watchdog's idle model, ported off the server-log mtime onto
            # Decision 7's event channel) — with ACP_PROMPT_TIMEOUT as an
            # optional hard ceiling, disabled by default. Handshake steps
            # keep their per-step limits below.
            async with spawn_agent_process(
                    client,
                    bin_path,
                    *agent_args,
                    # Always explicit — see build_session_env (the SDK's
                    # spawner would otherwise trim the credentials away).
                    env=build_session_env(self._settings),
                cwd=str(workspace),
            ) as (conn, proc):
                drainer = asyncio.create_task(drain_stderr())
                init = await asyncio.wait_for(
                    conn.initialize(
                        PROTOCOL_VERSION,
                        client_capabilities=ClientCapabilities(),
                        client_info=Implementation(
                            name="swarm-orchestration-host", version="0.2.0"
                        ),
                    ),
                    step,
                )
                session = await asyncio.wait_for(
                    conn.new_session(cwd=str(workspace)), step
                )
                session_id = session.session_id
                self._store.emit(
                    "agent_session_started",
                    run_id=info.id,
                    session_id=session_id,
                    protocol_version=init.protocol_version,
                )
                # Model attribution (docs/plans/model-attribution-in-run-trace.md):
                # observe the served model once, at session start, from the
                # session's own ACP config options — an observed value, not a
                # config copy. One trace event mirrors the predecessor's
                # ``Model: …`` banner line; per-call restatement stays out.
                # Best-effort: a session exposing no model option records
                # nothing (graceful absence, never a guess) and a trace write
                # failure never fails the dispatch.
                model = model_from_config_options(
                    getattr(session, "config_options", None)
                )
                if model is not None:
                    model_provider, model_id = model
                    self._store.emit(
                        "agent_model",
                        run_id=info.id,
                        model_provider=model_provider,
                        model_id=model_id,
                        model_source="observed",
                    )
                    if trace is not None:
                        try:
                            trace.update(
                                model_provider=model_provider,
                                model_id=model_id,
                                model_source="observed",
                            )
                        except OSError as exc:
                            logger.warning(
                                "model attribution not written to manifest "
                                "run_id=%s: %s",
                                info.id,
                                exc,
                            )
                # The idle budget starts when the prompt starts: spawn +
                # initialize + new_session must not debit it, or a slow
                # handshake with ACP_IDLE_TIMEOUT configured near it kills
                # a fresh, about-to-stream session on the first poll.
                client.last_activity = time.monotonic()
                prompt_task = asyncio.ensure_future(
                    conn.prompt(
                        session_id,
                        [TextContentBlock(type="text", text=build_prompt(info))],
                    )
                )
                watchdog_task = asyncio.ensure_future(
                    self._idle_watchdog(client, idle_timeout, prompt_timeout)
                )
                try:
                    await asyncio.wait(
                        {prompt_task, watchdog_task},
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    response = _resolve_prompt_race(prompt_task, watchdog_task)
                finally:
                    # Both-done race: whichever outcome was not raised must
                    # still be consumed — an exception left sitting on a done
                    # task logs "Task exception was never retrieved" at GC.
                    # Pending siblings are cancelled as before.
                    for task in (prompt_task, watchdog_task):
                        if not task.done():
                            task.cancel()
                        elif not task.cancelled():
                            task.exception()
        except asyncio.CancelledError:
            raise  # shutdown: cleanup below, no run-level event
        except Exception as exc:
            if isinstance(exc, TimeoutError):
                # Watchdog/ceiling timeouts carry their own precise message;
                # a bare TimeoutError is a handshake step hitting its limit.
                error = str(exc) or f"acp handshake step timed out (limit {step:.0f}s)"
            else:
                error = f"{type(exc).__name__}: {exc}"
            self._store.emit(
                "agent_finished",
                run_id=info.id,
                session_id=session_id,
                stop_reason=None,
                ok=False,
                error=error,
            )
            if trace is not None:
                trace.finish(ok=False, error=error, session_id=session_id)
            raise AcpHostError(f"acp session failed for delivery {info.delivery_id}: {error}") from exc
        finally:
            if drainer is not None and not drainer.done():
                drainer.cancel()
                await asyncio.gather(drainer, return_exceptions=True)
            if trace is not None:
                # Closed after the drainer so no line is written to a closed
                # handle. A shutdown cancel leaves the manifest without
                # ``ended_at`` — that absence is the record of an abandoned run.
                trace.close()
            if proc is not None and proc.returncode is None:
                # Kill-on-exit orphan hygiene (spike pattern). The kill is
                # the guarantee; reaping gets a short grace window and may
                # be abandoned by a racing shutdown cancel.
                proc.kill()
                try:
                    await asyncio.wait_for(proc.wait(), _KILL_GRACE_SECONDS)
                except Exception:
                    logger.warning(
                        "opencode process not reaped cleanly run_id=%s", info.id
                    )
            if sandbox is not None and self._bridge is not None:
                # Shielded so a shutdown cancel cannot strand the release
                # mid-await; the reaper TTL is the crash backstop regardless.
                try:
                    await asyncio.shield(self._bridge.release(sandbox))
                except Exception:
                    logger.warning(
                        "sandbox release failed run_id=%s sandbox_id=%s",
                        info.id,
                        sandbox.sandbox_id,
                    )

        stop_reason = getattr(response, "stop_reason", None)
        self._store.emit(
            "agent_finished",
            run_id=info.id,
            session_id=session_id,
            stop_reason=stop_reason,
            ok=True,
        )
        if trace is not None:
            trace.finish(
                ok=True, stop_reason=stop_reason or "", session_id=session_id
            )
        return AcpRunResult(
            session_id=session_id or "",
            stop_reason=stop_reason or "",
            workspace=str(workspace),
        )

    async def _idle_watchdog(
        self, client: HostClient, idle_timeout: float, ceiling: float
    ) -> None:
        """End the run only when it goes silent.

        Raises :class:`SessionWatchdogTimeout` after ``idle_timeout`` with no
        liveness signal — any ``session/update`` resets the clock, and so
        does each harness stderr line (a silent-but-alive tool call keeps
        logging; the old orchestrator-service watchdog's second signal,
        ported) — so a live session is never killed on total elapsed time —
        or at the optional ``ceiling`` (``ACP_PROMPT_TIMEOUT``; 0 =
        disabled). The old watchdog polled a server-log mtime; the
        heartbeat here is Decision 7's event channel plus the stderr tap.
        Residual accepted window: with ``ACP_TRACE_ENABLED=false`` the
        harness does not log, so a single tool call silent longer than
        ``idle_timeout`` is the kill — size ``ACP_IDLE_TIMEOUT`` above the
        longest expected silent tool call.
        """
        started = time.monotonic()
        # Poll finely enough that either limit fires on time: bounded by the
        # idle limit, the ceiling (when set), and 5s (the old watchdog's
        # WATCHDOG_POLL_SECS ceiling) — never coarser than the nearest kill.
        poll = min(idle_timeout, ceiling if ceiling > 0 else idle_timeout, 5.0)
        while True:
            await asyncio.sleep(poll)
            silent_for = time.monotonic() - client.last_activity
            if silent_for >= idle_timeout:
                raise SessionWatchdogTimeout(
                    f"idle watchdog killed the run after {silent_for:.0f}s with "
                    f"no session updates (limit {idle_timeout:.0f}s, "
                    "ACP_IDLE_TIMEOUT)"
                )
            if ceiling > 0 and time.monotonic() - started >= ceiling:
                raise SessionWatchdogTimeout(
                    f"acp run timed out after {ceiling:.0f}s "
                    "(hard ceiling, ACP_PROMPT_TIMEOUT)"
                )

    async def _prepare_workspace(self, info: PromptInfo) -> Path:
        """Session cwd for the agent; a scratch dir is never the service's
        own repo — ``ACP_CLONE_ROOT`` deliberately maps onto the launcher's
        real checkout of the envelope's repo instead.

        ``ACP_CLONE_ROOT`` maps the envelope's repo onto an existing
        checkout of it (the launcher-minted clone) — the old-topology
        behavior where the agent works in the real repo. The checkout is
        resolved by repo *name* under the root, then verified against the
        envelope: the name segment must be a plain path component (never
        ``.``/``..``), and the checkout's ``origin`` must point at the
        envelope's repo, so a same-named checkout of a different owner's
        repo never receives the session. Missing checkout or a mismatch
        fails the envelope (no scratch fallback: the direct-body prompt is
        meaningless outside the repo it targets). Unset → scratch dir.
        """
        if self._settings.acp_clone_root:
            name = info.repo.rsplit("/", 1)[-1]
            if name in (".", "..") or not re.fullmatch(r"[A-Za-z0-9._-]+", name):
                raise AcpHostError(
                    f"invalid repo name for clone-root resolution, delivery "
                    f"{info.delivery_id}: {info.repo!r}"
                )
            workspace = Path(self._settings.acp_clone_root).expanduser() / name
            # A worktree's .git is a file (gitdir: pointer), not a dir.
            if not (workspace / ".git").exists():
                raise AcpHostError(
                    f"clone checkout not found for delivery {info.delivery_id}: "
                    f"{workspace} (ACP_CLONE_ROOT set — create/clone the repo, "
                    "or unset the knob for scratch workspaces)"
                )
            if not await self._checkout_is_repo(workspace, info.repo):
                raise AcpHostError(
                    f"clone checkout identity mismatch for delivery "
                    f"{info.delivery_id}: {workspace} is not a checkout of "
                    f"{info.repo}"
                )
            return workspace
        root = (
            Path(self._settings.acp_workspace_root).expanduser()
            if self._settings.acp_workspace_root
            else Path("/tmp") / "swarm-acp-workspaces"
        )
        workspace = root / info.id
        workspace.mkdir(parents=True, exist_ok=True)
        return workspace

    @staticmethod
    async def _checkout_is_repo(workspace: Path, repo: str) -> bool:
        """True when the checkout's ``origin`` points at ``owner/repo``.

        Accepts the ssh (``git@host:owner/repo.git``) and https
        (``https://host/owner/repo.git[/]``) URL forms; anything unreadable
        or pointing elsewhere is a mismatch (fail closed).

        The probe runs in a worker thread: ``run()`` executes directly on
        the event loop, so a synchronous ``subprocess.run`` would stall
        webhook handling and queue draining for up to its timeout.
        """
        try:
            res = await asyncio.to_thread(
                subprocess.run,
                ["git", "-C", str(workspace), "remote", "get-url", "origin"],
                capture_output=True,
                text=True,
                timeout=10,
                check=True,
            )
        except Exception:
            return False
        match = re.search(r"[:/]([^/:]+/[^/]+?)(?:\.git)?/?$", res.stdout.strip())
        return bool(match) and match.group(1).lower() == repo.lower()

    def _write_deny_config(self, workspace: Path, delivery_id: str) -> None:
        """Belt-and-braces deny-list, applied to bare workspaces only.

        A lived-in checkout is never written into: ``ACP_CLONE_ROOT``
        workspaces are skipped outright (an untracked ``opencode.json``
        would dirty the checkout's git status; the guarantee there is the
        checkout's own permission posture — launcher-seeded config, else
        the runtime policy's ``ACP_DEFAULT_PERMISSION``). Any workspace
        already managing an opencode config (e.g. a sandbox workspace
        materialized from a repo that ships one) is skipped too, so the
        file never fights it. Both skips leave ``ACP_DENIED_TOOLS``
        unenforced at the config layer — say so, since the runtime policy
        never consults that knob.
        """
        if not self._settings.acp_denied_tools:
            return
        if self._settings.acp_clone_root:
            logger.warning(
                "ACP_DENIED_TOOLS not applied for delivery %s: clone-root "
                "checkout is never written into (runtime permission policy "
                "is the enforcement there)",
                delivery_id,
            )
            return  # lived-in checkout: the host never mutates it
        manages_own_config = any(
            (workspace / name).exists()
            for name in (".opencode", "opencode.json", "opencode.jsonc")
        )
        if manages_own_config:
            logger.warning(
                "ACP_DENIED_TOOLS not applied for delivery %s: workspace "
                "manages its own opencode config",
                delivery_id,
            )
            return
        config = {
            "$schema": "https://opencode.ai/config.json",
            "permission": {tool: "deny" for tool in self._settings.acp_denied_tools},
        }
        (workspace / "opencode.json").write_text(
            json.dumps(config, indent=2), encoding="utf-8"
        )
