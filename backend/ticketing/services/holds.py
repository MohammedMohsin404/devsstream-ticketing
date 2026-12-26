"""Atomic seat holds, lonely-seat validation, idempotency, and immediate expiry (Part A).

Concurrency strategy (C1, TC-05, TC-06, TC-07):
- Inside `transaction.atomic()`, we lock the affected `Row` records using
  `select_for_update()` ordered deterministically by `Row.id` ASC.
  Locking full rows (rather than only requested seats) guarantees:
    1) Zero lonely-seat races (C1 / TC-06: [E-1, E-2] vs [E-4, E-5] serialize on Row E).
    2) Zero deadlocks on reverse-order requests (TC-07: [C-1, C-2, C-3] vs [C-3, C-2, C-1]).
- We also increment `Event.seat_state_version` safely using an atomic UPDATE or row lock
  so WebSocket subscribers detect missed messages cleanly (D6).
- Expired holds (`expires_at <= get_now()`) are treated as immediately available without
  waiting for any background cleanup worker (TC-14).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import F

from common.clock import get_now
from pricing.engine import price_booking
from ticketing.models import (
    BookingSeat,
    Event,
    Hold,
    HoldSeat,
    IdempotencyKey,
    Row,
    Seat,
)
from ticketing.services.pricing_loader import (
    build_fee_config,
    build_seat_inputs,
    load_coupon_rule,
    load_promotion_rules,
)
from ticketing.services.realtime import broadcast_seat_update


class HoldError(Exception):
    """Structured domain error returned by POST /holds."""

    def __init__(
        self,
        status_code: int,
        message: str,
        *,
        violations: list[dict[str, Any]] | None = None,
        taken_seats: list[str] | None = None,
        taken_seat_ids: list[int] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.violations = violations or []
        self.taken_seats = taken_seats or []
        self.taken_seat_ids = taken_seat_ids or []

    def to_response_body(self) -> dict[str, Any]:
        body: dict[str, Any] = {"error": self.message}
        if self.violations:
            body["violations"] = self.violations
        if self.taken_seats:
            body["taken_seats"] = self.taken_seats
        if self.taken_seat_ids:
            body["taken_seat_ids"] = self.taken_seat_ids
        return body


@dataclass(frozen=True)
class HoldResult:
    status_code: int
    body: dict[str, Any]
    replayed: bool = False


def _hash_request(event_id: int, seat_identifiers: list[str], coupon_code: str | None) -> str:
    canonical = json.dumps(
        {
            "event_id": event_id,
            "seats": sorted(str(s) for s in seat_identifiers),
            "coupon": (coupon_code or "").strip().upper(),
        },
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def find_lonely_seat_violations(
    row_seats: list[Seat],
    pre_occupied_seat_ids: set[int],
    selected_seat_ids: set[int],
) -> list[dict[str, Any]]:
    """Detect any NEW lonely seat created by `selected_seat_ids` in a single contiguous row.

    A seat is lonely iff it is unoccupied AND both its left and right neighbors are
    either occupied or a row wall (start/end of row).
    Pre-existing lonely seats (already lonely under `pre_occupied_seat_ids` alone)
    do NOT trigger a violation (TC-04).
    """
    n = len(row_seats)
    if n == 0:
        return []

    def is_lonely(index: int, occupied: set[int]) -> bool:
        seat_id = row_seats[index].id
        if seat_id in occupied:
            return False
        left_blocked = (index == 0) or (row_seats[index - 1].id in occupied)
        right_blocked = (index == n - 1) or (row_seats[index + 1].id in occupied)
        return left_blocked and right_blocked

    post_occupied = pre_occupied_seat_ids | selected_seat_ids
    violations: list[dict[str, Any]] = []

    for idx, seat in enumerate(row_seats):
        if seat.id in post_occupied:
            continue
        was_lonely_before = is_lonely(idx, pre_occupied_seat_ids)
        is_lonely_after = is_lonely(idx, post_occupied)
        if is_lonely_after and not was_lonely_before:
            violations.append(
                {
                    "rule_id": "NO_LONELY_SEAT",
                    "seat": seat.label,
                    "message": (
                        f"Selecting these seats leaves seat {seat.label} isolated by itself. "
                        "Please adjust your selection so no single empty seat is left between occupied seats or walls."
                    ),
                }
            )
    return violations


def serialize_quote(quote) -> dict[str, Any]:
    return {
        "gross_poisha": quote.gross_poisha,
        "early_bird_poisha": quote.early_bird_poisha,
        "subtotal_poisha": quote.subtotal_poisha,
        "discount_poisha": quote.discount_poisha,
        "discount_source": quote.discount_source,
        "discount_source_type": quote.discount_source_type,
        "after_discount_poisha": quote.after_discount_poisha,
        "service_fee_poisha": quote.service_fee_poisha,
        "vat_poisha": quote.vat_poisha,
        "payable_raw_poisha": quote.payable_raw_poisha,
        "payable_poisha": quote.payable_poisha,
        "payable_bdt": quote.payable_bdt,
        "applied_coupon_code": quote.applied_coupon_code,
        "coupon_rejected_reason": quote.coupon_rejected_reason,
        "seats": [
            {
                "seat_id": sb.seat_id,
                "label": sb.seat_label,
                "section_code": sb.section_code,
                "row_code": sb.row_code,
                "seat_number": sb.seat_number,
                "base_price_poisha": sb.base_price_poisha,
                "early_bird_discount_poisha": sb.early_bird_discount_poisha,
                "post_early_bird_poisha": sb.post_early_bird_poisha,
                "allocated_booking_discount_poisha": sb.allocated_booking_discount_poisha,
                "net_price_poisha": sb.net_price_poisha,
            }
            for sb in quote.seat_breakdowns
        ],
    }


def _resolve_requested_seats(event: Event, raw_seats: list[Any]) -> tuple[list[Seat], list[dict[str, Any]]]:
    """Resolve seat IDs (int) or seat labels (str like 'C-1') belonging strictly to this event."""
    int_ids: list[int] = []
    labels: list[str] = []
    for item in raw_seats:
        if isinstance(item, int) and not isinstance(item, bool):
            int_ids.append(item)
        elif isinstance(item, str):
            stripped = item.strip()
            if stripped.isdigit():
                int_ids.append(int(stripped))
            elif stripped:
                labels.append(stripped.upper())

    found_by_id: dict[int, Seat] = {}
    found_by_label: dict[str, Seat] = {}

    if int_ids:
        qs = Seat.objects.select_related("row", "section").filter(id__in=int_ids)
        for s in qs:
            found_by_id[s.id] = s
    if labels:
        qs = Seat.objects.select_related("row", "section").filter(event=event, label__in=labels)
        for s in qs:
            found_by_label[s.label.upper()] = s

    resolved: dict[int, Seat] = {}
    violations: list[dict[str, Any]] = []

    for item in raw_seats:
        seat = None
        display = str(item)
        if isinstance(item, int) and not isinstance(item, bool):
            seat = found_by_id.get(item)
        elif isinstance(item, str):
            stripped = item.strip()
            if stripped.isdigit():
                seat = found_by_id.get(int(stripped))
            else:
                seat = found_by_label.get(stripped.upper())
                display = stripped.upper()

        if seat is None:
            violations.append(
                {
                    "rule_id": "SEAT_NOT_FOUND",
                    "seat": display,
                    "message": f"Seat {display} does not exist for this event.",
                }
            )
        elif seat.event_id != event.id:
            violations.append(
                {
                    "rule_id": "DIFFERENT_EVENT",
                    "seat": seat.label,
                    "message": f"Seat {seat.label} belongs to a different event. All seats must be from the same event.",
                }
            )
        else:
            resolved[seat.id] = seat

    ordered = sorted(resolved.values(), key=lambda s: (s.row.sort_order, s.seat_number, s.id))
    return ordered, violations


def get_occupied_seat_ids_for_rows(event_id: int, row_ids: list[int], now) -> tuple[set[int], set[int]]:
    """Return (sold_seat_ids, actively_held_seat_ids) for the given rows at timestamp `now`."""
    sold_ids = set(
        BookingSeat.objects.filter(
            event_id=event_id,
            seat__row_id__in=row_ids,
            status=BookingSeat.Status.ACTIVE,
        ).values_list("seat_id", flat=True)
    )
    held_ids = set(
        HoldSeat.objects.filter(
            event_id=event_id,
            seat__row_id__in=row_ids,
            is_active=True,
            hold__status=Hold.Status.ACTIVE,
            hold__expires_at__gt=now,
        ).values_list("seat_id", flat=True)
    )
    return sold_ids, held_ids


def serialize_hold(hold: Hold, quote_dict: dict[str, Any], server_now) -> dict[str, Any]:
    remaining_seconds = max(0, int((hold.expires_at - server_now).total_seconds()))
    return {
        "hold_id": str(hold.id),
        "event_id": hold.event_id,
        "status": hold.status,
        "coupon_code": hold.coupon_code,
        "created_at": hold.created_at.isoformat(),
        "expires_at": hold.expires_at.isoformat(),
        "server_now": server_now.isoformat(),
        "remaining_seconds": remaining_seconds,
        "pricing": quote_dict,
    }


def create_hold(
    *,
    user,
    event_id: int,
    raw_seats: list[Any],
    coupon_code: str | None = None,
    idempotency_key: str | None = None,
) -> HoldResult:
    """Atomically validate and create a seat hold for `user` on `event_id`."""
    endpoint = f"POST /api/events/{event_id}/holds"
    clean_coupon = (coupon_code or "").strip().upper() or None
    req_hash = _hash_request(event_id, [str(s) for s in raw_seats], clean_coupon)

    if idempotency_key:
        existing_idem = IdempotencyKey.objects.filter(
            user=user, endpoint=endpoint, key=idempotency_key
        ).first()
        if existing_idem is not None:
            if existing_idem.request_hash != req_hash:
                raise HoldError(
                    409,
                    "Idempotency-Key was already used with a different request payload.",
                    violations=[
                        {
                            "rule_id": "IDEMPOTENCY_CONFLICT",
                            "seat": "",
                            "message": "Idempotency-Key reuse with different seats or coupon is not allowed.",
                        }
                    ],
                )
            return HoldResult(
                status_code=existing_idem.status_code,
                body=existing_idem.response_body,
                replayed=True,
            )

    if not raw_seats:
        raise HoldError(
            400,
            "Select at least one seat.",
            violations=[
                {"rule_id": "EMPTY_SELECTION", "seat": "", "message": "At least one seat must be selected."}
            ],
        )

    event = Event.objects.filter(pk=event_id).first()
    if event is None:
        raise HoldError(404, "Event not found.")

    # Pre-resolve seats to determine which row IDs to lock (deterministic order)
    seats, resolution_violations = _resolve_requested_seats(event, raw_seats)

    # Check non-concurrency rules early, but collect all violations together
    all_violations: list[dict[str, Any]] = list(resolution_violations)
    unique_count = len({str(s).strip().upper() for s in raw_seats})
    if unique_count > event.max_seats_per_booking or len(seats) > event.max_seats_per_booking:
        all_violations.append(
            {
                "rule_id": "MAX_SEATS_EXCEEDED",
                "seat": "",
                "message": f"You can hold at most {event.max_seats_per_booking} seats per booking.",
            }
        )

    if any(v["rule_id"] in ("SEAT_NOT_FOUND", "DIFFERENT_EVENT") for v in all_violations) or not seats:
        raise HoldError(
            400,
            "Invalid seat selection.",
            violations=all_violations,
        )

    if any(v["rule_id"] == "MAX_SEATS_EXCEEDED" for v in all_violations):
        raise HoldError(
            400,
            f"You can hold at most {event.max_seats_per_booking} seats per booking.",
            violations=all_violations,
        )

    target_row_ids = sorted({s.row_id for s in seats})
    selected_seat_ids = {s.id for s in seats}
    now = get_now()

    try:
        with transaction.atomic():
            # Re-check idempotency key inside transaction to close double-click race (TC-15)
            if idempotency_key:
                # Serialize concurrent identical idempotency keys using advisory lock scoped to user+key
                lock_seed = f"{user.id}:{endpoint}:{idempotency_key}".encode("utf-8")
                lock_id = int.from_bytes(hashlib.sha256(lock_seed).digest()[:8], "big", signed=True)
                from django.db import connection

                with connection.cursor() as cur:
                    cur.execute("SELECT pg_advisory_xact_lock(%s)", [lock_id])

                existing_idem = IdempotencyKey.objects.filter(
                    user=user, endpoint=endpoint, key=idempotency_key
                ).first()
                if existing_idem is not None:
                    if existing_idem.request_hash != req_hash:
                        raise HoldError(
                            409,
                            "Idempotency-Key was already used with a different request payload.",
                        )
                    return HoldResult(
                        status_code=existing_idem.status_code,
                        body=existing_idem.response_body,
                        replayed=True,
                    )

            # Lock ALL affected rows in deterministic ascending ID order!
            # Prevents C1/TC-06 lonely-seat races AND TC-07 deadlocks.
            list(
                Row.objects.select_for_update()
                .filter(event=event, id__in=target_row_ids)
                .order_by("id")
            )

            # Re-read server time inside the lock
            now = get_now()

            # Read current occupancy for the locked rows (immediate expiry check: expires_at > now)
            sold_ids, held_ids = get_occupied_seat_ids_for_rows(event.id, target_row_ids, now)
            occupied_ids = sold_ids | held_ids

            # Conflict check: are any requested seats already sold or actively held?
            taken_seats = [s for s in seats if s.id in occupied_ids]
            if taken_seats:
                taken_labels = [s.label for s in taken_seats]
                taken_ids = [s.id for s in taken_seats]
                conflict_violations = [
                    {
                        "rule_id": "SEAT_TAKEN",
                        "seat": s.label,
                        "message": f"Seat {s.label} is already {'sold' if s.id in sold_ids else 'held'}.",
                    }
                    for s in taken_seats
                ]
                raise HoldError(
                    409,
                    f"Seats already taken: {', '.join(taken_labels)}.",
                    violations=conflict_violations,
                    taken_seats=taken_labels,
                    taken_seat_ids=taken_ids,
                )

            # Lonely seat check per affected row (collect ALL violations together — TC-03)
            seats_by_row: dict[int, list[Seat]] = {}
            all_row_seats = (
                Seat.objects.filter(event=event, row_id__in=target_row_ids)
                .order_by("row_id", "seat_number")
            )
            for s in all_row_seats:
                seats_by_row.setdefault(s.row_id, []).append(s)

            lonely_violations: list[dict[str, Any]] = []
            for rid in target_row_ids:
                row_selected = {s.id for s in seats if s.row_id == rid}
                lonely_violations.extend(
                    find_lonely_seat_violations(seats_by_row.get(rid, []), occupied_ids, row_selected)
                )

            if lonely_violations:
                raise HoldError(
                    400,
                    "Selection violates the no-lonely-seat rule.",
                    violations=lonely_violations,
                )

            # Pure pricing calculation locked to server hold creation time `now`
            promotions = load_promotion_rules(event)
            coupon = load_coupon_rule(event, clean_coupon)
            fee_config = build_fee_config(event)
            seat_inputs = build_seat_inputs(seats)
            quote = price_booking(seat_inputs, promotions, coupon, now, fee_config=fee_config)

            expires_at = now + timedelta(seconds=event.hold_duration_seconds)
            hold = Hold.objects.create(
                event=event,
                user=user,
                status=Hold.Status.ACTIVE,
                coupon_code=clean_coupon,
                created_at=now,
                expires_at=expires_at,
                gross_poisha=quote.gross_poisha,
                early_bird_poisha=quote.early_bird_poisha,
                subtotal_poisha=quote.subtotal_poisha,
                discount_poisha=quote.discount_poisha,
                discount_source=quote.discount_source,
                service_fee_poisha=quote.service_fee_poisha,
                vat_poisha=quote.vat_poisha,
                payable_raw_poisha=quote.payable_raw_poisha,
                payable_poisha=quote.payable_poisha,
                payable_bdt=quote.payable_bdt,
            )

            hold_seats_to_create = [
                HoldSeat(
                    hold=hold,
                    event=event,
                    seat_id=sb.seat_id,
                    is_active=True,
                    base_price_poisha=sb.base_price_poisha,
                    early_bird_discount_poisha=sb.early_bird_discount_poisha,
                    allocated_booking_discount_poisha=sb.allocated_booking_discount_poisha,
                    net_price_poisha=sb.net_price_poisha,
                )
                for sb in quote.seat_breakdowns
            ]
            HoldSeat.objects.bulk_create(hold_seats_to_create)

            # Bump monotonic seat state version atomically
            Event.objects.filter(pk=event.id).update(seat_state_version=F("seat_state_version") + 1)
            new_version = Event.objects.values_list("seat_state_version", flat=True).get(pk=event.id)

            quote_dict = serialize_quote(quote)
            body = serialize_hold(hold, quote_dict, now)

            if idempotency_key:
                IdempotencyKey.objects.create(
                    user=user,
                    endpoint=endpoint,
                    key=idempotency_key,
                    request_hash=req_hash,
                    status_code=201,
                    response_body=body,
                    hold=hold,
                    created_at=now,
                )

            delta = [
                {
                    "seat_id": s.id,
                    "label": s.label,
                    "state": "held",
                    "expires_at": expires_at.isoformat(),
                    "holder_id": user.id,
                }
                for s in seats
            ]
            transaction.on_commit(
                lambda: broadcast_seat_update(event.id, new_version, delta, reason="hold_created")
            )

            return HoldResult(status_code=201, body=body, replayed=False)

    except IntegrityError as exc:
        raise HoldError(409, f"Seat hold conflict occurred: {exc}") from exc


def release_hold(*, user, hold_id: str) -> dict[str, Any]:
    """Allow the owning customer to explicitly release an active hold."""
    now = get_now()
    with transaction.atomic():
        hold = (
            Hold.objects.select_for_update()
            .filter(id=hold_id, user=user)
            .select_related("event")
            .first()
        )
        if hold is None:
            raise HoldError(404, "Hold not found.")
        if hold.status != Hold.Status.ACTIVE:
            return {"hold_id": str(hold.id), "status": hold.status, "released": False}

        hold_seats = list(hold.hold_seats.select_related("seat").filter(is_active=True))
        hold.status = Hold.Status.EXPIRED if hold.expires_at <= now else Hold.Status.RELEASED
        hold.save(update_fields=["status"])
        HoldSeat.objects.filter(hold=hold, is_active=True).update(is_active=False)

        Event.objects.filter(pk=hold.event_id).update(seat_state_version=F("seat_state_version") + 1)
        new_version = Event.objects.values_list("seat_state_version", flat=True).get(pk=hold.event_id)

        delta = [
            {
                "seat_id": hs.seat_id,
                "label": hs.seat.label,
                "state": "available",
                "expires_at": None,
                "holder_id": None,
            }
            for hs in hold_seats
        ]
        transaction.on_commit(
            lambda: broadcast_seat_update(hold.event_id, new_version, delta, reason="hold_released")
        )
        return {"hold_id": str(hold.id), "status": hold.status, "released": True}
