"""Regression tests for failure-handling bugs found in code review. One section per issue."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
from homeassistant.const import STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir

from custom_components.paxton10 import async_remove_config_entry_device
from custom_components.paxton10.api import (
    RECORD_SEPARATOR,
    PaxtonError,
    PaxtonSignInPaced,
    RemoteTransport,
)
from custom_components.paxton10.const import (
    DOMAIN,
    EVENT_PAXTON10,
    OPT_ALLOW_DOOR_CONTROL,
    OPT_FALLBACK,
    OPT_FALLBACK_TARGET,
    OPT_INCLUDE_USER_NAMES,
)
from custom_components.paxton10.diagnostics import async_get_config_entry_diagnostics
from custom_components.paxton10.logbook import async_describe_events
from custom_components.paxton10.source import SourceUpdate

from .conftest import SITE_ID, FakeServer, controller, eid, entity_id, event
from .test_api import FakeWS, fake_session
from .test_init import capture, coordinator, setup, source, state

DEVICES = "/api/v1/Devices/1/false?page=0&pageSize=100"


# Issue 1: a reader that dies must still fail pending calls and close the socket.


class RaisingWS(FakeWS):
    """Raises from receive inside `async for`, like aiohttp's ws_receive timeout."""

    async def __anext__(self) -> Any:
        msg = await self._queue.get()
        if isinstance(msg, BaseException):
            raise msg
        if msg is None:
            raise StopAsyncIteration
        return msg


async def test_issue1_reader_crash_fails_pending_and_closes_socket() -> None:
    ws = RaisingWS(reply=False)
    transport = RemoteTransport(fake_session(ws), "abc123")
    await transport.start()
    pending = asyncio.ensure_future(transport.send("GET", "/x", "tok", None, "application/json"))
    await asyncio.sleep(0)
    ws._queue.put_nowait(TimeoutError())
    # Fails at once, not after the 20 s send timeout.
    with pytest.raises(PaxtonError, match="closed"):
        await asyncio.wait_for(pending, timeout=1)
    assert ws.closed
    with pytest.raises(PaxtonError, match="not open"):
        await transport.send("GET", "/y", "tok", None, "application/json")
    await transport.close()


async def test_issue1_close_after_reader_died_still_cleans_up() -> None:
    ws = RaisingWS(reply=False)
    transport = RemoteTransport(fake_session(ws), "abc123")
    await transport.start()
    reader = transport._reader
    assert reader
    # Simulate a reader that ended with an exception before close() runs.
    reader.cancel()
    await asyncio.sleep(0)
    reader2: asyncio.Future[None] = asyncio.get_running_loop().create_future()
    reader2.set_exception(RuntimeError("boom"))
    transport._reader = reader2  # type: ignore[assignment]
    fut: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
    transport._pending["m"] = fut
    ws.closed = False
    await transport.close()
    assert ws.closed
    assert fut.done() and isinstance(fut.exception(), PaxtonError)


async def test_issue1_malformed_reply_is_ignored() -> None:
    ws = FakeWS(reply=False)
    transport = RemoteTransport(fake_session(ws), "abc123")
    await transport.start()
    bad = json.dumps({"type": 1, "target": "CloudApiResponse", "arguments": ["{not json"]})
    ws.push(aiohttp.WSMsgType.TEXT, bad + RECORD_SEPARATOR)
    await asyncio.sleep(0)
    assert transport._open and not ws.closed
    await transport.close()


async def test_issue1_server_close_fails_pending_before_close_handshake() -> None:
    done_at_close: list[bool] = []
    inner: asyncio.Future[Any]

    class SlowCloseWS(FakeWS):
        async def close(self) -> None:
            # By the time the close handshake starts, the waiting call has already failed.
            done_at_close.append(inner.done())
            await super().close()

    ws = SlowCloseWS(reply=False)
    transport = RemoteTransport(fake_session(ws), "abc123")
    await transport.start()
    pending = asyncio.ensure_future(transport.send("GET", "/x", "tok", None, "application/json"))
    await asyncio.sleep(0)
    inner = next(iter(transport._pending.values()))
    ws.push(aiohttp.WSMsgType.TEXT, json.dumps({"type": 7}) + RECORD_SEPARATOR)
    with pytest.raises(PaxtonError):
        await pending
    assert done_at_close[:1] == [True]
    await transport.close()


# Issue 2: one loop's success must not clear the other loop's failure.


async def test_issue2_event_poll_does_not_clear_device_failure(hass: HomeAssistant, server: FakeServer) -> None:
    entry = await setup(hass)
    server.status[DEVICES] = 500
    with pytest.raises(PaxtonError):
        await source(entry).poll_devices(full=True)
    assert source(entry)._callback
    await source(entry)._callback(SourceUpdate("devices", error=PaxtonError("HTTP 500")))
    await hass.async_block_till_done()
    assert state(hass, "binary_sensor", 4001, "connectivity") == STATE_UNAVAILABLE

    # Successful event polls, empty and not, leave the device failure in place.
    await source(entry).poll_events()
    server.events.append(event(101))
    await source(entry).poll_events()
    await hass.async_block_till_done()
    assert state(hass, "binary_sensor", 4001, "connectivity") == STATE_UNAVAILABLE
    assert not coordinator(entry).last_update_success

    # Only a successful device poll brings entities back.
    server.status.clear()
    await source(entry).poll_devices(full=True)
    await hass.async_block_till_done()
    assert state(hass, "binary_sensor", 4001, "connectivity") == STATE_ON


