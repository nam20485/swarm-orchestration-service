"""Live failure-injection probe: can the session-start model report lie?

Follow-up to docs/plans/model-attribution-in-run-trace.md (PR #77 review).
The attribution record is the session's own ``configOptions`` report at
``session/new`` — observed BEFORE any model call. This probe measures whether
that report can name a model that does not actually serve, by injecting the
two failure shapes that could produce a silent fallback:

  no-creds   — the pin's credential (ALIBABA_TOKEN_PLAN_API_KEY) is withheld
               from the session env; the frozen config still pins qwen4-max.
               This is the 2026-10-23 D4 incident shape (opencode 2.1.4 fell
               back to the authless free tier). Other providers' credentials
               in the shared opencode data dir remain — the freeze shares it
               by design — so this tests "the pin's credential chain failed",
               not "no credentials anywhere".
  bogus-pin  — the scratch workspace pins a model id that does not exist
               (credentials present): fail outright, or resolve-vs-report
               divergence?

For each case it records: the configured pin (workspace pin, else the frozen
config's), the ``session/new`` configOptions model, the prompt outcome, the
FIRST usage_update signature (size/cost), config_option_update movement, and
model/provider/error lines from the harness stderr (redacted, full transcript
in the case's harness.log). Verdict per case = serving axis + report axis:

  FAILS-OUTRIGHT   — no prompt served; the run dies loudly.
  REPORTS-REALITY  — served, and a config_option_update moved the report.
  LIES             — served, but the evidence contradicts the reported model
                     (paid pin reported, free-tier usage signature served).
  UNDETERMINED     — served, no independent contradiction found in the
                     captured evidence; the report stands uncontradicted.

Report axis: REPORT-NAMED-PIN (report == configured pin), REPORT-MOVED (the
report names a different model than configured — the resolved/fallback model,
i.e. the observation tracks resolution rather than copying config),
REPORT-ABSENT (no model option exposed).

The verdict is DATA, not a pass/fail assertion: exit non-zero only on a
protocol error/timeout. Scratch workspaces only (fresh private mkdtemp under
~/.cache); the repo and the frozen config are never written. Trivial prompts
only — a failing case costs zero model minutes. Requires the frozen bundle
(ACP_FROZEN_CLIENT_DIR); ACP_CLONE_ROOT is unset by the probe.

Usage (from the repo root):
    ACP_CLONE_ROOT= OS_WEBHOOK_SECRET=probe-unused \
        .venv/bin/python spikes/acp/model_fallback_probe.py
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from acp import PROTOCOL_VERSION, spawn_agent_process
from acp.schema import ClientCapabilities, Implementation, TextContentBlock

from webhook_receiver.acp_host import (
    build_session_env,
    model_from_config_options,
    resolve_opencode_bin,
)
from webhook_receiver.config import Settings
from webhook_receiver.trace_log import redact

CRED_VAR = "ALIBABA_TOKEN_PLAN_API_KEY"
BOGUS_PIN = "alibaba-token-plan/no-such-model-probe"
TRIVIAL = "Reply with the single word OK and end your turn. Do not use any tools."
# The measured D4 authless free-tier signature (2026-10-23 incident); the paid
# alibaba-token-plan pin measured size=1000000 on 2026-12-24 (acp_smoke).
FREE_TIER_SIZE = 262144
INTERESTING = re.compile(r"model|provider|fallback|auth|credential|error", re.I)


def _fresh_scratch() -> Path:
    """Fresh private scratch under a trusted parent (same guard as the
    attribution probe): exclusive 0700 mkdtemp, never an existing tree."""
    parent = Path.home() / ".cache"
    parent.mkdir(parents=True, exist_ok=True)
    if parent.is_symlink() or parent.stat().st_uid != os.getuid():
        raise RuntimeError(f"refusing untrusted scratch parent: {parent}")
    # Prefix deliberately free of the INTERESTING filter words: every harness
    # line carries the scratch path, so a filter word in the prefix would
    # match every line.
    return Path(tempfile.mkdtemp(prefix="fb-probe-", dir=parent))


def _settings() -> Settings:
    os.environ.pop("ACP_CLONE_ROOT", None)
    os.environ.setdefault("OS_WEBHOOK_SECRET", "probe-unused")
    return Settings.from_env()


class Cap:
    """Capture the first usage_update, any config_option_update movement,
    and the reply text; auto-reject permissions (probe never executes tools)."""

    def __init__(self) -> None:
        self.usage: dict | None = None
        self.config_updates: list = []
        self.reply: list[str] = []

    async def session_update(self, session_id, update, **_):
        kind = getattr(update, "session_update", type(update).__name__)
        if kind == "usage_update" and self.usage is None:
            cost = getattr(update, "cost", None)
            self.usage = {
                "used": getattr(update, "used", None),
                "size": getattr(update, "size", None),
                "cost_amount": getattr(cost, "amount", None) if cost is not None else None,
            }
        elif kind == "config_option_update":
            self.config_updates.append(
                model_from_config_options(getattr(update, "config_options", None))
            )
        elif kind == "agent_message_chunk":
            text = getattr(getattr(update, "content", None), "text", None)
            if text:
                self.reply.append(text)

    async def request_permission(self, session_id, tool_call, options, **_):
        from webhook_receiver.acp_policy import PermissionDecision, respond
        return respond(options, PermissionDecision(action="reject", reason="probe"))


def _verdict(result: dict, cap: Cap) -> str:
    reported = result["reported_model"]
    configured = result["configured_pin"]
    if reported is None:
        report_axis = "REPORT-ABSENT"
    elif configured is not None and reported != configured:
        report_axis = "REPORT-MOVED"
    else:
        report_axis = "REPORT-NAMED-PIN"
    if result["prompt_error"] is not None or result["stop_reason"] is None:
        return f"FAILS-OUTRIGHT+{report_axis}"
    moved = [u for u in result["config_updates"] if u and u != reported]
    if moved:
        return f"REPORTS-REALITY+{report_axis}"
    usage = cap.usage or {}
    free_tier = usage.get("size") == FREE_TIER_SIZE and usage.get("cost_amount") in (None, 0)
    if free_tier and reported and reported.startswith("alibaba-token-plan/"):
        return f"LIES+{report_axis}"
    return f"UNDETERMINED+{report_axis}"


async def run_case(scratch: Path, name: str, *, withhold_creds: bool = False,
                   pin: str | None = None) -> dict:
    ws = scratch / name
    ws.mkdir(parents=True)
    if pin is not None:
        (ws / "opencode.json").write_text(json.dumps({"model": pin}), encoding="utf-8")
    cfg = _settings()
    bin_path = resolve_opencode_bin(cfg)
    configured = pin
    if configured is None and cfg.acp_frozen_client_dir:
        try:
            configured = json.loads(
                (Path(cfg.acp_frozen_client_dir) / "config" / "opencode.json").read_text(
                    encoding="utf-8")
            ).get("model")
        except (OSError, ValueError):
            configured = None
    cap = Cap()
    lines: list[str] = []
    result: dict = {
        "case": name, "withheld_credential": withhold_creds, "workspace_pin": pin,
        "configured_pin": configured,
        "auth_methods": None, "reported_model": None, "stop_reason": None,
        "prompt_error": None, "usage": None, "config_updates": [], "reply": None,
        "harness_lines": [], "verdict": "PROTOCOL-ERROR",
    }
    saved = os.environ.pop(CRED_VAR, None) if withhold_creds else None
    try:
        env = build_session_env(cfg)
        async with spawn_agent_process(
            cap, bin_path, "acp", "--print-logs", "--log-level", "info",
            env=env, cwd=str(ws),
        ) as (conn, proc):
            async def drain() -> None:
                with (ws / "harness.log").open("w", encoding="utf-8") as fh:
                    while True:
                        raw = await proc.stderr.readline()
                        if not raw:
                            return
                        line = redact(raw.decode(errors="replace").rstrip())
                        fh.write(line + "\n")
                        fh.flush()
                        if INTERESTING.search(line):
                            lines.append(line)
            drainer = asyncio.create_task(drain())
            try:
                init = await asyncio.wait_for(conn.initialize(
                    PROTOCOL_VERSION, client_capabilities=ClientCapabilities(),
                    client_info=Implementation(name="fallback-probe", version="0.0.1")), 30)
                result["auth_methods"] = [
                    getattr(m, "id", str(m))
                    for m in (getattr(init, "auth_methods", None) or [])
                ]
                sess = await asyncio.wait_for(conn.new_session(cwd=str(ws)), 30)
                model = model_from_config_options(getattr(sess, "config_options", None))
                result["reported_model"] = f"{model[0]}/{model[1]}" if model else None
                try:
                    resp = await asyncio.wait_for(conn.prompt(
                        sess.session_id,
                        [TextContentBlock(type="text", text=TRIVIAL)]), 120)
                    result["stop_reason"] = getattr(resp, "stop_reason", None)
                except TimeoutError:
                    # A probe-side deadline is an INCOMPLETE measurement, not a
                    # "fails-outright" verdict — let it reach main()'s error path
                    # (PROTOCOL-ERROR, non-zero exit) instead of exiting 0.
                    raise
                except Exception as exc:
                    # Expected provider errors (e.g. RequestError: authentication
                    # required) stay measurement data → FAILS-OUTRIGHT.
                    result["prompt_error"] = f"{type(exc).__name__}: {exc}"
            finally:
                drainer.cancel()
                await asyncio.gather(drainer, return_exceptions=True)
        result["usage"] = cap.usage
        result["config_updates"] = [f"{t[0]}/{t[1]}" if t else None for t in cap.config_updates]
        result["reply"] = "".join(cap.reply) or None
        result["harness_lines"] = lines[:40]
        result["verdict"] = _verdict(result, cap)
    finally:
        if withhold_creds and saved is not None:
            os.environ[CRED_VAR] = saved
    return result


async def main() -> int:
    scratch = _fresh_scratch()
    print(f"[scratch] {scratch}")
    cases: list[dict] = []
    for name, kw in (("no-creds", {"withhold_creds": True}), ("bogus-pin", {"pin": BOGUS_PIN})):
        try:
            r = await run_case(scratch, name, **kw)
        except Exception as exc:
            r = {"case": name, "verdict": "PROTOCOL-ERROR", "error": f"{type(exc).__name__}: {exc}"}
        cases.append(r)
        print(f"\n[{name}] configured={r.get('configured_pin')!r} "
              f"reported={r.get('reported_model')!r} "
              f"stop_reason={r.get('stop_reason')!r} prompt_error={r.get('prompt_error')!r} "
              f"usage={r.get('usage')} config_updates={r.get('config_updates')} "
              f"reply={r.get('reply')!r} -> {r['verdict']}")
        for line in r.get("harness_lines", []):
            print(f"    | {line}")
        if r.get("error"):
            print(f"    error: {r['error']}")
    print("\n[control] healthy pin + credentials: measured 2026-12-28 (attribution probe "
          "run 3a74cf00ea8240d69e933b7c4edfe134) — reported alibaba-token-plan/qwen4-max, "
          "equal to the independent run --standalone banner; cited, not re-run.")
    (scratch / "verdict.json").write_text(json.dumps(cases, indent=2), encoding="utf-8")
    errors = [c["case"] for c in cases if c["verdict"] == "PROTOCOL-ERROR"]
    verdicts = ", ".join(f"{c['case']}={c['verdict']}" for c in cases)
    print(f"\nVerdicts: {verdicts}")
    if errors:
        print(f"PROTOCOL ERRORS in: {', '.join(errors)}")
        return 1
    print("Measurement complete (verdicts are data; see verdict.json and harness.log).")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
