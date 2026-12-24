"""Settings.from_env tests (webhook_receiver.config)."""

from __future__ import annotations

from pathlib import Path

import pytest

from webhook_receiver.config import Settings


class TestFromEnv:
    def test_missing_secret_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("OS_WEBHOOK_SECRET", raising=False)
        with pytest.raises(ValueError, match="OS_WEBHOOK_SECRET is required"):
            Settings.from_env()

    def test_blank_secret_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OS_WEBHOOK_SECRET", "   ")
        with pytest.raises(ValueError, match="OS_WEBHOOK_SECRET is required"):
            Settings.from_env()

    def test_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OS_WEBHOOK_SECRET", "FAKE-WEBHOOK-SECRET-FOR-TESTING")
        for name in (
            "WEBHOOK_HOST",
            "WEBHOOK_PORT",
            "WEBHOOK_MAX_BODY_BYTES",
            "WEBHOOK_LOG_LEVEL",
            "ACP_ENABLED",
            "ACP_OPENCODE_BIN",
            "ACP_FROZEN_CLIENT_DIR",
            "ACP_WORKSPACE_ROOT",
            "ACP_CLONE_ROOT",
            "ACP_STEP_TIMEOUT",
            "ACP_PROMPT_TIMEOUT",
            "ACP_IDLE_TIMEOUT",
            "ACP_DEFAULT_PERMISSION",
            "ACP_DENY_PATTERNS",
            "ACP_DENIED_TOOLS",
            "ACP_TRACE_ENABLED",
            "ACP_HARNESS_LOG_LEVEL",
            "ACP_TRACE_ROOT",
            "ACP_TRACE_KEEP_RUNS",
            "WEBHOOK_EVENTS_KEEPALIVE",
            "WEBHOOK_EVENTS_MAXLEN",
            "WEBHOOK_ROUTE_PROBE_URL",
            "WEBHOOK_ROUTE_PROBE_INTERVAL",
        ):
            monkeypatch.delenv(name, raising=False)
        cfg = Settings.from_env()
        assert cfg.host == "0.0.0.0"
        assert cfg.port == 8080
        assert cfg.github_webhook_secret == "FAKE-WEBHOOK-SECRET-FOR-TESTING"
        assert cfg.max_body_bytes == 25 * 1024 * 1024
        assert cfg.log_level == "info"
        # ACP host defaults (Phase 2): enabled, PATH-resolved opencode,
        # tmpdir workspaces, headless-safe permissions.
        assert cfg.acp_enabled is True
        assert cfg.acp_opencode_bin == ""
        assert cfg.acp_workspace_root == ""
        assert cfg.acp_clone_root == ""
        assert cfg.acp_step_timeout == 30.0
        # Session supervision (owner decision 2026-10-17): idle watchdog
        # governs; the hard ceiling is opt-in (0 = disabled).
        assert cfg.acp_idle_timeout == 300.0
        assert cfg.acp_prompt_timeout == 0.0
        assert cfg.acp_default_permission == "reject"
        assert cfg.acp_deny_patterns == ()
        assert cfg.acp_denied_tools == ()
        # Harness trace (docs/plans/harness-trace-parity.md D1): on, at info.
        assert cfg.acp_trace_enabled is True
        assert cfg.acp_harness_log_level == "info"
        # S2: artifacts land under logs/runs (relative to the service cwd,
        # gitignored) with a 50-run retention window.
        assert cfg.acp_trace_root == ""
        assert cfg.acp_trace_keep_runs == 50
        # Dashboard SSE (Phase 5).
        assert cfg.events_keepalive == 15.0
        assert cfg.events_maxlen == 1000
        # Public route probe: off until an origin is configured.
        assert cfg.route_probe_url == ""
        assert cfg.route_probe_interval == 300.0

    def test_env_overrides(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OS_WEBHOOK_SECRET", "FAKE-WEBHOOK-SECRET-FOR-TESTING")
        monkeypatch.setenv("WEBHOOK_HOST", "127.0.0.1")
        monkeypatch.setenv("WEBHOOK_PORT", "9000")
        monkeypatch.setenv("WEBHOOK_MAX_BODY_BYTES", "1024")
        monkeypatch.setenv("WEBHOOK_LOG_LEVEL", "DEBUG")
        cfg = Settings.from_env()
        assert cfg.host == "127.0.0.1"
        assert cfg.port == 9000
        assert cfg.max_body_bytes == 1024
        assert cfg.log_level == "debug"

    def test_events_keepalive_override_and_validation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("OS_WEBHOOK_SECRET", "FAKE-WEBHOOK-SECRET-FOR-TESTING")
        monkeypatch.setenv("WEBHOOK_EVENTS_KEEPALIVE", "2.5")
        assert Settings.from_env().events_keepalive == 2.5
        monkeypatch.setenv("WEBHOOK_EVENTS_KEEPALIVE", "0")
        with pytest.raises(ValueError, match="WEBHOOK_EVENTS_KEEPALIVE"):
            Settings.from_env()

    def test_events_maxlen_override_and_validation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("OS_WEBHOOK_SECRET", "FAKE-WEBHOOK-SECRET-FOR-TESTING")
        monkeypatch.setenv("WEBHOOK_EVENTS_MAXLEN", "5000")
        assert Settings.from_env().events_maxlen == 5000
        monkeypatch.setenv("WEBHOOK_EVENTS_MAXLEN", "0")
        with pytest.raises(ValueError, match="WEBHOOK_EVENTS_MAXLEN"):
            Settings.from_env()

    def test_route_probe_override_and_validation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("OS_WEBHOOK_SECRET", "FAKE-WEBHOOK-SECRET-FOR-TESTING")
        # The default-empty assertion below must not read an ambient probe URL
        # from a host that has the public route probe deployed.
        monkeypatch.delenv("WEBHOOK_ROUTE_PROBE_URL", raising=False)
        monkeypatch.setenv("WEBHOOK_ROUTE_PROBE_INTERVAL", "60")
        cfg = Settings.from_env()
        assert cfg.route_probe_url == ""
        assert cfg.route_probe_interval == 60.0
        monkeypatch.setenv("WEBHOOK_ROUTE_PROBE_URL", " https://funnel.example/ ")
        assert Settings.from_env().route_probe_url == "https://funnel.example"
        for bad in (
            "funnel.example",
            "ftp://funnel.example",
            "https://funnel.example/webhooks/github",
            "https://funnel.example?x=1",
            "https://funnel.example:abc",
        ):
            monkeypatch.setenv("WEBHOOK_ROUTE_PROBE_URL", bad)
            with pytest.raises(ValueError, match="WEBHOOK_ROUTE_PROBE_URL"):
                Settings.from_env()
        monkeypatch.setenv("WEBHOOK_ROUTE_PROBE_URL", "https://funnel.example")
        for bad_interval in ("0", "-1", "inf", "-inf", "nan"):
            monkeypatch.setenv("WEBHOOK_ROUTE_PROBE_INTERVAL", bad_interval)
            with pytest.raises(ValueError, match="WEBHOOK_ROUTE_PROBE_INTERVAL"):
                Settings.from_env()


class TestAcpFromEnv:
    """ACP-host settings surface (Phase 2)."""

    SECRET = "FAKE-WEBHOOK-SECRET-FOR-TESTING"

    def test_acp_enabled_env_overrides(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OS_WEBHOOK_SECRET", self.SECRET)
        for value, expected in (("false", False), ("0", False), ("yes", True)):
            monkeypatch.setenv("ACP_ENABLED", value)
            assert Settings.from_env().acp_enabled is expected

    def test_acp_env_overrides(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OS_WEBHOOK_SECRET", self.SECRET)
        # ACP_CLONE_ROOT is set below; clear the sandbox knobs so an ambient
        # SANDBOX_ENABLED=true can't trip the boot exclusivity check and fail
        # this test for reasons it doesn't assert.
        monkeypatch.delenv("SANDBOX_ENABLED", raising=False)
        monkeypatch.delenv("SANDBOX_API_URL", raising=False)
        # Same reason: an ambient ACP_FROZEN_CLIENT_DIR from a host running
        # frozen dispatch is mutually exclusive with the ACP_OPENCODE_BIN set
        # below and would fail the boot check this test does not assert.
        monkeypatch.delenv("ACP_FROZEN_CLIENT_DIR", raising=False)
        monkeypatch.setenv("ACP_OPENCODE_BIN", "/usr/local/bin/opencode")
        monkeypatch.setenv("ACP_WORKSPACE_ROOT", "/tmp/ws")
        monkeypatch.setenv("ACP_CLONE_ROOT", "~/src/github/nam20485/dynamic_workflows")
        monkeypatch.setenv("ACP_STEP_TIMEOUT", "5.5")
        monkeypatch.setenv("ACP_PROMPT_TIMEOUT", "120")
        monkeypatch.setenv("ACP_IDLE_TIMEOUT", "900")
        monkeypatch.setenv("ACP_DEFAULT_PERMISSION", "allow_once")
        monkeypatch.setenv("ACP_DENY_PATTERNS", "rm\\s+-rf, git\\s+push\\s+--force")
        monkeypatch.setenv("ACP_DENIED_TOOLS", "bash, write")
        monkeypatch.setenv("ACP_TRACE_ENABLED", "false")
        monkeypatch.setenv("ACP_HARNESS_LOG_LEVEL", "debug")
        monkeypatch.setenv("ACP_TRACE_ROOT", "~/var/swarm-traces")
        monkeypatch.setenv("ACP_TRACE_KEEP_RUNS", "7")
        cfg = Settings.from_env()
        assert cfg.acp_opencode_bin == "/usr/local/bin/opencode"
        assert cfg.acp_workspace_root == "/tmp/ws"
        assert cfg.acp_clone_root == "~/src/github/nam20485/dynamic_workflows"
        assert cfg.acp_step_timeout == 5.5
        assert cfg.acp_prompt_timeout == 120.0
        assert cfg.acp_idle_timeout == 900.0
        assert cfg.acp_default_permission == "allow_once"
        assert cfg.acp_deny_patterns == ("rm\\s+-rf", "git\\s+push\\s+--force")
        assert cfg.acp_denied_tools == ("bash", "write")
        assert cfg.acp_trace_enabled is False
        assert cfg.acp_harness_log_level == "debug"
        assert cfg.acp_trace_root == "~/var/swarm-traces"
        assert cfg.acp_trace_keep_runs == 7

    def test_invalid_trace_keep_runs_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("OS_WEBHOOK_SECRET", self.SECRET)
        monkeypatch.setenv("ACP_TRACE_KEEP_RUNS", "0")
        with pytest.raises(ValueError, match="ACP_TRACE_KEEP_RUNS must be at least 1"):
            Settings.from_env()

    def test_idle_timeout_override_and_validation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Mirrors the keepalive/maxlen pair: the override binds, and a
        # non-positive value refuses to boot (0 would mean the watchdog
        # kills every run on its first poll).
        monkeypatch.setenv("OS_WEBHOOK_SECRET", self.SECRET)
        monkeypatch.setenv("ACP_IDLE_TIMEOUT", "45.5")
        assert Settings.from_env().acp_idle_timeout == 45.5
        monkeypatch.setenv("ACP_IDLE_TIMEOUT", "0")
        with pytest.raises(
            ValueError, match="ACP_IDLE_TIMEOUT must be a positive number"
        ):
            Settings.from_env()
        monkeypatch.setenv("ACP_IDLE_TIMEOUT", "-1")
        with pytest.raises(ValueError, match="ACP_IDLE_TIMEOUT"):
            Settings.from_env()

    def test_invalid_harness_log_level_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("OS_WEBHOOK_SECRET", self.SECRET)
        monkeypatch.setenv("ACP_HARNESS_LOG_LEVEL", "verbose")
        with pytest.raises(ValueError, match="ACP_HARNESS_LOG_LEVEL must be one of"):
            Settings.from_env()

    def test_harness_log_level_normalizes_legacy_uppercase(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # opencode >= 2.0 rejects uppercase --log-level values; a legacy
        # uppercase setting keeps working by normalizing at boot.
        monkeypatch.setenv("OS_WEBHOOK_SECRET", self.SECRET)
        monkeypatch.setenv("ACP_HARNESS_LOG_LEVEL", "INFO")
        assert Settings.from_env().acp_harness_log_level == "info"

    def test_invalid_default_permission_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("OS_WEBHOOK_SECRET", self.SECRET)
        monkeypatch.setenv("ACP_DEFAULT_PERMISSION", "allow_always")
        with pytest.raises(ValueError, match="ACP_DEFAULT_PERMISSION must be one of"):
            Settings.from_env()

    def test_invalid_deny_pattern_raises_at_boot(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("OS_WEBHOOK_SECRET", self.SECRET)
        monkeypatch.setenv("ACP_DENY_PATTERNS", "([unclosed")
        with pytest.raises(ValueError, match="not a valid regex"):
            Settings.from_env()

    def test_clone_root_and_sandbox_exclusive_at_boot(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Dual agent environments never mix — from_env refuses the combo even
        # with ACP_ENABLED=false, where the host (and its construction-time
        # check) would never be built.
        monkeypatch.setenv("OS_WEBHOOK_SECRET", self.SECRET)
        monkeypatch.setenv("SANDBOX_ENABLED", "true")
        monkeypatch.setenv("SANDBOX_API_URL", "http://sandbox.test")
        monkeypatch.setenv("ACP_CLONE_ROOT", "~/clones")
        with pytest.raises(ValueError, match="mutually exclusive"):
            Settings.from_env()
        monkeypatch.setenv("ACP_ENABLED", "false")
        with pytest.raises(ValueError, match="mutually exclusive"):
            Settings.from_env()
        # Clone root alone is fine.
        monkeypatch.delenv("SANDBOX_ENABLED", raising=False)
        monkeypatch.delenv("SANDBOX_API_URL", raising=False)
        assert Settings.from_env().acp_clone_root == "~/clones"

    def test_dataclass_defaults_keep_direct_construction_working(self) -> None:
        # Phase 1 call sites construct Settings with the listener fields only;
        # the ACP knobs must default so those keep working unchanged.
        cfg = Settings(
            host="h",
            port=1,
            github_webhook_secret="FAKE-WEBHOOK-SECRET-FOR-TESTING",
            max_body_bytes=10,
            log_level="info",
        )
        assert cfg.acp_enabled is True
        assert cfg.acp_default_permission == "reject"
        assert cfg.acp_frozen_client_dir == ""


class TestFrozenClientFromEnv:
    """``ACP_FROZEN_CLIENT_DIR``: the dispatch-owned opencode bundle."""

    SECRET = "FAKE-WEBHOOK-SECRET-FOR-TESTING"

    @pytest.fixture(autouse=True)
    def _no_ambient_client_knobs(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # An ACP_OPENCODE_BIN exported in the shell fails every test here at
        # boot with the mutually-exclusive error before the code under test
        # runs; an exported ACP_FROZEN_CLIENT_DIR leaks another bundle in.
        monkeypatch.delenv("ACP_OPENCODE_BIN", raising=False)
        monkeypatch.delenv("ACP_FROZEN_CLIENT_DIR", raising=False)

    @staticmethod
    def _make_bundle(path: Path) -> str:
        (path / "bin").mkdir(parents=True)
        (path / "bin" / "opencode").write_bytes(b"fake-frozen-opencode")
        (path / "config").mkdir()
        return str(path)

    def test_frozen_client_dir_is_read_from_env(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("OS_WEBHOOK_SECRET", self.SECRET)
        bundle = self._make_bundle(tmp_path / "acp" / "2.4.3")
        monkeypatch.setenv("ACP_FROZEN_CLIENT_DIR", bundle)
        assert Settings.from_env().acp_frozen_client_dir == bundle

    @pytest.mark.parametrize("missing", ["bin/opencode", "config"])
    def test_bundle_without_binary_or_config_fails_at_boot(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing: str
    ) -> None:
        monkeypatch.setenv("OS_WEBHOOK_SECRET", self.SECRET)
        bundle = self._make_bundle(tmp_path / "acp" / "2.4.3")
        target = tmp_path / "acp" / "2.4.3" / missing
        target.rmdir() if target.is_dir() else target.unlink()
        monkeypatch.setenv("ACP_FROZEN_CLIENT_DIR", bundle)
        with pytest.raises(ValueError, match="ACP_FROZEN_CLIENT_DIR must contain"):
            Settings.from_env()

    def test_frozen_client_dir_and_opencode_bin_are_exclusive_at_boot(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The bundle supplies the binary; two answers to "which opencode"
        # would make the hash check meaningless.
        monkeypatch.setenv("OS_WEBHOOK_SECRET", self.SECRET)
        bundle = self._make_bundle(tmp_path / "acp" / "2.4.3")
        monkeypatch.setenv("ACP_FROZEN_CLIENT_DIR", bundle)
        monkeypatch.setenv("ACP_OPENCODE_BIN", "/usr/local/bin/opencode")
        with pytest.raises(ValueError, match="mutually exclusive"):
            Settings.from_env()

    def test_tilde_in_frozen_client_dir_is_expanded(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A systemd EnvironmentFile does not expand ``~`` (review of PR #67).
        monkeypatch.setenv("OS_WEBHOOK_SECRET", self.SECRET)
        monkeypatch.setenv("HOME", str(tmp_path))
        expected = tmp_path / ".local" / "share" / "acp" / "2.4.3"
        self._make_bundle(expected)
        monkeypatch.setenv("ACP_FROZEN_CLIENT_DIR", "~/.local/share/acp/2.4.3")
        assert Settings.from_env().acp_frozen_client_dir == str(expected)

    def test_relative_frozen_client_dir_resolves_against_the_service_cwd(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The process is spawned with cwd=<session workspace>: a relative
        # value would point somewhere else on every envelope.
        monkeypatch.setenv("OS_WEBHOOK_SECRET", self.SECRET)
        expected = tmp_path / "acp" / "2.4.3"
        self._make_bundle(expected)
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("ACP_FROZEN_CLIENT_DIR", "acp/2.4.3")
        assert Settings.from_env().acp_frozen_client_dir == str(expected)