async def test_issue2_device_data_held_while_events_fail(hass: HomeAssistant, server: FakeServer) -> None:
    entry = await setup(hass)
    assert source(entry)._callback
    await source(entry)._callback(SourceUpdate("events", error=PaxtonError("event log down")))
    await hass.async_block_till_done()

    # A device poll succeeds and finds a controller offline, but the event read is still failing.
    server.controllers = [controller(4001, 2001, status=4)]
    await source(entry).poll_devices(full=True)
    await hass.async_block_till_done()
    assert state(hass, "binary_sensor", 4001, "connectivity") == STATE_UNAVAILABLE
    assert coordinator(entry).data.devices[4001].online is False

    # When the event read recovers, entities show the newest device data.
    await source(entry).poll_events()
    await hass.async_block_till_done()
    assert state(hass, "binary_sensor", 4001, "connectivity") == "off"


async def test_issue2_empty_event_page_does_not_republish(hass: HomeAssistant, server: FakeServer) -> None:
    entry = await setup(hass)
    coord = coordinator(entry)
    calls: list[Any] = []
    coord.async_set_updated_data = calls.append  # type: ignore[method-assign]
    await source(entry).poll_events()
    assert calls == []


# Issue 3: the hourly probe must not tear down a working fallback session.


async def test_issue3_probe_keeps_fallback_when_primary_down(hass: HomeAssistant, server: FakeServer) -> None:
    server.down.add("192.0.2.1")
    entry = await setup(hass, {OPT_FALLBACK: True, OPT_FALLBACK_TARGET: "abc123"})
    conn = coordinator(entry).conn
    fallback_client = conn._client
    assert conn.active_route == "remote"
    await coordinator(entry)._async_rediscover()
    assert conn._client is fallback_client and conn.active_route == "remote"
    assert coordinator(entry).last_update_success
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"using_fallback_route_{entry.entry_id}")


async def test_issue3_probe_swaps_only_after_sign_in(hass: HomeAssistant, server: FakeServer) -> None:
    server.down.add("192.0.2.1")
    entry = await setup(hass, {OPT_FALLBACK: True, OPT_FALLBACK_TARGET: "abc123"})
    conn = coordinator(entry).conn
    assert await conn.try_primary() is False
    server.down.clear()
    old = conn._client
    assert old
    old.close = AsyncMock(side_effect=RuntimeError)  # type: ignore[method-assign]
    assert await conn.try_primary() is True
    assert conn.active_route == "direct" and conn._client is not old
    assert await conn.try_primary() is False  # already on the primary


# Issue 4: a device that's removed and comes back gets its entities again.


async def test_issue4_device_that_returns_is_re_added(hass: HomeAssistant, server: FakeServer) -> None:
    entry = await setup(hass, {OPT_ALLOW_DOOR_CONTROL: True})
    gate = server.groups[3002]["Appliances"]
    server.groups[3002]["Appliances"] = []
    await coordinator(entry)._async_rediscover()
    await coordinator(entry)._async_rediscover()
    await hass.async_block_till_done()
    assert entity_id(hass, "button", 2002, "open") is None

    server.groups[3002]["Appliances"] = gate
    await coordinator(entry)._async_rediscover()
    await hass.async_block_till_done()
    assert entity_id(hass, "button", 2002, "open")
    assert entity_id(hass, "event", 2002, "door_event")


# Issue 5: unloading removes the fallback repair.


async def test_issue5_unload_deletes_fallback_issue(hass: HomeAssistant, server: FakeServer) -> None:
    server.down.add("192.0.2.1")
    entry = await setup(hass, {OPT_FALLBACK: True, OPT_FALLBACK_TARGET: "abc123"})
    issue_id = f"using_fallback_route_{entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


# Issue 6: serials don't leak through names in diagnostics or logs.


async def test_issue6_no_serial_in_names_diagnostics_or_log(
    hass: HomeAssistant, server: FakeServer, caplog: pytest.LogCaptureFixture
) -> None:
    server.controllers = [controller(4001, 2001), controller(1300, 9999)]  # 1300 drives no known door
    entry = await setup(hass)
    caplog.set_level(logging.INFO)
    assert coordinator(entry).data.devices[1300].name == "Controller 1300"
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert "C1300" not in str(diag) and "C4001" not in str(diag)

    server.controllers = [controller(4001, 2001)]
    await coordinator(entry)._async_rediscover()
    await coordinator(entry)._async_rediscover()
    assert f"{SITE_ID}_1300" in caplog.text
    assert "C1300" not in caplog.text


# Issue 7: a delivery failure doesn't lose events.


