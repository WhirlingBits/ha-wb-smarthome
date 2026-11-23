"""Async client of one WB Smarthome device."""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import logging
import time
from collections.abc import Callable
from typing import Any

import aiohttp
from aiohttp import web

from .const import (
    API_VERSION,
    DEFAULT_PORT,
    ERR_METHOD_NOT_FOUND,
    INFO_PATH,
    METHOD_COMMAND,
    METHOD_GET_ENTITIES,
    METHOD_GET_INFO,
    METHOD_GET_STATES,
    METHOD_HUB_GET_CONFIG,
    METHOD_HUB_SET_CONFIG,
    METHOD_SLEEP,
    METHOD_STAY_AWAKE,
    METHOD_SYS_FACTORY_RESET,
    METHOD_SYS_UPDATE,
    METHOD_SYS_GET_CONFIG,
    METHOD_SYS_REBOOT,
    METHOD_SYS_SET_CONFIG,
    METHOD_SYS_STATUS,
    NOTIFY_DEVICE,
    NOTIFY_EVENT,
    NOTIFY_STATE,
    NOTIFY_UPDATE,
    NOTIFY_WAKE,
    RPC_PATH,
    SLEEP_GRACE_FACTOR,
    SLEEP_GRACE_SECONDS,
)
from .display import (
    METHOD_DISPLAY_GET_INFO,
    METHOD_DISPLAY_GET_LAYOUT,
    METHOD_DISPLAY_SET_LAYOUT,
    METHOD_DISPLAY_SET_VALUES,
)
from .exceptions import CannotConnect, InvalidAuth, RpcError, UnsupportedApiVersion, WbSmarthomeError
from .models import DeviceInfo, Entity

_LOGGER = logging.getLogger(__name__)

StateCallback = Callable[[str, str | None, str], None]
"""(entity_id, channel, value)"""
EventCallback = Callable[[str, str, str | None], None]
"""(entity_id, event, value)"""
NotificationCallback = Callable[[str, dict[str, Any]], None]
"""(method, params) of a notification of the application, e.g. Display.Request"""
AvailabilityCallback = Callable[[bool], None]
"""(available) - also called when a sleeping device connects or goes to sleep"""
DeviceCallback = Callable[[], None]
"""Called after the device changed its entities (reload of the entities needed)."""
UpdateCallback = Callable[["dict[str, Any] | None"], None]
"""Progress of a firmware update: {"state": queued|downloading|done|failed, "progress": 0..100, "error"?}"""

RECONNECT_DELAYS = (1, 2, 5, 10, 30, 60)
HEARTBEAT = 30.0

