"""Signed-in connection to one Paxton10 site, with automatic re-sign-in and an optional fallback route.

No Home Assistant imports, so it can be tested and reused on its own.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import time
from collections.abc import Callable
from typing import Any

import aiohttp

from .api import (
    READ_POSTS,
    DirectTransport,
    PaxtonAuthError,
    PaxtonBlockedRequest,
    PaxtonClient,
    PaxtonError,
    PaxtonSignInPaced,
    PaxtonSignInRejected,
    RemoteTransport,
    Response,
)
from .const import ROUTE_DIRECT, ROUTE_REMOTE

_LOGGER = logging.getLogger(__name__)

# After a failed sign-in, wait before the next one: 10 s, then doubling up to 5 min. Every poll
# loop signs in through here, so this paces them all, and keeps a refused account from being retried
# every few seconds.
SIGN_IN_BACKOFF_START = 10.0
SIGN_IN_BACKOFF_MAX = 300.0
# A sign-in refused without "InvalidCredentials" counts as a rejected password only after this long.
SIGN_IN_REJECTED_GRACE = 900.0
_monotonic = time.monotonic  # tests replace this


class PaxtonForbidden(PaxtonError):
    """The account isn't allowed to make this call (HTTP 403 or 405)."""


class PaxtonNotFound(PaxtonError):
    """HTTP 404."""


def create_client(session: aiohttp.ClientSession, route: str, target: str, allow_writes: bool) -> PaxtonClient:
    """Build a client for one route. Tests patch this."""
    if route == ROUTE_DIRECT:
        transport: DirectTransport | RemoteTransport = DirectTransport(session, target)
    elif route == ROUTE_REMOTE:
        transport = RemoteTransport(session, target)
    else:
        raise ValueError(f"unknown route {route!r}")
    return PaxtonClient(transport, allow_writes=allow_writes)


def _is_read(method: str, path: str) -> bool:
    return method.upper() == "GET" or any(p.match(path) for p in READ_POSTS)


def other_route(route: str) -> str:
    return ROUTE_REMOTE if route == ROUTE_DIRECT else ROUTE_DIRECT


