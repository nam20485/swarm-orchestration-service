"""Contract tests for the committed frozen-client assets (``acp-client/``).

``scripts/freeze-acp-client.ps1`` mirrors ``acp-client/`` into the
dispatch-owned bundle the receiver runs when ``ACP_FROZEN_CLIENT_DIR`` is
set. These tests drift-guard what gets frozen: the pin, a global config that
is nothing but the model pin, and every slash command the state map invokes.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from webhook_receiver import acp_host, prompt_builder

ASSETS = Path(__file__).resolve().parents[3] / "acp-client"


def _read_json(relative: str) -> dict:
    return json.loads((ASSETS / relative).read_text(encoding="utf-8"))


class TestPin:
    def test_pins_a_version_and_a_64_hex_sha256(self) -> None:
        pin = _read_json("pin.json")
        assert re.fullmatch(r"\d+\.\d+\.\d+", pin["opencode_version"])
        assert re.fullmatch(r"[0-9a-f]{64}", pin["binary_sha256"])

    def test_receiver_resolves_the_committed_pin_by_default(self) -> None:
        # acp_host locates the pin relative to its own file
        # (src/webhook_receiver/ -> acp-client/). A layout change must fail
        # here, not at the first frozen dispatch (review of PR #67).
        assert acp_host._FROZEN_CLIENT_PIN == ASSETS / "pin.json"
        assert acp_host._FROZEN_CLIENT_PIN.is_file()


class TestFrozenConfig:
    def test_global_config_is_schema_and_model_only(self) -> None:
        # No plugins, MCP servers or instructions ride in the frozen global
        # config: those come from the clone's own project config. Global
        # here is exact — project-level config still applies (review of
        # PR #67).
        assert sorted(_read_json("config/opencode.json")) == ["$schema", "model"]

    def test_config_tree_holds_the_config_and_the_two_map_commands_only(self) -> None:
        files = sorted(
            path.relative_to(ASSETS / "config").as_posix()
            for path in (ASSETS / "config").rglob("*")
            if path.is_file()
        )
        assert files == [
            "commands/fix-failing-workflows.md",
            "commands/resolve-pr-comments.md",
            "opencode.json",
        ]


class TestMapCommandsAreBundled:
    """Every slash command the state map invokes must reach a session.

    In frozen mode the session's commands come from the bundle, so a command
    the map names has to be bundled — or stamped into every clone by the
    template, like ``gh-issue-tracking-init`` (swarm-context
    ``.agents/skills/``).
    """

    CLONE_STAMPED = {"gh-issue-tracking-init"}

    def test_every_slash_command_the_map_invokes_is_available(self) -> None:
        invoked = set(
            re.findall(
                r"(?<![\w/>.\-<])/([a-z][a-z0-9-]{3,40})(?![\w/-])",
                prompt_builder._REV2_STATE_MAP,
            )
        )
        bundled = {path.stem for path in (ASSETS / "config" / "commands").glob("*.md")}
        assert "resolve-pr-comments" in invoked  # the pattern still sees commands
        assert invoked - bundled - self.CLONE_STAMPED == set()