AnyWebSocket = aiohttp.ClientWebSocketResponse | web.WebSocketResponse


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
    """One device, reached over the local API or connected to a hub.

    Always-on devices: ``connect()`` opens a WebSocket, loads info, entities and
    states and keeps them up to date; with ``reconnect`` the connection is
    opened again after a restart of the device.

    Sleeping (battery) devices (protocol section 13) are reached when they wake
    up: they connect to the hub themselves (:class:`~wb_smarthome.hub.WbSmarthomeHub`
    calls :meth:`run_attached`) or announce themselves with mDNS
    (:meth:`wake_hint`). In between they stay available with their last values
    and commands are queued until the next wake-up.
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

        self._ws: AnyWebSocket | None = None
        self._attached = False  # connection opened by the device (hub)
        self._reader: asyncio.Task[None] | None = None
        self._reconnect_task: asyncio.Task[None] | None = None
        self._resync_task: asyncio.Task[None] | None = None
        self._wake_task: asyncio.Task[None] | None = None
        self._expire_handle: asyncio.TimerHandle | None = None
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._closing = False
        self._reconnect = False
        self._syncing = False
        self._buffered: list[dict[str, Any]] = []
        self._queued: dict[tuple[str, str | None], Any] = {}
        self._queued_calls: dict[str, dict[str, Any] | None] = {}   # method -> params, for sleeping devices
        self._last_available = False

        self.info: DeviceInfo | None = None
        self.entities: dict[str, Entity] = {}
        self._raw_entities: list[dict[str, Any]] = []
        self.states: dict[tuple[str, str | None], str] = {}
        self.last_seen: float | None = None  # time.time() of the last message from the device
        self.auto_sleep = True  # send Device.Sleep to sleeping devices when done

        self._state_cbs: list[StateCallback] = []
        self._event_cbs: list[EventCallback] = []
        self._notification_cbs: list[NotificationCallback] = []
        self._availability_cbs: list[AvailabilityCallback] = []
        self._device_cbs: list[DeviceCallback] = []
        self._update_cbs: list[UpdateCallback] = []
        self.update_progress: dict[str, Any] | None = None   # firmware update (protocol section 14)

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------
    @property
    def base_url(self) -> str:
        return _base_url(self.host, self.port)

    @property
    def connected(self) -> bool:
        return self._ws is not None and not self._ws.closed

    @property
    def sleeping_device(self) -> bool:
        return self.info is not None and self.info.sleeping

    @property
    def available(self) -> bool:
        """Connected, or a sleeping device that has not missed a wake-up (1.5 x period + 30 s)."""
        if self.connected:
            return True
        if not self.sleeping_device or self.last_seen is None:
            return False
        return time.time() - self.last_seen <= self._sleep_grace()

    @property
    def queued_commands(self) -> dict[tuple[str, str | None], Any]:
        return dict(self._queued)

    @property
    def queued_calls(self) -> dict[str, dict[str, Any] | None]:
        return dict(self._queued_calls)

    def queue_call(self, method: str, params: dict[str, Any] | None = None) -> None:
        """Run a request at the next wake-up of a sleeping device (e.g. Sys.SetConfig, Sys.Reboot).

        A newer call of the same method replaces the older one. Sys.Reboot always runs last.
        """
        self._queued_calls.pop(method, None)
        self._queued_calls[method] = params

    def _sleep_grace(self) -> float:
        assert self.info is not None
        return self.info.sleep * SLEEP_GRACE_FACTOR + SLEEP_GRACE_SECONDS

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

    def subscribe_notification(self, cb: NotificationCallback) -> Callable[[], None]:
        """Notifications of the application (methods with a prefix of their own such as
        ``Display.Request``), not those of the protocol (Notify*)."""
        return self._subscribe(self._notification_cbs, cb)

    def subscribe_availability(self, cb: AvailabilityCallback) -> Callable[[], None]:
        """Called with :attr:`available` whenever the connection or the availability changes."""
        return self._subscribe(self._availability_cbs, cb)

    subscribe_connection = subscribe_availability  # name of version 0.1

    def subscribe_device(self, cb: DeviceCallback) -> Callable[[], None]:
        """Called after the device changed its entities and they were loaded again."""
        return self._subscribe(self._device_cbs, cb)

    def subscribe_update(self, cb: UpdateCallback) -> Callable[[], None]:
        """Called with :attr:`update_progress` when a firmware update is queued, progresses or ends."""
        return self._subscribe(self._update_cbs, cb)

    def _set_update(self, progress: dict[str, Any] | None) -> None:
        if progress != self.update_progress:
            self.update_progress = progress
            self._fire(self._update_cbs, progress)

    def _new_connection(self) -> None:
        """The device (re)connected: an update that was running has ended (restart, or aborted)."""
        if self.update_progress is not None and self.update_progress.get("state") in ("downloading", "done"):
            self._set_update(None)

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

    def _availability_changed(self) -> None:
        """Fire the callbacks and plan the expiry of a sleeping device."""
        if self._expire_handle is not None:
            self._expire_handle.cancel()
            self._expire_handle = None
        available = self.available
        if available and not self.connected and self.sleeping_device and self.last_seen is not None:
            delay = self.last_seen + self._sleep_grace() - time.time() + 0.1
            self._expire_handle = asyncio.get_running_loop().call_later(max(delay, 0.1), self._availability_changed)
        self._last_available = available
        self._fire(self._availability_cbs, available)

    def _seen(self) -> None:
        self.last_seen = time.time()

    # ------------------------------------------------------------------
    # Snapshot (hubs keep info, entities and states across restarts)
    # ------------------------------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        return {
            "info": self.info.to_dict() if self.info else None,
            "entities": self._raw_entities,
            "states": [{"id": i, "channel": c, "value": v} for (i, c), v in self.states.items()],
            "last_seen": self.last_seen,
        }

    def restore(self, data: dict[str, Any]) -> None:
        """Load a :meth:`snapshot`, e.g. while a sleeping device is asleep."""
        if data.get("info"):
            self.info = DeviceInfo.from_dict(data["info"])
        self._set_entities(data.get("entities") or [])
        self.states = {(s["id"], s.get("channel")): s["value"] for s in data.get("states") or []}
        self.last_seen = data.get("last_seen")

    def _set_entities(self, raw: list[dict[str, Any]]) -> None:
        self._raw_entities = list(raw)
        self.entities = {e["id"]: Entity.from_dict(e) for e in raw}

    # ------------------------------------------------------------------
    # Connection opened by the client (local API)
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
        successful connect, ``reconnect`` keeps the connection alive (sleeping
        devices: see :meth:`wake_hint`).
        """
        self._closing = False
        self._reconnect = reconnect
        await self._open()

    async def disconnect(self) -> None:
        self._closing = True
        for task in (self._reconnect_task, self._resync_task, self._wake_task):
            if task is not None:
                task.cancel()
        self._reconnect_task = None
        self._resync_task = None
        self._wake_task = None
        if self._expire_handle is not None:
            self._expire_handle.cancel()
            self._expire_handle = None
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

    async def wake_hint(self, host: str | None = None, port: int | None = None) -> None:
        """The device announced itself (mDNS): connect now instead of waiting for a retry.

        This is how sleeping devices without a hub connection are reached while
        they are awake (protocol section 13.3).
        """
        if host:
            self.host = host
        if port:
            self.port = port
        if self.connected or self._closing:
            return
        # Reached through its announcement (e.g. set up from a snapshot): keep it connected from now on,
        # in case the device is (no longer) a sleeping one
        self._reconnect = True
        if self._reconnect_task is not None:
            self._reconnect_task.cancel()
            self._reconnect_task = None
        try:
            await self._open()
        except WbSmarthomeError as err:
            _LOGGER.debug("Connecting to %s after its announcement failed: %s", self.host, err)
            self._schedule_reconnect()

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
            ws = await self._get_session().ws_connect(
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

        await self._replace_connection(ws, attached=False)
        self._reader = asyncio.get_running_loop().create_task(self._read_loop(ws))
        try:
            await self._sync()
        except WbSmarthomeError:
            await ws.close()
            raise
        self._seen()
        self._new_connection()
        _LOGGER.debug("Connected to %s (%s)", self.info.id if self.info else "?", self.base_url)
        self._availability_changed()
        if self.sleeping_device:
            # Awake only for a moment: deliver what is waiting, then let it sleep
            self._wake_task = asyncio.get_running_loop().create_task(self._after_wake(None))

    async def _replace_connection(self, ws: AnyWebSocket, attached: bool) -> None:
        old = self._ws
        self._ws = ws
        self._attached = attached
        if old is not None and old is not ws and not old.closed:
            await old.close()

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
        self._set_entities(entities.get("entities", []))
        self.states = {(s["id"], s.get("channel")): s["value"] for s in states.get("states", [])}
        buffered, self._buffered = self._buffered, []
        for msg in buffered:
            self._handle_notification(msg)

    # ------------------------------------------------------------------
    # Connection opened by the device (hub, protocol section 13.2)
    # ------------------------------------------------------------------
    async def run_attached(self, ws: web.WebSocketResponse, wake: dict[str, Any]) -> None:
        """Serve a connection the device opened to the hub, until it closes.

        ``wake`` are the params of the device's NotifyWake (already read by the hub).
        """
        self._closing = False
        await self._replace_connection(ws, attached=True)
        if self._reconnect_task is not None:
            self._reconnect_task.cancel()
            self._reconnect_task = None
        self._new_connection()
        self._handle_wake(wake)
        self._wake_task = asyncio.get_running_loop().create_task(self._after_wake(wake))
        try:
            await self._read_loop(ws)
        finally:
            if self._wake_task is not None and not self._wake_task.done():
                self._wake_task.cancel()

    def _handle_wake(self, wake: dict[str, Any]) -> None:
        self._seen()
        if self.info is not None:
            sw_version = wake.get("sw_version")
            self.info = DeviceInfo.from_dict(
                {**self.info.to_dict(), "sleep": wake.get("sleep", self.info.sleep),
                 "entities_hash": self.info.entities_hash,
                 "sw_version": sw_version if isinstance(sw_version, str) and sw_version else self.info.sw_version}
            )
        for s in wake.get("states") or []:
            if isinstance(s, dict) and isinstance(s.get("value"), str):
                key = (s.get("id"), s.get("channel"))
                if self.states.get(key) != s["value"]:
                    self.states[key] = s["value"]
                    self._fire(self._state_cbs, key[0], key[1], s["value"])
        _LOGGER.debug("%s woke up (%s)", wake.get("id"), wake.get("reason"))
        self._availability_changed()

    async def _after_wake(self, wake: dict[str, Any] | None) -> None:
        """Reload changed entities, deliver queued commands, let a sleeping device sleep."""
        try:
            if wake is not None:
                known = self.info.entities_hash if self.info else None
                if wake.get("entities_hash") != known or not self.entities:
                    info = DeviceInfo.from_dict(await self.call(METHOD_GET_INFO))
                    entities = await self.call(METHOD_GET_ENTITIES)
                    changed = bool(self.entities) and known is not None
                    self.info = info
                    self._set_entities(entities.get("entities", []))
                    if changed:
                        self._fire(self._device_cbs)
            for (entity_id, channel), value in list(self._queued.items()):
                params: dict[str, Any] = {"id": entity_id, "value": value}
                if channel is not None:
                    params["channel"] = channel
                try:
                    await self.call(METHOD_COMMAND, params)
                except RpcError as err:
                    _LOGGER.warning("Queued command %s=%s rejected: %s", entity_id, value, err)
                self._queued.pop((entity_id, channel), None)
            # Firmware update and restart last; the update restarts the device itself
            order = {METHOD_SYS_UPDATE: 1, METHOD_SYS_REBOOT: 2}
            calls = sorted(self._queued_calls.items(), key=lambda c: order.get(c[0], 0))
            for method, params in calls:
                try:
                    await self.call(method, params)
                except RpcError as err:
                    _LOGGER.warning("Queued %s rejected: %s", method, err)
                    self._queued_calls.pop(method, None)
                    if method == METHOD_SYS_UPDATE:
                        self._set_update({"state": "failed", "progress": 0, "error": err.message})
                    continue
                self._queued_calls.pop(method, None)
                if method == METHOD_SYS_UPDATE:
                    self._queued_calls.pop(METHOD_SYS_REBOOT, None)
                    if self.update_progress is None or self.update_progress.get("state") == "queued":
                        self._set_update({"state": "downloading", "progress": 0})
                    return            # downloads and restarts: no Device.Sleep
                if method == METHOD_SYS_REBOOT:
                    return            # restarts: no Device.Sleep
            if self.sleeping_device and self.auto_sleep:
                await self.sleep()
        except WbSmarthomeError as err:
            _LOGGER.debug("Wake handling of %s stopped: %s", self.host, err)

    # ------------------------------------------------------------------
    # Messages
    # ------------------------------------------------------------------
    async def _read_loop(self, ws: AnyWebSocket) -> None:
        try:
            async for msg in ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                    except json.JSONDecodeError:
                        _LOGGER.warning("Invalid message from %s: %s", self.host, msg.data[:200])
                        continue
                    if isinstance(data, dict):
                        self._seen()
                        self._dispatch(data)
                elif msg.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSE):
                    break
        finally:
            self._on_closed(ws)

    def _on_closed(self, ws: AnyWebSocket) -> None:
        if ws is not self._ws:
            return
        self._ws = None
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(CannotConnect("connection closed"))
        self._pending.clear()
        if self._closing:
            return
        if self.sleeping_device:
            _LOGGER.debug("%s went to sleep", self.host)
        else:
            _LOGGER.info("Connection to %s lost", self.host)
        self._availability_changed()
        if not self._attached:
            self._schedule_reconnect()

    def _schedule_reconnect(self) -> None:
        # Sleeping devices are reached when they wake up (hub connection or wake_hint)
        if not self._reconnect or self._closing or self.sleeping_device:
            return
        if self._reconnect_task is None or self._reconnect_task.done():
            self._reconnect_task = asyncio.get_running_loop().create_task(self._reconnect_loop())

    async def _reconnect_loop(self) -> None:
        for attempt in itertools.count():
            delay = RECONNECT_DELAYS[min(attempt, len(RECONNECT_DELAYS) - 1)]
            await asyncio.sleep(delay)
            if self._closing or self.connected:
                return
            try:
                await self._open()
                return
            except InvalidAuth:
                _LOGGER.error("Reconnect to %s: token rejected, giving up", self.host)
                return
            except WbSmarthomeError as err:
                _LOGGER.debug("Reconnect to %s failed: %s", self.host, err)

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
        elif method == NOTIFY_WAKE and isinstance(params, dict):
            self._handle_wake(params)
        elif (isinstance(method, str) and "." in method and not method.startswith("Notify")
              and isinstance(params, dict)):
            self._fire(self._notification_cbs, method, params)
        elif method == NOTIFY_UPDATE and isinstance(params, dict) and isinstance(params.get("state"), str):
            progress = params.get("progress")
            update: dict[str, Any] = {
                "state": params["state"],
                "progress": progress if isinstance(progress, int) and not isinstance(progress, bool) else 0,
            }
            if isinstance(params.get("error"), str):
                update["error"] = params["error"]
            self._set_update(update)

    async def _resync(self) -> None:
        try:
            await self._sync()
        except WbSmarthomeError as err:
            _LOGGER.warning("Reloading %s failed: %s", self.host, err)
            return
        self._fire(self._device_cbs)

    # ------------------------------------------------------------------
    # Requests
    # ------------------------------------------------------------------
    async def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        """Send a request and wait for the result."""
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
        except (aiohttp.ClientError, ConnectionResetError, RuntimeError) as err:
            raise CannotConnect(str(err)) from err
        finally:
            self._pending.pop(req_id, None)

    async def command(
        self, entity_id: str, value: str | float | bool | dict[str, Any] | list[Any], channel: str | None = None
    ) -> bool:
        """Entity.Command. The new state arrives later as a notification.

        Returns True when the device accepted it, False when it was queued for a
        sleeping device (sent at its next wake-up; a newer value for the same
        entity and channel replaces it).
        """
        if not self.connected and self.sleeping_device:
            self._queued[(entity_id, channel)] = value
            _LOGGER.debug("%s sleeps, queued %s=%s", self.host, entity_id, value)
            return False
        params: dict[str, Any] = {"id": entity_id, "value": value}
        if channel is not None:
            params["channel"] = channel
        await self.call(METHOD_COMMAND, params)
        return True

    async def refresh(self) -> None:
        """Load info, entities and states again."""
        await self._sync()

    async def get_hub_config(self) -> dict[str, Any]:
        return await self.call(METHOD_HUB_GET_CONFIG)

    async def set_hub(
        self, server: str, token: str | None = None, enable: bool = True, authorization: str | None = None
    ) -> None:
        """Tell the device to connect to this hub (protocol section 13.2).

        ``token`` is sent in the header X-WB-Hub-Token, ``authorization`` (optional) as the
        Authorization header for hubs whose HTTP server requires one.
        """
        params: dict[str, Any] = {"server": server, "enable": enable}
        if token is not None:
            params["token"] = token
        if authorization is not None:
            params["authorization"] = authorization
        await self.call(METHOD_HUB_SET_CONFIG, params)

    async def stay_awake(self, seconds: int) -> int:
        result = await self.call(METHOD_STAY_AWAKE, {"seconds": seconds})
        return int(result.get("until", 0))

    def clear_queue(self) -> None:
        """Drop the commands and calls queued for a sleeping device."""
        self._queued.clear()
        self._queued_calls.clear()
        if self.update_progress is not None and self.update_progress.get("state") == "queued":
            self._set_update(None)

    async def update_firmware(
        self, url: str, sha256: str, size: int | None = None, version: str | None = None, force: bool = False
    ) -> bool:
        """Sys.Update: the device downloads the image from ``url`` and restarts (protocol section 14).

        Returns True when the device started the download (progress: :meth:`subscribe_update`),
        False when it was queued for the next wake-up of a sleeping device.
        """
        params: dict[str, Any] = {"url": url, "sha256": sha256}
        if size is not None:
            params["size"] = size
        if version is not None:
            params["version"] = version
        if force:
            params["force"] = True
        if not self.connected and self.sleeping_device:
            self.queue_call(METHOD_SYS_UPDATE, params)
            self._set_update({"state": "queued", "progress": 0})
            return False
        await self.call(METHOD_SYS_UPDATE, params)
        if self.update_progress is None or self.update_progress.get("state") not in ("downloading", "done"):
            self._set_update({"state": "downloading", "progress": 0})
        return True

    # Device administration (web UI methods, firmware with CONFIG_SH_LOCAL_API_WEBUI)
    async def get_status(self) -> dict[str, Any]:
        """Sys.GetStatus: uptime, heap, Wi-Fi, reset reason, firmware."""
        return await self.call(METHOD_SYS_STATUS)

    async def get_config(self) -> dict[str, Any]:
        """Sys.GetConfig: name, Wi-Fi, MQTT, API token state (no secrets)."""
        return await self.call(METHOD_SYS_GET_CONFIG)

    async def set_config(self, **sections: Any) -> dict[str, Any]:
        """Sys.SetConfig, e.g. ``set_config(name="Kitchen")``; needs a restart."""
        return await self.call(METHOD_SYS_SET_CONFIG, sections)

    async def reboot(self) -> None:
        await self.call(METHOD_SYS_REBOOT)

    # ------------------------------------------------------------------
    # Displays (Tegulo), see wb_smarthome.display
    # ------------------------------------------------------------------
    async def display_info(self) -> dict[str, Any] | None:
        """Display.GetInfo: kind, size, limits and layout_version; None for devices without a display."""
        try:
            return await self.call(METHOD_DISPLAY_GET_INFO)
        except RpcError as err:
            if err.code == ERR_METHOD_NOT_FOUND:
                return None
            raise

    async def get_display_layout(self) -> dict[str, Any]:
        """Display.GetLayout: the layout the device shows."""
        return (await self.call(METHOD_DISPLAY_GET_LAYOUT))["layout"]

    async def set_display_layout(self, layout: dict[str, Any]) -> None:
        """Display.SetLayout. Raises RpcError (ERR_INVALID_VALUE) with the reason when the device rejects it."""
        await self.call(METHOD_DISPLAY_SET_LAYOUT, {"layout": layout})

    async def set_display_values(self, values: list[dict[str, str]]) -> int:
        """Display.SetValues: [{"widget": id, "state": text, "unit"?: text, "icon"?: text}].
        Returns the number of values the device applied."""
        return int((await self.call(METHOD_DISPLAY_SET_VALUES, {"values": values})).get("applied", 0))

    async def factory_reset(self) -> None:
        await self.call(METHOD_SYS_FACTORY_RESET)

    async def sleep(self) -> None:
        """Device.Sleep: end the wake window. A connection opened by us is closed right away,
        because a device in deep sleep cannot close it (it would only time out)."""
        await self.call(METHOD_SLEEP)
        ws = self._ws
        if ws is not None and not self._attached:
            await ws.close()
