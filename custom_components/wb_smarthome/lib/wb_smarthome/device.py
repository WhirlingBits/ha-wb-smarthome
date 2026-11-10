"""Async client of one WB Smarthome device."""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import logging
from collections.abc import Callable
from typing import Any

import aiohttp

from .const import (
    API_VERSION,
    DEFAULT_PORT,
    INFO_PATH,
    METHOD_COMMAND,
    METHOD_GET_ENTITIES,
    METHOD_GET_INFO,
    METHOD_GET_STATES,
    NOTIFY_DEVICE,
    NOTIFY_EVENT,
    NOTIFY_STATE,
    RPC_PATH,
)
from .exceptions import CannotConnect, InvalidAuth, RpcError, UnsupportedApiVersion, WbSmarthomeError
from .models import DeviceInfo, Entity

_LOGGER = logging.getLogger(__name__)

StateCallback = Callable[[str, str | None, str], None]
"""(entity_id, channel, value)"""
EventCallback = Callable[[str, str, str | None], None]
"""(entity_id, event, value)"""
ConnectionCallback = Callable[[bool], None]
DeviceCallback = Callable[[], None]

RECONNECT_DELAYS = (1, 2, 5, 10, 30, 60)
HEARTBEAT = 30.0


def _base_url(host: str, port: int) -> str:
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"  # IPv6
    return f"http://{host}:{port}"


async def fetch_info(
    session: aiohttp.ClientSession, host: str, port: int = DEFAULT_PORT, timeout: float = 10.0
) -> DeviceInfo:
    """GET /info: device summary, no authentication needed."""
    try:
        async with session.get(
            _base_url(host, port) + INFO_PATH, timeout=aiohttp.ClientTimeout(total=timeout)
        ) as resp:
            resp.raise_for_status()
            data = await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, json.JSONDecodeError) as err:
        raise CannotConnect(f"{host}:{port}: {err}") from err
    try:
        return DeviceInfo.from_dict(data)
    except (KeyError, TypeError, ValueError) as err:
        raise CannotConnect(f"{host}:{port}: unexpected /info response") from err