class PaxtonConnection:
    """Keeps one signed-in client. Signs in again on a 401 or a dropped connection."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        route: str,
        target: str,
        username: str,
        pw_hash: str,
        allow_writes: bool = False,
        fallback_target: str | None = None,
    ) -> None:
        self._session = session
        self._routes: list[tuple[str, str]] = [(route, target)]
        if fallback_target:
            self._routes.append((other_route(route), fallback_target))
        self._username = username
        self._pw_hash = pw_hash
        self.allow_writes = allow_writes
        self._client: PaxtonClient | None = None
        self.active_route: str | None = None
        self._lock = asyncio.Lock()
        self._closed = False  # set by close(); a closed connection never signs in again
        self._sign_in_delay = 0.0
        self._next_sign_in = 0.0  # monotonic time before which no sign-in is tried
        self._rejected_since: float | None = None  # first generic refusal since the last sign-in
        # Called after every sign-in that works, so a poll loop in backoff can retry at once.
        self.on_signed_in: Callable[[], None] | None = None
        self._failures_logged: set[str] = set()  # sign-in failures already warned about this outage

    async def connect(self) -> None:
        """Sign in on the first route that works. Auth errors are final: the password is wrong on every route."""
        async with self._lock:
            await self._connect_locked()

    async def _connect_locked(self) -> None:
        await self._drop()
        if self._closed:
            # A job that was already running when the entry unloaded mustn't leave a new client open.
            raise PaxtonError("connection closed")
        now = _monotonic()
        if now < self._next_sign_in:
            raise PaxtonSignInPaced(f"sign-in failed; next try in {math.ceil(self._next_sign_in - now)} s")
        last: PaxtonError | None = None
        for route, target in self._routes:
            client = create_client(self._session, route, target, self.allow_writes)
            try:
                await client.sign_in_with_hash(self._username, self._pw_hash)
            except PaxtonAuthError:
                await client.close()
                self._sign_in_failed()
                raise
            except PaxtonSignInRejected as err:
                await client.close()
                if self._rejected_since is None:
                    self._rejected_since = now
                if now - self._rejected_since >= SIGN_IN_REJECTED_GRACE:
                    self._sign_in_failed()
                    raise PaxtonAuthError(f"{err}, for {SIGN_IN_REJECTED_GRACE / 60:.0f} minutes") from err
                self._log_sign_in_failure(route, err)
                last = err
                continue
            except PaxtonError as err:
                await client.close()
                self._log_sign_in_failure(route, err)
                last = err
                continue
            if route != self._routes[0][0]:
                _LOGGER.warning("Paxton10 is using the fallback route (%s)", route)
            self._client, self.active_route = client, route
            self._sign_in_delay, self._next_sign_in, self._rejected_since = 0.0, 0.0, None
            self._failures_logged.clear()
            if self.on_signed_in:
                self.on_signed_in()
            return
        self._sign_in_failed()
        raise last or PaxtonError("no route configured")

    def _log_sign_in_failure(self, route: str, err: PaxtonError) -> None:
        """Warn once per outage, and again when the reason changes: refused, then HTTP 502, is a
        server starting up. Repeats go to debug; the coordinator already logs unavailable and back."""
        reason = f"{route}: {err}"
        if reason in self._failures_logged:
            _LOGGER.debug("Paxton10 sign-in over %s failed again: %s", route, err)
            return
        self._failures_logged.add(reason)
        _LOGGER.warning("Paxton10 sign-in over %s failed: %s", route, err)

    def _sign_in_failed(self) -> None:
        self._sign_in_delay = min(max(self._sign_in_delay * 2, SIGN_IN_BACKOFF_START), SIGN_IN_BACKOFF_MAX)
        self._next_sign_in = _monotonic() + self._sign_in_delay

    async def try_primary(self) -> bool:
        """While on the fallback route, try the primary route on a separate client.

        The working fallback client stays in place unless the primary signs in. Returns True on a switch.
        """
        route, target = self._routes[0]
        if self._closed or self.active_route in (None, route):
            return False
        probe = create_client(self._session, route, target, self.allow_writes)
        try:
            await probe.sign_in_with_hash(self._username, self._pw_hash)
        except PaxtonError as err:
            await probe.close()
            _LOGGER.debug("Paxton10 primary route (%s) still unavailable: %s", route, err)
            return False
        async with self._lock:
            if self._closed:
                await probe.close()
                return False
            old, self._client, self.active_route = self._client, probe, route
        if old:
            with contextlib.suppress(Exception):
                await old.close()
        _LOGGER.info("Paxton10 is back on the %s route", route)
        return True

    async def _drop(self) -> None:
        if self._client:
            with contextlib.suppress(Exception):
                await self._client.close()
        self._client, self.active_route = None, None

    async def close(self) -> None:
        async with self._lock:
            self._closed = True
            await self._drop()

    @property
    def session(self) -> aiohttp.ClientSession:
        return self._session

    async def hub_target(self) -> tuple[str, Callable[[], str | None]] | None:
        """The live hub's base URL and a token getter, or None when the active route isn't Direct.

        Signs in first if needed. The getter reads the current token on every call, so the hub
        picks up a new token after a re-sign-in without reconnecting.
        """
        async with self._lock:
            if self._client is None:
                await self._connect_locked()
            client = self._client
        assert client
        if self.active_route != ROUTE_DIRECT or not isinstance(client.transport, DirectTransport):
            return None

        def token() -> str | None:
            return self._client.token if self._client else None

        return client.transport.base_url, token

    async def remote_hub(self) -> tuple[RemoteTransport, Callable[[], str | None]] | None:
        """The relay transport and a token getter for live pushes on Remote, or None off Remote.

        Signs in first if needed. Pushes ride the REST socket, so a reconnect of the client means
        a new transport: the old one closes, and the live feed subscribes again on the new one.
        """
        async with self._lock:
            if self._client is None:
                await self._connect_locked()
            client = self._client
        assert client
        if self.active_route != ROUTE_REMOTE or not isinstance(client.transport, RemoteTransport):
            return None

        def token() -> str | None:
            return self._client.token if self._client else None

        return client.transport, token

    async def renew(self) -> None:
        """Drop the client, so the next call signs in again. For a token the hub rejected."""
        async with self._lock:
            await self._drop()

    async def get(self, path: str) -> Any:
        return await self._request("GET", path, None)

    async def post(self, path: str, data: Any) -> Any:
        return await self._request("POST", path, data)

    async def _request(self, method: str, path: str, data: Any) -> Any:
        """Send one call and return the parsed body. Retries once after signing in again."""
        for attempt in (1, 2):
            async with self._lock:
                if self._client is None:
                    await self._connect_locked()
                client = self._client
            assert client
            try:
                resp: Response = await (client.get(path) if method == "GET" else client.post(path, data))
            except PaxtonBlockedRequest:
                raise
            except PaxtonAuthError:
                # Token expired or rejected. Sign in again once; a second 401 is real.
                if attempt == 2:
                    raise
                async with self._lock:
                    if self._client is client:
                        await self._drop()
                continue
            except PaxtonError:
                # Dropped relay or network error. Reconnect on the next call, unless try_primary
                # swapped the client while this call was in flight: the new one is signed in, so
                # the call is simply made again on it.
                async with self._lock:
                    swapped = self._client is not None and self._client is not client
                    if not swapped:
                        await self._drop()
                # Never repeat a write: the site may have carried out the first one before the reply was lost.
                if swapped and attempt == 1 and _is_read(method, path):
                    continue
                raise
            if resp.status in (403, 405):
                raise PaxtonForbidden(f"{method} {path}: HTTP {resp.status}")
            if resp.status == 404:
                raise PaxtonNotFound(f"{method} {path}: HTTP 404")
            if resp.status >= 400:
                raise PaxtonError(f"{method} {path}: HTTP {resp.status}")
            return resp.body
        raise PaxtonError("unreachable")  # pragma: no cover
