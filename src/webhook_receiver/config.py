from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

# GitHub webhook payloads are capped at 25 MB.
_DEFAULT_MAX_BODY_BYTES = 25 * 1024 * 1024

# Host-side autonomy (plan §5 Decision 3): unclassified permission requests
# default to one of these actions. "reject" is the headless-safe default —
# escalate-to-human is not available, so opencode's workspace `permission`
# config (acp_denied_tools) is the pre-prompt belt-and-braces layer.
_ACP_DEFAULT_PERMISSIONS = ("reject", "allow_once")

# Frozen-client session environment (``ACP_FROZEN_CLIENT_DIR``, owner
# direction 2026-12-07): a dispatched session gets exactly these variables
# instead of the service's whole inherited environment — 128 variables on the
# first host to run frozen mode, dozens of them the operator's personal API
# tokens that have nothing to do with dispatch. SYSTEM keeps tools working
# (PATH, ssh-agent and signing sockets, locale, proxies). CREDENTIAL is the
# receiver's credential env file (~/.config/webhook-receiver/env): GitHub,
# plus the ``{env:…}`` names the clone-stamped ``opencode.json`` references
# and the provider keys it may select. A name the service was not given is
# simply absent.
SESSION_SYSTEM_VARS: tuple[str, ...] = (
    "PATH",
    "HOME",
    "SHELL",
    "USER",
    "LOGNAME",
    "LANG",
    "LANGUAGE",
    "LC_ALL",
    "LC_CTYPE",
    "TZ",
    "TERM",
    "TMPDIR",
    "TEMP",
    "TMP",
    "XDG_RUNTIME_DIR",
    "XDG_CONFIG_HOME",
    "XDG_CONFIG_DIRS",
    "XDG_DATA_HOME",
    "XDG_DATA_DIRS",
    "XDG_CACHE_HOME",
    "XDG_STATE_HOME",
    "DBUS_SESSION_BUS_ADDRESS",
    "SSH_AUTH_SOCK",
    "SSH_AGENT_PID",
    "SSH_ASKPASS",
    "SSH_ASKPASS_REQUIRE",
    "GPG_AGENT_INFO",
    "GNUPGHOME",
    "GPG_TTY",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "no_proxy",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "NODE_EXTRA_CA_CERTS",
)
SESSION_CREDENTIAL_VARS: tuple[str, ...] = (
    "GITHUB_TOKEN",
    "Z_AI_API_KEY",
    "EXA_API_KEY",
    "NVIDIA_NIM_API_KEY",
    "NVIDIA_NIM_BASE_URL",
    "QWENCLOUD_TOKEN_PLAN_API_KEY",
    "ALIBABA_TOKEN_PLAN_API_KEY",
    "CLINE_API_KEY",
    "ANTHROPIC_API_KEY",
)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_list(name: str) -> tuple[str, ...]:
    raw = os.environ.get(name, "")
    return tuple(item.strip() for item in raw.split(",") if item.strip())


# ``opencode --log-level`` choices (opencode >= 2.0, lowercase only — an
# uppercase value is rejected by the CLI) — the harness trace tap
# (docs/plans/harness-trace-parity.md D1).
_HARNESS_LOG_LEVELS = (
    "all",
    "trace",
    "debug",
    "info",
    "warn",
    "warning",
    "error",
    "fatal",
    "none",
)