async def test_issue7_failed_delivery_is_retried(hass: HomeAssistant, server: FakeServer) -> None:
    entry = await setup(hass)
    src = source(entry)
    good = src._callback
    server.events.append(event(101))

    async def broken(update: Any) -> None:
        raise RuntimeError("listener failed")

    src._callback = broken
    with pytest.raises(RuntimeError):
        await src.poll_events()
    assert src.last_event_id == eid(100)

    fired = capture(hass)
    src._callback = good
    await src.poll_events()
    await hass.async_block_till_done()
    assert [e.data["event_id"] for e in fired] == [eid(101)]
    assert src.last_event_id == eid(101)


# Issue 8: the fallback target is stored trimmed, and dropped when the fallback is off.


@pytest.mark.parametrize(("fallback", "expected"), [(True, "abc123"), (False, None)])
async def test_issue8_fallback_target_trimmed(
    hass: HomeAssistant, server: FakeServer, fallback: bool, expected: str | None
) -> None:
    entry = await setup(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            OPT_ALLOW_DOOR_CONTROL: False,
            OPT_FALLBACK: fallback,
            OPT_FALLBACK_TARGET: " abc123 ",
            OPT_INCLUDE_USER_NAMES: False,
        },
    )
    await hass.async_block_till_done()
    assert entry.options.get(OPT_FALLBACK_TARGET) == expected


# Issue 9: the device registry follows firmware and name changes.


async def test_issue9_device_registry_follows_changes(hass: HomeAssistant, server: FakeServer) -> None:
    entry = await setup(hass)
    devices = dr.async_get(hass)
    server.controllers[0]["FirmwareVersion"] = "3.01.0"
    await source(entry).poll_devices(full=True)
    await hass.async_block_till_done()
    ctrl = devices.async_get_device_by_identifier((DOMAIN, f"{SITE_ID}_4001"), entry.entry_id)
    assert ctrl and ctrl.sw_version == "3.01.0"

    server.groups[3001]["Appliances"][0]["Name"] = "Main Front Door"
    await coordinator(entry)._async_rediscover()
    await hass.async_block_till_done()
    door = devices.async_get_device_by_identifier((DOMAIN, f"{SITE_ID}_2001"), entry.entry_id)
    assert door and door.name == "Main Front Door"
    ctrl = devices.async_get_device_by_identifier((DOMAIN, f"{SITE_ID}_4001"), entry.entry_id)
    assert ctrl and ctrl.name == "Main Front Door controller"


# Issue 10: live 4.11 event ids are 24-character strings that don't sort by time,
# and door events name the door in ApplianceData, not ApplianceIds.

LIVE_ROW: dict[str, Any] = {
    "EventId": "6703e1a85d1c2b0f4e9a7c31",
    "EventTime": "2026-10-07T17:28:24+01:00",
    "EventTypeId": 7,
    "CategoryId": 5,
    "ApplianceIds": [],
    "ApplianceData": {"ApplianceTypeId": 0, "ApplianceId": 2001, "Appliance": "Main Entrance", "ApplianceGroupId": 0},
    "UserData": {"UserId": 1015, "UserName": "Test Person", "UserGroup": "Installers"},
    "UserName": None,
    "TranslatableFields": {"Parameters": [{"Value": 545001, "Description": ""}], "InformationTranslationKey": 530006},
    "MyTimeZoneOffsetMins": 0,
    "DeviceSerialNumber": 0,
}


async def test_issue10_live_event_shape(hass: HomeAssistant, server: FakeServer) -> None:
    entry = await setup(hass)
    fired = capture(hass)
    # A new id that sorts before the existing ones is still new.
    server.events.append({**LIVE_ROW, "EventId": "0" * 24})
    await source(entry).poll_events()
    await hass.async_block_till_done()
    assert [(e.data["event_id"], e.data["event_type"], e.data["door_entity_id"]) for e in fired] == [
        ("0" * 24, "opened_by_software", 2001)
    ]
    assert "user_name" not in fired[0].data


async def test_web_app_event_types_and_reader(hass: HomeAssistant, server: FakeServer) -> None:
    """Live 4.11 shapes: an exit reader access, an intercom call, no answer, and release, and a denial."""
    entry = await setup(hass)
    fired = capture(hass)
    exit_reader = {"InformationTranslationKey": 530004, "Parameters": [{"Value": 541135, "Description": ""}]}
    release = {"InformationTranslationKey": 530058, "Parameters": [{"Value": 545000, "Description": "Reception"}]}
    server.events += [
        {**LIVE_ROW, "EventId": "a" * 24, "EventTypeId": 5, "CategoryId": 1, "TranslatableFields": exit_reader},
        {**LIVE_ROW, "EventId": "b" * 24, "EventTypeId": 145, "UserData": None},
        {**LIVE_ROW, "EventId": "c" * 24, "EventTypeId": 142, "UserData": None},
        {**LIVE_ROW, "EventId": "d" * 24, "EventTypeId": 140, "UserData": None, "TranslatableFields": release},
        {**LIVE_ROW, "EventId": "e" * 24, "EventTypeId": 1, "UserData": None},
    ]
    await source(entry).poll_events()
    await hass.async_block_till_done()
    assert {e.data["event_id"][0]: (e.data["event_type"], e.data["reader"]) for e in fired} == {
        "a": ("access_permitted", "exit"),
        "b": ("call_made", None),
        "c": ("call_not_answered", None),
        "d": ("intercom_unlocked", None),
        "e": ("unknown_credential", None),
    }


