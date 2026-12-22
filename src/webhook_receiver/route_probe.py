"""Public webhook-route probe.

The listener cannot see what sits in front of it. GitHub reaches it through
tailscale funnel -> host :80 (the Caddy ``webhook-proxy`` container) -> this
listener, and each of those hops can die without the listener noticing: the
funnel once lost its serve config, and the proxy container was once stopped
for 11 days. Both outages were silent, because no delivery arrives to fail.

When ``WEBHOOK_ROUTE_PROBE_URL`` is set, the probe fetches ``<url>/health``
through that whole route on a timer. A route that does not answer 200 is
logged as a WARNING on every probe, and the current state is reported by
``GET /health`` under ``route``.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone

import httpx

logger = logging.getLogger(__name__)

Fetch = Callable[[], Awaitable[str]]
"""One probe attempt: ``""`` when the route answered, else the reason it did not."""

Clock = Callable[[], float]


def format_duration(seconds: float) -> str:
    """``80`` -> ``1 min 20 s``; ``90060`` -> ``1 d 1 h 1 min``; never negative."""
    minutes, sec = divmod(max(0, int(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    parts: list[str] = []
    if days:
        parts.append(f"{days} d")
    if hours or days:
        parts.append(f"{hours} h")
    parts.append(f"{minutes} min")
    if not days and not hours:
        parts.append(f"{sec} s")
    return " ".join(parts)


async def fetch_health(url: str, timeout: float = 10.0) -> str:
    """GET ``url``: ``""`` on HTTP 200, else ``HTTP <status>``; raises what
    httpx raises (``RouteProbe.check`` turns that into a reason).

    ``trust_env=False``: the route is fetched directly. Proxy and CA
    variables from the environment would make the probe measure a proxy
    instead, and report the route down while GitHub's deliveries succeed.
    """
    async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
        # Headers only, under a whole-request deadline: the body is unused and
        # a trickling body would otherwise hold the timer forever.
        async with asyncio.timeout(timeout), client.stream("GET", url) as response:
            status = response.status_code
    return "" if status == 200 else f"HTTP {status}"


class RouteProbe:
    """Timed probe of the public route; owns the route state ``/health`` reports."""

    def __init__(
        self,
        url: str,
        *,
        interval: float,
        first_delay: float | None = None,
        fetch: Fetch | None = None,
        clock: Clock = time.time,
    ) -> None:
        self._url = url
        self._interval = interval
        self._first_delay = min(5.0, interval) if first_delay is None else first_delay
        self._fetch: Fetch = fetch or (lambda: fetch_health(f"{url}/health"))
        self._clock = clock
        self._up: bool | None = None  # None until the first probe
        self._since = 0.0  # when the current state began
        self._detail = ""  # reason of the last failure

    async def run(self) -> None:
        """Probe forever; the caller cancels this task at shutdown."""
        await asyncio.sleep(self._first_delay)
        while True:
            try:
                await self.check()
            except Exception:
                # A watchdog that dies is worse than none: log and keep going.
                logger.exception(
                    "Public webhook route probe failed; next try in %s s",
                    self._interval,
                )
            await asyncio.sleep(self._interval)

    async def check(self) -> None:
        """Probe once and log a state change, or a continuing outage."""
        try:
            reason = await self._fetch()
        except Exception as exc:
            # A probe that cannot run is a down route, not an unknown one.
            reason = f"{type(exc).__name__}: {exc}"[:200]
        now = self._clock()
        if not reason:
            if self._up is False:
                logger.info(
                    "Public webhook route reachable again after %s (was: %s).",
                    format_duration(now - self._since),
                    self._detail,
                )
            self._up, self._since, self._detail = True, now, ""
            return
        first_failure = self._up is not False
        if first_failure:
            self._since = now
            self._up = False
        self._detail = reason
        duration = (
            "" if first_failure else f" (down {format_duration(now - self._since)})"
        )
        logger.warning(
            "Public webhook route unreachable%s: GET %s/health -> %s",
            duration,
            self._url,
            reason,
        )

    def snapshot(self) -> dict[str, object]:
        if self._up is None:
            return {"state": "unknown"}
        if self._up is True:
            return {"state": "up", "last_ok": _iso(self._since)}
        return {
            "state": "down",
            "since": _iso(self._since),
            "for_seconds": max(0, int(self._clock() - self._since)),
            "detail": self._detail,
        }


def _iso(stamp: float) -> str:
    return datetime.fromtimestamp(stamp, tz=timezone.utc).isoformat(timespec="seconds")
