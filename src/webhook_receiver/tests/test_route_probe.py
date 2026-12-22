"""Public webhook-route probe tests: state machine, log lines, and /health wiring."""

from __future__ import annotations

import asyncio
import http.server
import logging
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import suppress
from datetime import datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from webhook_receiver.app import create_app
from webhook_receiver.config import Settings
from webhook_receiver.event_store import EventStore
from webhook_receiver.route_probe import RouteProbe, fetch_health, format_duration

SECRET = "FAKE-WEBHOOK-SECRET-FOR-TESTING"
LOGGER = "webhook_receiver.route_probe"
ORIGIN = "https://funnel.example"


class ScriptedFetch:
    """Returns each scripted outcome in turn; the last one repeats."""

    calls = 0

    def __init__(self, *outcomes: str) -> None:
        self.outcomes = outcomes

    async def __call__(self) -> str:
        outcome = self.outcomes[min(self.calls, len(self.outcomes) - 1)]
        self.calls += 1
        return outcome


def make_probe(*outcomes: str) -> tuple[RouteProbe, list[float]]:
    """A probe over a scripted route and a hand-set clock (``clock[0]``)."""
    clock = [1_700_000_000.0]
    probe = RouteProbe(
        ORIGIN,
        interval=60.0,
        first_delay=0.0,
        fetch=ScriptedFetch(*outcomes),
        clock=lambda: clock[0],
    )
    return probe, clock


def iso(stamp: float) -> str:
    return datetime.fromtimestamp(stamp, tz=timezone.utc).isoformat(timespec="seconds")


def make_settings(url: str = "", interval: float = 300.0) -> Settings:
    return Settings(
        host="testserver",
        port=80,
        github_webhook_secret=SECRET,
        max_body_bytes=25 * 1024 * 1024,
        log_level="info",
        route_probe_url=url,
        route_probe_interval=interval,
    )


class _Handler(http.server.BaseHTTPRequestHandler):
    status = 200
    header_delay = 0.0
    body_delay = 0.0

    def do_GET(self) -> None:
        if self.header_delay:
            time.sleep(self.header_delay)
        self.send_response(self.status)
        self.send_header("Content-Length", "4" if self.body_delay else "0")
        self.end_headers()
        if self.body_delay:
            try:
                time.sleep(self.body_delay)
                self.wfile.write(b"late")
            except OSError:
                pass

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture()
def origin() -> Iterator[tuple[str, type[_Handler]]]:
    """A local HTTP origin whose status code the test can change."""
    _Handler.status = 200
    _Handler.header_delay = 0.0
    _Handler.body_delay = 0.0
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", _Handler
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def closed_port() -> int:
    """Bind, read the port, close: nothing listens there afterwards."""
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        return int(reserved.getsockname()[1])


def wait_for_route(client: TestClient, state: str) -> dict[str, object]:
    """Poll /health until the route probe reports ``state`` (5 s deadline)."""
    for _ in range(500):
        route = client.get("/health").json()["route"]
        if route["state"] == state:
            return route
        time.sleep(0.01)
    raise AssertionError(f"route never reported {state!r}: {route}")


class TestFormatDuration:
    @pytest.mark.parametrize(
        ("seconds", "expected"),
        [
            (-5, "0 min 0 s"),  # a backwards clock step never prints a negative
            (7, "0 min 7 s"),
            (80, "1 min 20 s"),
            (3600, "1 h 0 min"),
            (90060, "1 d 1 h 1 min"),
        ],
    )
    def test_formats(self, seconds: int, expected: str) -> None:
        assert format_duration(seconds) == expected