async def test_issue10_seen_ids_are_bounded(server: FakeServer, monkeypatch: pytest.MonkeyPatch) -> None:
    from collections import deque

    from custom_components.paxton10 import source as source_mod

    src = source_mod.PollingSource(AsyncMock(), MagicMock(summary={}), 30, 10, False)
    src._seen = deque(maxlen=2)
    for n in (1, 2, 2, 3):
        src._remember(eid(n))
    assert list(src._seen) == [eid(2), eid(3)]
    assert src._seen_set == {eid(2), eid(3)}


async def test_issue10_full_page_of_new_events_is_logged(
    hass: HomeAssistant, server: FakeServer, caplog: pytest.LogCaptureFixture
) -> None:
    entry = await setup(hass)
    server.events = [event(n) for n in range(500, 503)]
    with caplog.at_level(logging.DEBUG, logger="custom_components.paxton10.source"):
        await source(entry).poll_events()
    assert "may have been missed" in caplog.text


# Issue 11: doors hang off the controller that drives them.


async def test_issue11_door_via_controller(hass: HomeAssistant, server: FakeServer) -> None:
    entry = await setup(hass)
    devices = dr.async_get(hass)
    ctrl = devices.async_get_device_by_identifier((DOMAIN, f"{SITE_ID}_4001"), entry.entry_id)
    srv = devices.async_get_device_by_identifier((DOMAIN, SITE_ID), entry.entry_id)
    door = devices.async_get_device_by_identifier((DOMAIN, f"{SITE_ID}_2001"), entry.entry_id)
    assert ctrl and srv and door
    assert ctrl.via_device_id == srv.id
    assert door.via_device_id == ctrl.id
    # A door no controller drives stays under the server.
    other = devices.async_get_device_by_identifier((DOMAIN, f"{SITE_ID}_2002"), entry.entry_id)
    assert other and other.via_device_id == srv.id

    # Rewiring the door to no controller moves it back under the server on the next device poll.
    server.controllers[0]["Connectors"] = []
    await source(entry).poll_devices(full=True)
    await hass.async_block_till_done()
    door = devices.async_get_device_by_identifier((DOMAIN, f"{SITE_ID}_2001"), entry.entry_id)
    assert door and door.via_device_id == srv.id


async def test_intercom_events_name_the_called_user(hass: HomeAssistant, server: FakeServer) -> None:
    """Live 4.11 intercom shapes: the panel and the user are both Value 0 parameters, in template order."""
    entry = await setup(hass, {OPT_INCLUDE_USER_NAMES: True})
    fired = capture(hass)

    def tf(key: int, *params: tuple[str, int]) -> dict[str, Any]:
        return {"InformationTranslationKey": key, "Parameters": [{"Description": d, "Value": v} for d, v in params]}

    server.events += [
        {**LIVE_ROW, "EventId": "a" * 24, "EventTypeId": 140, "UserData": None,
         "TranslatableFields": tf(530058, ("Reception", 545000), ("Alex Smith", 0))},
        {**LIVE_ROW, "EventId": "b" * 24, "EventTypeId": 142, "UserData": None,
         "TranslatableFields": tf(530060, ("Alex Smith", 0), ("7000001", 0))},
        {**LIVE_ROW, "EventId": "c" * 24, "EventTypeId": 145, "UserData": None,
         "TranslatableFields": tf(530083, ("7000001", 0), ("Alex Smith", 0))},
        # A template we don't know, or a short parameter list, names nobody.
        {**LIVE_ROW, "EventId": "d" * 24, "EventTypeId": 145, "UserData": None,
         "TranslatableFields": tf(530083, ("7000001", 0))},
        {**LIVE_ROW, "EventId": "e" * 24, "EventTypeId": 141, "UserData": None,
         "TranslatableFields": tf(539999, ("Alex Smith", 0))},
    ]
    await source(entry).poll_events()
    await hass.async_block_till_done()
    assert {e.data["event_id"][0]: (e.data["event_type"], e.data["user_name"]) for e in fired} == {
        "a": ("intercom_unlocked", "Alex Smith"),
        "b": ("call_not_answered", "Alex Smith"),
        "c": ("call_made", "Alex Smith"),
        "d": ("call_made", None),
        "e": ("intercom_not_unlocked", None),  # 141 is mapped; its name template isn't known yet
    }

    describers: dict[tuple[str, str], Any] = {}
    async_describe_events(hass, lambda domain, event_type, fn: describers.__setitem__((domain, event_type), fn))
    describe = describers[(DOMAIN, EVENT_PAXTON10)]
    assert [describe(e)["message"] for e in fired[:3]] == [
        "logged intercom unlocked by Alex Smith",
        "logged call not answered by Alex Smith",
        "logged call made to Alex Smith",
    ]