class WbSmarthomeDevice:
    """Connection to one device.

    ``connect()`` opens a WebSocket, loads info, entities and states and keeps
    them up to date with the notifications of the device. With ``reconnect``
    the connection is opened again after the device restarted or the network
    dropped.
    """

    def __init__(
        self,
        host: str,
        port: int = DEFAULT_PORT,
        token: str | None = None,
        session: aiohttp.ClientSession | None = None,
        request_timeout: float = 10.0,
    ) -> None:
        self.host = host
        self.port = port
        self._token = token or None
        self._session = session
        self._own_session = session is None
        self._timeout = request_timeout

        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._reader: asyncio.Task[None] | None = None
        self._reconnect_task: asyncio.Task[None] | None = None
        self._resync_task: asyncio.Task[None] | None = None
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._closing = False
        self._reconnect = False
        self._syncing = False
        self._buffered: list[dict[str, Any]] = []

        self.info: DeviceInfo | None = None
        self.entities: dict[str, Entity] = {}
        self.states: dict[tuple[str, str | None], str] = {}

        self._state_cbs: list[StateCallback] = []
        self._event_cbs: list[EventCallback] = []
        self._connection_cbs: list[ConnectionCallback] = []
        self._device_cbs: list[DeviceCallback] = []

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------
    @property
    def base_url(self) -> str:
        return _base_url(self.host, self.port)

    @property
    def connected(self) -> bool:
        return self._ws is not None and not self._ws.closed

    def state(self, entity_id: str, channel: str | None = None) -> str | None:
        """Last known value of a main state (channel None) or channel."""
        return self.states.get((entity_id, channel))

    # ------------------------------------------------------------------
    # Subscriptions (callbacks run in the event loop, keep them short)
    # ------------------------------------------------------------------
    def subscribe_state(self, cb: StateCallback) -> Callable[[], None]:
        return self._subscribe(self._state_cbs, cb)

    def subscribe_event(self, cb: EventCallback) -> Callable[[], None]:
        return self._subscribe(self._event_cbs, cb)

    def subscribe_connection(self, cb: ConnectionCallback) -> Callable[[], None]:
        return self._subscribe(self._connection_cbs, cb)

    def subscribe_device(self, cb: DeviceCallback) -> Callable[[], None]:
        """Called after the device changed its entities and they were loaded again."""
        return self._subscribe(self._device_cbs, cb)

    @staticmethod
    def _subscribe(lst: list[Any], cb: Any) -> Callable[[], None]:
        lst.append(cb)

        def unsubscribe() -> None:
            with contextlib.suppress(ValueError):
                lst.remove(cb)

        return unsubscribe

    @staticmethod
    def _fire(lst: list[Any], *args: Any) -> None:
        for cb in list(lst):
            try:
                cb(*args)
            except Exception:  # noqa: BLE001 - a broken callback must not stop the client
                _LOGGER.exception("Error in callback %s", cb)

    # ------------------------------------------------------------------
    # Connection
    # ------------------------------------------------------------------
    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"} if self._token else {}

    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None:
            self._session = aiohttp.ClientSession()
        return self._session

    async def connect(self, reconnect: bool = True) -> None:
        """Connect and load everything.

        Raises CannotConnect, InvalidAuth or UnsupportedApiVersion. After a
        successful connect, ``reconnect`` keeps the connection alive.
        """
        self._closing = False
        self._reconnect = reconnect
        await self._open()

    async def disconnect(self) -> None:
        self._closing = True
        for task in (self._reconnect_task, self._resync_task):
            if task is not None:
                task.cancel()
        self._reconnect_task = None
        self._resync_task = None
        if self._ws is not None:
            await self._ws.close()
        if self._reader is not None:
            self._reader.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reader
            self._reader = None
        self._ws = None
        if self._own_session and self._session is not None:
            await self._session.close()
            self._session = None

    async def _check_auth(self) -> None:
        """POST /rpc once: tells a wrong token (401) apart from other errors."""
        body = {"jsonrpc": "2.0", "id": 0, "method": METHOD_GET_INFO}
        try:
            async with self._get_session().post(
                self.base_url + RPC_PATH,
                json=body,
                headers=self._headers(),
                timeout=aiohttp.ClientTimeout(total=self._timeout),
            ) as resp:
                if resp.status == 401:
                    raise InvalidAuth("token missing or wrong")
                resp.raise_for_status()
                data = await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, json.JSONDecodeError) as err:
            raise CannotConnect(f"{self.host}:{self.port}: {err}") from err
        if "result" in data:
            info = DeviceInfo.from_dict(data["result"])
            if info.api > API_VERSION:
                raise UnsupportedApiVersion(info.api)

    async def _open(self) -> None:
        await self._check_auth()
        try:
            self._ws = await self._get_session().ws_connect(
                self.base_url + RPC_PATH,
                headers=self._headers(),
                heartbeat=HEARTBEAT,
                timeout=aiohttp.ClientWSTimeout(ws_close=self._timeout),
            )
        except aiohttp.WSServerHandshakeError as err:
            if err.status == 401:
                raise InvalidAuth("token missing or wrong") from err
            raise CannotConnect(str(err)) from err
        except (aiohttp.ClientError, TimeoutError) as err:
            raise CannotConnect(f"{self.host}:{self.port}: {err}") from err

        self._reader = asyncio.get_running_loop().create_task(self._read_loop(self._ws))
        try:
            await self._sync()
        except WbSmarthomeError:
            await self._ws.close()
            raise
        _LOGGER.debug("Connected to %s (%s)", self.info.id if self.info else "?", self.base_url)
        self._fire(self._connection_cbs, True)

    async def _sync(self) -> None:
        """Load info, entities and states (spec section 10)."""
        self._syncing = True
        self._buffered = []
        try:
            info = DeviceInfo.from_dict(await self.call(METHOD_GET_INFO))
            if info.api > API_VERSION:
                raise UnsupportedApiVersion(info.api)
            entities = await self.call(METHOD_GET_ENTITIES)
            states = await self.call(METHOD_GET_STATES)
        finally:
            self._syncing = False
        self.info = info
        self.entities = {e["id"]: Entity.from_dict(e) for e in entities.get("entities", [])}
        self.states = {(s["id"], s.get("channel")): s["value"] for s in states.get("states", [])}
        buffered, self._buffered = self._buffered, []
        for msg in buffered:
            self._handle_notification(msg)

    async def _read_loop(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        try:
            async for msg in ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                    except json.JSONDecodeError:
                        _LOGGER.warning("Invalid message from %s: %s", self.host, msg.data[:200])
                        continue
                    if isinstance(data, dict):
                        self._dispatch(data)
                elif msg.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSE):
                    break
        finally:
            self._on_closed(ws)

    def _on_closed(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        if ws is not self._ws:
            return
        self._ws = None
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(CannotConnect("connection closed"))
        self._pending.clear()
        if self._closing:
            return
        _LOGGER.info("Connection to %s lost", self.host)
        self._fire(self._connection_cbs, False)
        if self._reconnect and (self._reconnect_task is None or self._reconnect_task.done()):
            self._reconnect_task = asyncio.get_running_loop().create_task(self._reconnect_loop())

    async def _reconnect_loop(self) -> None:
        for attempt in itertools.count():
            delay = RECONNECT_DELAYS[min(attempt, len(RECONNECT_DELAYS) - 1)]
            await asyncio.sleep(delay)
            if self._closing:
                return
            try:
                await self._open()
                return
            except InvalidAuth:
                _LOGGER.error("Reconnect to %s: token rejected, giving up", self.host)
                return
            except WbSmarthomeError as err:
                _LOGGER.debug("Reconnect to %s failed: %s", self.host, err)

    # ------------------------------------------------------------------
    # Messages
    # ------------------------------------------------------------------
    def _dispatch(self, data: dict[str, Any]) -> None:
        if "id" in data and ("result" in data or "error" in data):
            fut = self._pending.pop(data["id"], None) if isinstance(data["id"], int) else None
            if fut is None or fut.done():
                return
            if "error" in data:
                err = data["error"] or {}
                fut.set_exception(RpcError(int(err.get("code", 0)), str(err.get("message", ""))))
            else:
                fut.set_result(data["result"])
            return
        if "method" in data:
            if self._syncing and data["method"] != NOTIFY_DEVICE:
                self._buffered.append(data)
            else:
                self._handle_notification(data)

    def _handle_notification(self, data: dict[str, Any]) -> None:
        method = data.get("method")
        params = data.get("params") or {}
        if method == NOTIFY_STATE:
            entity_id, channel, value = params.get("id"), params.get("channel"), params.get("value")
            if not isinstance(entity_id, str) or not isinstance(value, str):
                return
            self.states[(entity_id, channel)] = value
            self._fire(self._state_cbs, entity_id, channel, value)
        elif method == NOTIFY_EVENT:
            entity_id, event = params.get("id"), params.get("event")
            if isinstance(entity_id, str) and isinstance(event, str):
                self._fire(self._event_cbs, entity_id, event, params.get("value"))
        elif method == NOTIFY_DEVICE:
            if self._resync_task is None or self._resync_task.done():
                self._resync_task = asyncio.get_running_loop().create_task(self._resync())

    async def _resync(self) -> None:
        try:
            await self._sync()
        except WbSmarthomeError as err:
            _LOGGER.warning("Reloading %s failed: %s", self.host, err)
            return
        self._fire(self._device_cbs)

    async def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        """Send a request over the WebSocket and wait for the result."""
        ws = self._ws
        if ws is None or ws.closed:
            raise CannotConnect("not connected")
        req_id = next(self._ids)
        request: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            request["params"] = params
        fut: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending[req_id] = fut
        try:
            await ws.send_str(json.dumps(request))
            async with asyncio.timeout(self._timeout):
                return await fut
        except TimeoutError as err:
            raise CannotConnect(f"{method}: no response") from err
        except (aiohttp.ClientError, ConnectionResetError) as err:
            raise CannotConnect(str(err)) from err
        finally:
            self._pending.pop(req_id, None)

    async def command(
        self, entity_id: str, value: str | float | bool | dict[str, Any] | list[Any], channel: str | None = None
    ) -> None:
        """Entity.Command. The new state arrives later as a notification."""
        params: dict[str, Any] = {"id": entity_id, "value": value}
        if channel is not None:
            params["channel"] = channel
        await self.call(METHOD_COMMAND, params)

    async def refresh(self) -> None:
        """Load info, entities and states again."""
        await self._sync()