class TestRouteProbe:
    def test_unknown_until_the_first_probe(self) -> None:
        probe, _ = make_probe()
        assert probe.snapshot() == {"state": "unknown"}

    def test_healthy_route_is_up_and_silent(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        probe, clock = make_probe("")
        with caplog.at_level(logging.INFO, logger=LOGGER):
            asyncio.run(probe.check())
        assert probe.snapshot() == {"state": "up", "last_ok": iso(clock[0])}
        assert caplog.records == []

    def test_outage_logs_the_reason_then_its_length(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        probe, clock = make_probe("", "HTTP 502")
        with caplog.at_level(logging.INFO, logger=LOGGER):
            asyncio.run(probe.check())  # up
            clock[0] += 300
            asyncio.run(probe.check())  # first failure: the outage starts
            clock[0] += 60
            asyncio.run(probe.check())  # still down
        assert [r.levelno for r in caplog.records] == [
            logging.WARNING,
            logging.WARNING,
        ]
        first, latest = caplog.records[-2].getMessage(), caplog.records[-1].getMessage()
        assert first == (
            "Public webhook route unreachable: "
            "GET https://funnel.example/health -> HTTP 502"
        )
        assert latest == (
            "Public webhook route unreachable (down 1 min 0 s): "
            "GET https://funnel.example/health -> HTTP 502"
        )
        assert probe.snapshot() == {
            "state": "down",
            "since": iso(clock[0] - 60),
            "for_seconds": 60,
            "detail": "HTTP 502",
        }

    def test_recovery_logs_the_outage_length_at_info(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        probe, clock = make_probe("HTTP 502", "")
        with caplog.at_level(logging.INFO, logger=LOGGER):
            asyncio.run(probe.check())  # down
            clock[0] += 950400 + 180  # 11 days, 3 minutes
            asyncio.run(probe.check())  # reachable again
        recovery = caplog.records[-1]
        assert recovery.levelno == logging.INFO
        assert recovery.getMessage() == (
            "Public webhook route reachable again after 11 d 0 h 3 min "
            "(was: HTTP 502)."
        )
        assert probe.snapshot() == {"state": "up", "last_ok": iso(clock[0])}

    def test_a_fetch_that_raises_is_a_down_route(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        async def broken() -> str:
            raise ValueError("boom")

        probe = RouteProbe(
            ORIGIN, interval=60.0, first_delay=0.0, fetch=broken, clock=lambda: 0.0
        )
        with caplog.at_level(logging.INFO, logger=LOGGER):
            asyncio.run(probe.check())
        assert probe.snapshot() == {
            "state": "down",
            "since": iso(0.0),
            "for_seconds": 0,
            "detail": "ValueError: boom",
        }
        assert caplog.records[-1].getMessage().endswith("-> ValueError: boom")

    def test_a_dead_hop_is_a_connection_error(self) -> None:
        probe = RouteProbe(
            f"http://127.0.0.1:{closed_port()}",
            interval=60.0,
            first_delay=0.0,
            clock=lambda: 0.0,
        )
        asyncio.run(probe.check())
        assert str(probe.snapshot()["detail"]).startswith("ConnectError:")

    def test_environment_proxies_are_ignored(
        self, origin: tuple[str, type[_Handler]], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        dead_proxy = f"http://127.0.0.1:{closed_port()}"
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
            monkeypatch.setenv(name, dead_proxy)
        assert asyncio.run(fetch_health(f"{origin[0]}/health")) == ""

    def test_run_survives_a_broken_probe(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        ticks = 0

        def broken_clock() -> float:
            nonlocal ticks
            ticks += 1
            raise RuntimeError("clock broke")

        probe = RouteProbe(
            ORIGIN,
            interval=0.01,
            first_delay=0.0,
            fetch=ScriptedFetch(""),
            clock=broken_clock,
        )

        async def drive() -> None:
            task = asyncio.create_task(probe.run())
            for _ in range(500):
                if ticks >= 3:
                    break
                await asyncio.sleep(0.01)
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

        with caplog.at_level(logging.INFO, logger=LOGGER):
            asyncio.run(drive())
        # A failure outside the fetch is logged and the timer keeps going.
        assert ticks == 3
        assert len(caplog.records) == 3
        assert all("route probe failed" in r.getMessage() for r in caplog.records)


class TestFetchHealth:
    def test_200_is_up(self, origin: tuple[str, type[_Handler]]) -> None:
        assert asyncio.run(fetch_health(f"{origin[0]}/health")) == ""

    def test_other_statuses_are_named(self, origin: tuple[str, type[_Handler]]) -> None:
        origin[1].status = 502
        assert asyncio.run(fetch_health(f"{origin[0]}/health")) == "HTTP 502"

    def test_a_stalled_body_does_not_hold_the_probe(
        self, origin: tuple[str, type[_Handler]]
    ) -> None:
        origin[1].body_delay = 2.0
        started = time.monotonic()
        assert asyncio.run(fetch_health(f"{origin[0]}/health", timeout=0.5)) == ""
        assert time.monotonic() - started < 1.0

    def test_a_slow_header_reply_hits_the_whole_request_deadline(
        self, origin: tuple[str, type[_Handler]]
    ) -> None:
        origin[1].header_delay = 1.5
        with pytest.raises((TimeoutError, httpx.TimeoutException)):
            asyncio.run(fetch_health(f"{origin[0]}/health", timeout=0.2))


class TestHealthWiring:
    def test_route_absent_while_the_probe_is_off(self) -> None:
        with TestClient(create_app(make_settings(), EventStore())) as client:
            assert client.get("/health").json() == {"status": "ok"}

    def test_route_reports_the_public_route(
        self, origin: tuple[str, type[_Handler]]
    ) -> None:
        origin[1].status = 502
        settings = make_settings(url=origin[0], interval=0.02)
        with TestClient(create_app(settings, EventStore())) as client:
            down = wait_for_route(client, "down")
            assert down["detail"] == "HTTP 502"
            origin[1].status = 200
            assert set(wait_for_route(client, "up")) == {"state", "last_ok"}