async def test_operator_sign_ins_are_named(hass: HomeAssistant, server: FakeServer) -> None:
    """Paxton logs each software sign-in (700), sign-out (701), and remote sign-in (708). No door is involved."""
    fired = capture(hass)
    entry = await setup(hass, {OPT_INCLUDE_USER_NAMES: True})
    sign_in = {"FirstName": "Alex", "Surname": "Smith"}
    server.events += [
        event(101, 700, door=None, user=sign_in),
        event(102, 701, door=None, user=sign_in),
        event(103, 708, door=None, user=sign_in),
    ]
    await source(entry).poll_events()
    await hass.async_block_till_done()
    assert [(e.data["event_type"], e.data["entity_id"]) for e in fired] == [
        ("operator_logged_on", None),
        ("operator_logged_off", None),
        ("operator_logged_on_remotely", None),
    ]
    describers: dict[tuple[str, str], Any] = {}
    async_describe_events(hass, lambda domain, event_type, fn: describers.__setitem__((domain, event_type), fn))
    describe = describers[(DOMAIN, EVENT_PAXTON10)]
    assert [(describe(e)["name"], describe(e)["message"]) for e in fired] == [
        ("Paxton10", "logged a sign-in by Alex Smith"),
        ("Paxton10", "logged a sign-out by Alex Smith"),
        ("Paxton10", "logged a remote sign-in by Alex Smith"),
    ]


async def test_intercom_user_only_when_allowed(hass: HomeAssistant, server: FakeServer) -> None:
    entry = await setup(hass)
    fired = capture(hass)
    server.events.append({
        **LIVE_ROW, "EventId": "a" * 24, "EventTypeId": 145, "UserData": None,
        "TranslatableFields": {"InformationTranslationKey": 530083,
                               "Parameters": [{"Description": "7000001", "Value": 0}, {"Description": "Alex Smith", "Value": 0}]},
    })
    await source(entry).poll_events()
    await hass.async_block_till_done()
    assert "user_name" not in fired[0].data


async def test_issue3_call_in_flight_survives_the_switch_back(hass: HomeAssistant, server: FakeServer) -> None:
    """Review (v0.7.2): a call in flight when try_primary swapped the client failed, and was reported."""
    server.down.add("192.0.2.1")
    entry = await setup(hass, {OPT_FALLBACK: True, OPT_FALLBACK_TARGET: "abc123"})
    conn = coordinator(entry).conn
    old = conn._client
    assert old and conn.active_route == "remote"

    async def swap_then_fail(path: str) -> Any:
        server.down.clear()
        assert await conn.try_primary()
        raise PaxtonError("remote connection closed")

    old.get = swap_then_fail  # type: ignore[method-assign]
    # The call is made again on the new client instead of failing.
    assert await conn.get("/api/v1/System/Software/Version") == "4.11.9753.20528"
    assert conn.active_route == "direct"
    # A failure with no swap still drops the client and raises, as before.
    assert conn._client
    conn._client.get = AsyncMock(side_effect=PaxtonError("down"))  # type: ignore[method-assign]
    with pytest.raises(PaxtonError, match="down"):
        await conn.get("/api/v1/System/Software/Version")
    assert conn._client is None


# Review (v0.7.15): privacy, write safety, and lifecycle fixes.


async def test_review_diagnostics_redact_site_and_server_names(hass: HomeAssistant, server: FakeServer) -> None:
    entry = await setup(hass)
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["server"]["system_name"] == "**REDACTED**"
    assert diag["server"]["server_name"] == "**REDACTED**"
    text = json.dumps(diag, default=str)
    assert "Test Site" not in text and "PAXTON10-TEST" not in text


def test_review_scrub_keeps_remote_id_and_queries_out_of_errors() -> None:
    from custom_components.paxton10.api import scrub

    text = scrub("InvalidURL: https://negotiate.p10remote.com/api/negotiateclient?remoteId=abc123 for abc123", "abc123")
    assert "abc123" not in text and "remoteId" not in text
    assert text == "InvalidURL: https://negotiate.p10remote.com/api/negotiateclient?<query> for <remote id>"


async def test_review_remote_connect_error_hides_the_remote_id() -> None:
    from custom_components.paxton10.api import RemoteTransport

    session = fake_session(FakeWS())
    session.get = MagicMock(
        side_effect=aiohttp.InvalidURL("https://negotiate.p10remote.com/api/negotiateclient?remoteId=abc123")
    )
    with pytest.raises(PaxtonError) as err:
        await RemoteTransport(session, "abc123").start()
    assert "abc123" not in str(err.value) and "InvalidURL" in str(err.value)


async def test_review_failed_send_leaves_no_future_behind() -> None:
    from custom_components.paxton10.api import RemoteTransport

    ws = FakeWS()
    transport = RemoteTransport(fake_session(ws), "abc123")
    await transport.start()
    ws.send_str = AsyncMock(side_effect=ConnectionResetError("reset"))  # type: ignore[method-assign]
    with pytest.raises(PaxtonError, match="ConnectionResetError"):
        await transport.send("GET", "/api/v1/System/Software/Version", "tok", None, "application/json")
    assert transport._pending == {}
    with pytest.raises(PaxtonError, match="ConnectionResetError"):
        await transport.hub_invoke("SubscribeToEvents", [], "tok")
    assert transport._hub_calls == {}
    await transport.close()