@dataclass(frozen=True)
class Settings:
    """Listener settings (trimmed port of the old orchestrator-service config).

    The webhook-listener surface (Phase 0.0) plus the ACP-host knobs
    (Phase 2). No model/agent settings exist here on purpose (plan §5
    Decision 10): model routing comes entirely from the driven client's own
    config (e.g. ``opencode.json``), never from the host.
    """

    host: str
    port: int
    github_webhook_secret: str
    max_body_bytes: int
    log_level: str
    # --- Dashboard SSE (Phase 5) ---
    # Idle seconds before GET /events emits a keepalive comment; must also
    # stay below any proxy read timeout in front of the listener.
    events_keepalive: float = 15.0
    # Ring-buffer capacity of the event store. Every session/update kind is
    # an event now (webui plan W0), so a busy run churns the ring with
    # chunk/plan events; raise this if replay windows feel short. The W1
    # per-run JSONL log is the durable record beyond the ring.
    events_maxlen: int = 1000
    # Durable event tail (webui plan W1): append every event as JSONL under
    # the trace root (<ACP_TRACE_ROOT>/<run_id>/events.jsonl plus a rotated
    # root-level tail for pre-envelope webhook events). Own flag on purpose
    # — independent of ACP_TRACE_ENABLED; retention rides ACP_TRACE_KEEP_RUNS.
    events_log_enabled: bool = True
    # --- Public route probe ---
    # Public origin in front of this listener (tailscale funnel -> host :80
    # -> listener). Empty = no probe. When set, GET <origin>/health is fetched
    # every route_probe_interval seconds through that whole route: the
    # listener cannot otherwise see that the route in front of it died (a
    # lost funnel config and a stopped proxy container each went unnoticed).
    route_probe_url: str = ""
    route_probe_interval: float = 300.0
    # --- ACP host (Phase 2) ---
    acp_enabled: bool = True
    # Empty → resolve via PATH, then ~/.opencode/bin/opencode.
    acp_opencode_bin: str = ""
    # Frozen (dispatch-owned) ACP client: the bundle built by
    # scripts/freeze-acp-client.ps1 — ``<dir>/bin/opencode`` (a byte copy of
    # the pinned binary, checked against acp-client/pin.json before every
    # dispatch) and ``<dir>/config`` (the only GLOBAL opencode config
    # directory the session reads — a clone's own project config still
    # applies). When set, the session environment is the explicit
    # allowlist above instead of the inherited one, the binary's own update
    # check is disabled, and ACP_OPENCODE_BIN must be empty. Empty → the
    # shared interactive installation (PATH, then ~/.opencode/bin/opencode).
    acp_frozen_client_dir: str = ""
    # Empty → <system tmpdir>/swarm-acp-workspaces/<envelope id>. The repo
    # itself is never used as the agent cwd (spike convention).
    acp_workspace_root: str = ""
    # When set, the session cwd becomes <root>/<repo name> — an existing
    # checkout of the envelope's repo (the launcher-minted clone), instead of
    # a scratch dir. Missing checkout fails the envelope (no fallback); a
    # checkout — seeded config or not — never gets a deny file.
    acp_clone_root: str = ""
    acp_step_timeout: float = 30.0  # per protocol step (initialize, new_session)
    # Optional hard ceiling on the whole prompt; 0 = disabled (owner
    # decision 2026-10-17: a live session is never killed on elapsed time).
    acp_prompt_timeout: float = 0.0
    # Idle watchdog: kill a run after this long with NO session updates —
    # any update resets the clock (protocol events are the heartbeat).
    acp_idle_timeout: float = 300.0
    # Unclassified permission requests: "reject" (default, headless-safe) or
    # "allow_once". Read-only tool kinds are always allowed; the deny patterns
    # below always reject.
    acp_default_permission: str = "reject"
    # Regex patterns (case-insensitive) matched against the requested tool's
    # title + raw input; a match rejects the request regardless of tool kind.
    # Invalid patterns are rejected at boot (from_env).
    acp_deny_patterns: tuple[str, ...] = ()
    # Tool names hard-denied pre-prompt via the workspace ``opencode.json``
    # ``permission`` config (belt-and-braces; opencode removes the tool
    # entirely — spikes/acp/README.md deny-config finding).
    acp_denied_tools: tuple[str, ...] = ()
    # --- Harness trace (docs/plans/harness-trace-parity.md D1/D7) ---
    # Spawn the agent with ``--print-logs --log-level <acp_harness_log_level>``
    # so its own log stream (model calls, loop steps, context/skill loading)
    # reaches the host on stderr — stdout stays the JSON-RPC channel — and
    # surface it at INFO with a ``[harness]`` label. False drains stderr
    # silently at DEBUG; no other behaviour changes.
    acp_trace_enabled: bool = True
    # One of ``opencode --log-level``'s choices; validated at boot.
    acp_harness_log_level: str = "info"
    # Per-run artifact root: ``<root>/<run_id>/{harness.log,manifest.json}``.
    # Empty → ``logs/runs`` relative to the service's working directory
    # (gitignored). A relative path stays relative — the unit pins
    # WorkingDirectory to the repo root.
    acp_trace_root: str = ""
    # Retention: newest N run directories kept, pruned when a run opens.
    acp_trace_keep_runs: int = 50
    # --- SwarmSandbox bridge (Phase 4, plan §5 Decision 5) ---
    # Off by default: the Phase 2 plain scratch-dir workspace is kept, so CI
    # and dockerless local dev are unaffected. When enabled, the session cwd
    # is a sandbox-materialized harness clone; an unreachable API or a
    # workspace that never materializes fails the envelope (no fallback).
    sandbox_enabled: bool = False
    # Required when sandbox_enabled (validated at boot, like deny patterns).
    sandbox_api_url: str = ""
    # Branch the sandbox clones into the workspace (the API's per-request knob).
    sandbox_branch: str = "development"
    # Seconds to wait for the in-container clone to materialize host-side.
    sandbox_ready_timeout: float = 300.0
    # docker CLI used for the workspace extraction (docker cp).
    sandbox_docker_bin: str = "docker"

    @classmethod
    def from_env(cls) -> Settings:
        secret = os.environ.get("OS_WEBHOOK_SECRET", "").strip()
        if not secret:
            raise ValueError(
                "OS_WEBHOOK_SECRET is required (GitHub App webhook secret)."
            )

        default_permission = os.environ.get("ACP_DEFAULT_PERMISSION", "reject")
        default_permission = default_permission.strip().lower()
        if default_permission not in _ACP_DEFAULT_PERMISSIONS:
            raise ValueError(
                "ACP_DEFAULT_PERMISSION must be one of: "
                + ", ".join(_ACP_DEFAULT_PERMISSIONS)
            )
        deny_patterns = _env_list("ACP_DENY_PATTERNS")
        for pattern in deny_patterns:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(
                    f"ACP_DENY_PATTERNS entry {pattern!r} is not a valid regex: {exc}"
                ) from exc

        sandbox_enabled = _env_bool("SANDBOX_ENABLED", False)
        sandbox_api_url = os.environ.get("SANDBOX_API_URL", "").strip()
        if sandbox_enabled and not sandbox_api_url:
            raise ValueError(
                "SANDBOX_API_URL is required when SANDBOX_ENABLED is true."
            )
        acp_opencode_bin = os.environ.get("ACP_OPENCODE_BIN", "").strip()
        frozen_client_dir = os.environ.get("ACP_FROZEN_CLIENT_DIR", "").strip()
        # Absolute from here on: a systemd EnvironmentFile does not expand
        # ``~``, and a relative value would otherwise be re-resolved against
        # the session workspace at spawn (the process cwd), not the service's.
        if frozen_client_dir:
            frozen_client_dir = os.path.abspath(Path(frozen_client_dir).expanduser())
        # The bundle supplies the binary: two answers to "which opencode"
        # would make the per-dispatch hash check meaningless. Structure is
        # checked at boot so a wrong path fails the restart, not the first
        # webhook; the hash is checked by the host before every dispatch.
        if frozen_client_dir:
            if acp_opencode_bin:
                raise ValueError(
                    "ACP_FROZEN_CLIENT_DIR and ACP_OPENCODE_BIN are mutually "
                    "exclusive (the frozen bundle supplies the binary)."
                )
            for relative in ("bin/opencode", "config"):
                if not os.path.exists(os.path.join(frozen_client_dir, *relative.split("/"))):
                    raise ValueError(
                        f"ACP_FROZEN_CLIENT_DIR must contain {relative!r} "
                        f"(run scripts/freeze-acp-client.ps1): {frozen_client_dir}"
                    )
        acp_clone_root = os.environ.get("ACP_CLONE_ROOT", "").strip()
        # Dual agent environments never mix — validated at boot so a
        # misconfiguration surfaces even with ACP_ENABLED=false (where the
        # host, and its construction-time check, is never built).
        if sandbox_enabled and acp_clone_root:
            raise ValueError(
                "SANDBOX_ENABLED and ACP_CLONE_ROOT are mutually exclusive "
                "(dual agent environments never mix)."
            )

        events_keepalive = float(os.environ.get("WEBHOOK_EVENTS_KEEPALIVE", "15"))
        if events_keepalive <= 0:
            raise ValueError("WEBHOOK_EVENTS_KEEPALIVE must be a positive number.")

        events_maxlen = int(os.environ.get("WEBHOOK_EVENTS_MAXLEN", "1000"))
        if events_maxlen < 1:
            raise ValueError("WEBHOOK_EVENTS_MAXLEN must be at least 1.")

        route_probe_url = os.environ.get("WEBHOOK_ROUTE_PROBE_URL", "").strip()
        route_probe_url = route_probe_url.rstrip("/")
        if route_probe_url:
            parts = urlsplit(route_probe_url)
            if (
                parts.scheme not in ("http", "https")
                or not parts.netloc
                or parts.path
                or parts.query
                or parts.fragment
            ):
                raise ValueError(
                    "WEBHOOK_ROUTE_PROBE_URL must be an http(s) origin without a "
                    "path, e.g. https://host.example."
                )
            try:
                # Reading .port validates it; a bad one must fail at boot, not on
                # every probe.
                _ = parts.port
            except ValueError as exc:
                raise ValueError(
                    f"WEBHOOK_ROUTE_PROBE_URL has an invalid port: {exc}"
                ) from exc

        route_probe_interval = float(
            os.environ.get("WEBHOOK_ROUTE_PROBE_INTERVAL", "300")
        )
        if not math.isfinite(route_probe_interval) or route_probe_interval <= 0:
            raise ValueError(
                "WEBHOOK_ROUTE_PROBE_INTERVAL must be a finite positive number."
            )

        harness_log_level = (
            os.environ.get("ACP_HARNESS_LOG_LEVEL", "info").strip().lower() or "info"
        )
        if harness_log_level not in _HARNESS_LOG_LEVELS:
            raise ValueError(
                "ACP_HARNESS_LOG_LEVEL must be one of: "
                + ", ".join(_HARNESS_LOG_LEVELS)
            )

        trace_keep_runs = int(os.environ.get("ACP_TRACE_KEEP_RUNS", "50"))
        if trace_keep_runs < 1:
            raise ValueError("ACP_TRACE_KEEP_RUNS must be at least 1.")

        idle_timeout = float(os.environ.get("ACP_IDLE_TIMEOUT", "300"))
        if idle_timeout <= 0:
            raise ValueError("ACP_IDLE_TIMEOUT must be a positive number.")

        return cls(
            host=os.environ.get("WEBHOOK_HOST", "0.0.0.0"),
            port=int(os.environ.get("WEBHOOK_PORT", "8080")),
            github_webhook_secret=secret,
            max_body_bytes=int(
                os.environ.get("WEBHOOK_MAX_BODY_BYTES", str(_DEFAULT_MAX_BODY_BYTES))
            ),
            log_level=os.environ.get("WEBHOOK_LOG_LEVEL", "info").lower(),
            events_keepalive=events_keepalive,
            events_maxlen=events_maxlen,
            events_log_enabled=_env_bool("WEBHOOK_EVENTS_LOG_ENABLED", True),
            route_probe_url=route_probe_url,
            route_probe_interval=route_probe_interval,
            acp_enabled=_env_bool("ACP_ENABLED", True),
            acp_opencode_bin=acp_opencode_bin,
            acp_frozen_client_dir=frozen_client_dir,
            acp_workspace_root=os.environ.get("ACP_WORKSPACE_ROOT", "").strip(),
            acp_clone_root=acp_clone_root,
            acp_step_timeout=float(os.environ.get("ACP_STEP_TIMEOUT", "30")),
            acp_prompt_timeout=float(os.environ.get("ACP_PROMPT_TIMEOUT", "0")),
            acp_idle_timeout=idle_timeout,
            acp_default_permission=default_permission,
            acp_deny_patterns=deny_patterns,
            acp_denied_tools=_env_list("ACP_DENIED_TOOLS"),
            acp_trace_enabled=_env_bool("ACP_TRACE_ENABLED", True),
            acp_harness_log_level=harness_log_level,
            acp_trace_root=os.environ.get("ACP_TRACE_ROOT", "").strip(),
            acp_trace_keep_runs=trace_keep_runs,
            sandbox_enabled=sandbox_enabled,
            sandbox_api_url=sandbox_api_url,
            sandbox_branch=os.environ.get("SANDBOX_BRANCH", "development").strip()
            or "development",
            sandbox_ready_timeout=float(
                os.environ.get("SANDBOX_READY_TIMEOUT", "300")
            ),
            sandbox_docker_bin=os.environ.get("SANDBOX_DOCKER_BIN", "docker").strip()
            or "docker",
        )
