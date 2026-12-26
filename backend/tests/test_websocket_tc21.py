"""Part D & E WebSocket tests: real-time seat_update broadcast, version gap tracking, and RBAC."""

from __future__ import annotations

import pytest
from channels.testing import WebsocketCommunicator

from config.asgi import application
from ticketing.authentication import issue_ws_token
from ticketing.services.realtime import broadcast_seat_update


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_tc21_seat_map_ws_receives_connected_and_delta_updates(concert_event, customer):
    ws_token = issue_ws_token(customer.id)
    comm = WebsocketCommunicator(application, f"/ws/events/{concert_event.id}/seats/?token={ws_token}")
    connected, _ = await comm.connect()
    assert connected is True

    init_msg = await comm.receive_json_from(timeout=5)
    assert init_msg["type"] == "connected"
    assert init_msg["event_id"] == concert_event.id
    assert isinstance(init_msg["version"], int)

    # Simulate a seat state change broadcast (<1s)
    from asgiref.sync import sync_to_async

    await sync_to_async(broadcast_seat_update)(
        concert_event.id,
        init_msg["version"] + 1,
        [{"seat_id": 101, "label": "C-1", "state": "held", "expires_at": None, "holder_id": customer.id}],
        "hold_created",
    )
    delta = await comm.receive_json_from(timeout=2)
    assert delta["type"] == "seat_update"
    assert delta["version"] == init_msg["version"] + 1
    assert delta["seats"][0]["label"] == "C-1"
    assert delta["seats"][0]["state"] == "held"
    assert delta["seats"][0]["is_mine"] is True

    await comm.disconnect()


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_organizer_ws_enforces_server_side_rbac(concert_event, customer, organizer, other_organizer):
    # Unauthenticated -> rejected (4401)
    anon = WebsocketCommunicator(application, f"/ws/organizer/events/{concert_event.id}/")
    connected, close_code = await anon.connect()
    assert connected is False
    assert close_code == 4401

    # Customer -> rejected (4403)
    c_tok = issue_ws_token(customer.id)
    cust_comm = WebsocketCommunicator(application, f"/ws/organizer/events/{concert_event.id}/?token={c_tok}")
    connected, close_code = await cust_comm.connect()
    assert connected is False
    assert close_code == 4403

    # Other organizer -> rejected (4403)
    o2_tok = issue_ws_token(other_organizer.id)
    other_comm = WebsocketCommunicator(application, f"/ws/organizer/events/{concert_event.id}/?token={o2_tok}")
    connected, close_code = await other_comm.connect()
    assert connected is False
    assert close_code == 4403

    # Owning organizer -> allowed!
    org_tok = issue_ws_token(organizer.id)
    org_comm = WebsocketCommunicator(application, f"/ws/organizer/events/{concert_event.id}/?token={org_tok}")
    connected, _ = await org_comm.connect()
    assert connected is True
    hello = await org_comm.receive_json_from(timeout=5)
    assert hello["type"] == "connected"
    await org_comm.disconnect()