async def test_review_a_write_is_never_sent_twice_after_a_switch(hass: HomeAssistant, server: FakeServer) -> None:
    """A release with no reply isn't repeated on the new route: the site may already have opened the door."""
    from custom_components.paxton10.const import (
        OPT_ALLOW_DOOR_CONTROL,
        OPT_FALLBACK,
        OPT_FALLBACK_TARGET,
    )

    server.down.add("192.0.2.1")
    entry = await setup(hass, {OPT_ALLOW_DOOR_CONTROL: True, OPT_FALLBACK: True, OPT_FALLBACK_TARGET: "abc123"})
    conn = coordinator(entry).conn
    old = conn._client
    assert old and conn.active_route == "remote"

    async def swap_then_fail(path: str, data: Any) -> Any:
        server.down.clear()
        assert await conn.try_primary()
        raise PaxtonError("no reply from the site within 20 s")

    old.post = swap_then_fail  # type: ignore[method-assign]
    release = "/api/v2/System/ActivateAppliances"
    with pytest.raises(PaxtonError, match="no reply"):
        await conn.post(release, {"Appliances": [2001]})
    assert conn.active_route == "direct"
    assert server.sent("POST", release) == []


async def test_review_closed_connection_never_signs_in_again(
    hass: HomeAssistant, server: FakeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    from custom_components.paxton10 import connection as connection_mod
    from custom_components.paxton10.const import OPT_FALLBACK, OPT_FALLBACK_TARGET

    server.down.add("192.0.2.1")
    entry = await setup(hass, {OPT_FALLBACK: True, OPT_FALLBACK_TARGET: "abc123"})
    conn = coordinator(entry).conn

    # The hourly probe signs in on the primary while the entry unloads: the probe is closed, not kept.
    server.down.clear()
    real_create = connection_mod.create_client
    closed: list[Any] = []

    def create(*args: Any, **kwargs: Any) -> Any:
        client = real_create(*args, **kwargs)
        sign_in, close = client.sign_in_with_hash, client.close

        async def sign_in_then_unload(*a: Any) -> None:
            await sign_in(*a)
            await conn.close()

        async def record_close() -> None:
            closed.append(client)
            await close()

        client.sign_in_with_hash = sign_in_then_unload
        client.close = record_close
        return client

    monkeypatch.setattr(connection_mod, "create_client", create)
    assert await conn.try_primary() is False
    assert closed and conn._client is None and conn.active_route is None
    # A call that arrives after the unload doesn't sign in again.
    with pytest.raises(PaxtonError, match="connection closed"):
        await conn.get("/api/v1/System/Software/Version")
    assert conn._client is None
    assert await conn.try_primary() is False


async def test_review_forbidden_event_log_clears_an_earlier_failure(hass: HomeAssistant, server: FakeServer) -> None:
    from custom_components.paxton10.source import KIND_EVENTS

    entry = await setup(hass)
    coord = coordinator(entry)
    await coord._async_handle_update(SourceUpdate(KIND_EVENTS, error=PaxtonError("HTTP 502")))
    assert not coord.last_update_success
    server.status["/api/v2/Events/?page=0&pageSize=50"] = 403
    await source(entry).poll_events()
    await hass.async_block_till_done()
    assert source(entry).events_forbidden
    assert coord.last_update_success


async def test_review_recovery_is_logged_once(
    hass: HomeAssistant, server: FakeServer, caplog: pytest.LogCaptureFixture
) -> None:
    from custom_components.paxton10.source import KIND_EVENTS, KIND_STATUS

    entry = await setup(hass)
    coord = coordinator(entry)
    caplog.set_level(logging.INFO, logger="custom_components.paxton10")
    await coord._async_handle_update(SourceUpdate(KIND_EVENTS, error=PaxtonError("HTTP 502")))
    await coord._async_handle_update(SourceUpdate(KIND_STATUS, error=PaxtonError("HTTP 502")))
    await coord._async_handle_update(SourceUpdate(KIND_EVENTS))
    assert "responding again" not in caplog.text  # the status read still fails
    await coord._async_handle_update(SourceUpdate(KIND_STATUS, summary=coord.data.summary))
    await coord._async_handle_update(SourceUpdate(KIND_STATUS, summary=coord.data.summary))
    assert caplog.text.count("Paxton10 is responding again") == 1
    assert coord.last_update_success


# Paxton10 4.12 upgrade (2026-11-03): while the server started, sign-in answered
# HTTP 400 {"error": "AuthenticationFailed"}, and the integration took it for a wrong password.


async def test_upgrade_generic_sign_in_refusal_is_retried(
    hass: HomeAssistant, server: FakeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    from custom_components.paxton10 import connection as connection_mod
    from custom_components.paxton10.api import PaxtonAuthError, PaxtonSignInRejected

    clock = [1000.0]
    monkeypatch.setattr(connection_mod, "_monotonic", lambda: clock[0])
    entry = await setup(hass)
    conn = coordinator(entry).conn
    await conn._drop()  # as after a dropped connection: the next call signs in
    server.token_error = "AuthenticationFailed"

    with pytest.raises(PaxtonSignInRejected, match=r"rejected the sign-in \(AuthenticationFailed\)") as err:
        await conn.get("/api/v1/System/Software/Version")
    assert not isinstance(err.value, PaxtonAuthError)
    await hass.async_block_till_done()
    assert hass.config_entries.flow.async_progress() == []

    # The server finishes starting: the next try after the wait signs in, and nothing asked for a password.
    server.token_error = None
    clock[0] += 10
    assert await conn.get("/api/v1/System/Software/Version") == "4.11.9753.20528"
    assert conn._rejected_since is None and conn._sign_in_delay == 0


async def test_generic_refusal_that_lasts_15_minutes_starts_reauth(
    hass: HomeAssistant, server: FakeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    from custom_components.paxton10 import connection as connection_mod
    from custom_components.paxton10.api import PaxtonAuthError, PaxtonSignInRejected

    clock = [1000.0]
    monkeypatch.setattr(connection_mod, "_monotonic", lambda: clock[0])
    entry = await setup(hass)
    conn = coordinator(entry).conn
    await conn._drop()
    server.token_error = "AuthenticationFailed"

    tried_at, delays = [], []
    for _ in range(7):
        tried_at.append(clock[0] - 1000)
        with pytest.raises(PaxtonSignInRejected):
            await conn.get("/x")
        delays.append(conn._sign_in_delay)
        clock[0] += conn._sign_in_delay
    # The wait doubles from 10 s and stops at 5 minutes, so 7 tries fit in the first 15 minutes.
    assert delays == [10, 20, 40, 80, 160, 300, 300]
    assert tried_at == [0, 10, 30, 70, 150, 310, 610]
    # The next try, at 910 s, is past 15 minutes of refusals: now it asks for the password.
    with pytest.raises(PaxtonAuthError, match="for 15 minutes"):
        await conn.get("/x")
    await hass.async_block_till_done()


async def test_invalid_credentials_still_start_reauth_at_once(hass: HomeAssistant, server: FakeServer) -> None:
    from custom_components.paxton10.api import PaxtonAuthError

    entry = await setup(hass)
    conn = coordinator(entry).conn
    await conn._drop()
    server.token_error = "AuthenticationFailedInvalidCredentials"
    with pytest.raises(PaxtonAuthError, match="AuthenticationFailedInvalidCredentials"):
        await conn.get("/x")


async def test_sign_in_backoff_paces_every_loop(
    hass: HomeAssistant, server: FakeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """During an outage, calls between sign-in attempts fail at once and send nothing."""
    from custom_components.paxton10 import connection as connection_mod

    clock = [1000.0]
    monkeypatch.setattr(connection_mod, "_monotonic", lambda: clock[0])
    entry = await setup(hass)
    conn = coordinator(entry).conn
    await conn._drop()
    server.status["/token"] = 502
    with pytest.raises(PaxtonError, match="HTTP 502"):
        await conn.get("/x")
    sent = len(server.sent("POST", "/token"))
    for _ in range(5):
        clock[0] += 1
        with pytest.raises(PaxtonError, match="next try in"):
            await conn.get("/x")
    assert len(server.sent("POST", "/token")) == sent


async def test_paced_sign_in_does_not_grow_the_poll_backoff(
    hass: HomeAssistant, server: FakeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """11 Dec 2026: a call refused locally by sign-in pacing sent nothing, but doubled the device
    poll's wait as if the server had failed again, so entities came back 2 minutes late."""
    from custom_components.paxton10 import source as source_mod

    entry = await setup(hass)
    src = source(entry)
    await src.async_stop()
    delays: list[float] = []
    calls = {"n": 0}

    async def fake_sleep(delay: float) -> None:
        delays.append(delay)
        if len(delays) > 4:
            raise asyncio.CancelledError

    async def outage() -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            raise PaxtonError("GET /api/v1/System/Summary: no reply within 20 s")
        if calls["n"] in (2, 3):
            raise PaxtonSignInPaced("sign-in failed; next try in 8 s")

    received: list[Any] = []

    async def cb(update: Any) -> None:
        received.append(update)

    src._callback = cb
    monkeypatch.setattr(source_mod, "_sleep", fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        await src._run(outage, 30, "devices")
    # One real failure doubles the wait once; the paced refusals keep it there.
    assert delays == [30, 60, 60, 60, 30]
    # Entities stay unavailable while refused: each refusal is still reported.
    assert len(received) == 3


async def test_sign_in_wakes_the_failing_device_poll(hass: HomeAssistant, server: FakeServer) -> None:
    """11 Dec 2026: the network was back at about 22:43:10, but the device poll slept out its
    120 s backoff, so entities stayed unavailable until 22:45:26. The first sign-in that works
    again must wake it."""
    entry = await setup(hass)
    src = source(entry)
    conn = coordinator(entry).conn
    src._device_wake.clear()

    # A sign-in while the device poll is healthy (token renewal) leaves it on its schedule.
    await conn._drop()
    await conn.get("/api/v1/System/Summary")
    assert not src._device_wake.is_set()

    # A sign-in while it's failing wakes it now.
    src._failing_kinds.add("devices")
    await conn._drop()
    await conn.get("/api/v1/System/Summary")
    assert src._device_wake.is_set()

    # Once stopped, the source no longer hears about sign-ins.
    await src.async_stop()
    src._device_wake.clear()
    await conn._drop()
    await conn.get("/api/v1/System/Summary")
    assert not src._device_wake.is_set()


async def test_sign_in_failures_warn_once_per_outage(
    hass: HomeAssistant, server: FakeServer, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A 3-minute server restart logged a warning for every sign-in attempt. Warn on the first,
    and again only when the reason changes (refused, then 502, says the server is starting)."""
    from custom_components.paxton10 import connection as connection_mod

    clock = [1000.0]
    monkeypatch.setattr(connection_mod, "_monotonic", lambda: clock[0])
    entry = await setup(hass)
    conn = coordinator(entry).conn

    def warnings() -> list[str]:
        return [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING and "sign-in" in r.getMessage()]

    async def attempt() -> None:
        clock[0] += 400  # past any sign-in backoff
        await conn._drop()
        try:
            await conn.get("/api/v1/System/Summary")
        except PaxtonError:
            pass

    server.status["/token"] = 502
    for _ in range(3):
        await attempt()
    assert len(warnings()) == 1
    server.status["/token"] = 503  # a new reason is worth a line
    await attempt()
    await attempt()
    assert len(warnings()) == 2
    del server.status["/token"]
    await attempt()  # signed in: the outage is over
    server.status["/token"] = 502
    await attempt()  # the next outage warns again
    assert len(warnings()) == 3


# Review (v0.7.20): an incomplete reply mustn't remove doors, along with the user's changes to them.


def has_device(hass: HomeAssistant, entry: Any, paxton_id: int) -> bool:
    ident = (DOMAIN, f"{SITE_ID}_{paxton_id}")
    return dr.async_get(hass).async_get_device_by_identifier(ident, entry.entry_id) is not None


async def test_empty_door_list_never_removes_doors(hass: HomeAssistant, server: FakeServer) -> None:
    entry = await setup(hass)
    server.groups = {}
    for _ in range(3):
        await coordinator(entry)._async_rediscover()
        await hass.async_block_till_done()
    assert has_device(hass, entry, 2001) and has_device(hass, entry, 2002)
    assert state(hass, "binary_sensor", 2001, "lock") == "off"  # still available, and still polled


async def test_door_back_after_one_miss_starts_afresh(hass: HomeAssistant, server: FakeServer) -> None:
    entry = await setup(hass)
    gate = server.groups[3002]["Appliances"]
    for appliances in ([], gate, []):
        server.groups[3002]["Appliances"] = appliances
        await coordinator(entry)._async_rediscover()
        await hass.async_block_till_done()
        assert has_device(hass, entry, 2002)
    await coordinator(entry)._async_rediscover()
    assert not has_device(hass, entry, 2002)


async def test_incomplete_reply_at_startup_keeps_devices(hass: HomeAssistant, server: FakeServer) -> None:
    entry = await setup(hass)
    gate = server.groups[3002]["Appliances"]
    server.groups[3002]["Appliances"] = []
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert has_device(hass, entry, 2002)

    # The gate is back at the next check, and so are its entities.
    server.groups[3002]["Appliances"] = gate
    await coordinator(entry)._async_rediscover()
    await hass.async_block_till_done()
    assert has_device(hass, entry, 2002)
    assert state(hass, "binary_sensor", 2002, "lock") == STATE_ON


async def test_door_removed_while_stopped_goes_at_the_next_check(hass: HomeAssistant, server: FakeServer) -> None:
    entry = await setup(hass)
    server.groups[3002]["Appliances"] = []
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await coordinator(entry)._async_rediscover()
    assert not has_device(hass, entry, 2002)


async def test_empty_door_list_at_startup_is_not_a_miss(hass: HomeAssistant, server: FakeServer) -> None:
    entry = await setup(hass)
    groups, gate = server.groups, server.groups[3002]["Appliances"]
    server.groups = {}
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    server.groups = groups
    server.groups[3002]["Appliances"] = []
    await coordinator(entry)._async_rediscover()
    assert has_device(hass, entry, 2002)  # the first read that says anything about it
    server.groups[3002]["Appliances"] = gate


async def test_empty_controller_list_never_removes_controllers(hass: HomeAssistant, server: FakeServer) -> None:
    entry = await setup(hass)
    server.controllers = []
    for _ in range(3):
        await coordinator(entry)._async_rediscover()
    assert has_device(hass, entry, 4001) and has_device(hass, entry, 4002)


async def test_kept_door_can_be_deleted_and_comes_back(hass: HomeAssistant, server: FakeServer) -> None:
    entry = await setup(hass)
    registry = dr.async_get(hass)
    gate = registry.async_get_device_by_identifier((DOMAIN, f"{SITE_ID}_2002"), entry.entry_id)
    assert gate and not await async_remove_config_entry_device(hass, entry, gate)
    groups = server.groups
    server.groups = {}
    await coordinator(entry)._async_rediscover()
    assert await async_remove_config_entry_device(hass, entry, gate)
    registry.async_remove_device(gate.id)
    await hass.async_block_till_done()
    await coordinator(entry)._async_rediscover()
    await hass.async_block_till_done()
    assert not has_device(hass, entry, 2002) and has_device(hass, entry, 2001)

    server.groups = groups
    await coordinator(entry)._async_rediscover()
    await hass.async_block_till_done()
    assert state(hass, "binary_sensor", 2002, "lock") == STATE_ON
