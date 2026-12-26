"""REST API views for DevsStream Live Event Ticketing Platform."""

from __future__ import annotations

from datetime import date

from django.contrib.auth import authenticate, login, logout
from django.db.models import Count
from django.middleware.csrf import get_token
from django.views.decorators.csrf import csrf_exempt
from rest_framework import permissions, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from common.clock import get_now
from pricing.engine import price_booking
from ticketing.authentication import issue_auth_token, issue_ws_token
from ticketing.models import (
    Booking,
    BookingSeat,
    Coupon,
    Event,
    Hold,
    HoldSeat,
    Payment,
    Promotion,
    RefundTier,
    Row,
    Seat,
    Section,
    User,
)
from ticketing.permissions import IsCustomerRole, IsOrganizerRole
from ticketing.services.bookings import (
    BookingError,
    apply_coupon_to_hold,
    cancel_booking_seats,
    create_booking_from_hold,
    preview_cancel_refund,
)
from ticketing.services.gateway import trigger_fake_gateway_action
from ticketing.services.holds import (
    HoldError,
    create_hold,
    release_hold,
    serialize_hold,
    serialize_quote,
)
from ticketing.services.pricing_loader import (
    build_fee_config,
    build_seat_inputs,
    load_coupon_rule,
    load_promotion_rules,
)
from ticketing.services.rate_limit import check_auth_rate_limit, check_hold_rate_limit
from ticketing.services.reports import (
    get_daily_revenue_report,
    get_organizer_alerts,
    get_organizer_bookings_list,
    get_section_occupancy_report,
)
from ticketing.services.webhooks import process_payment_webhook


def _serialize_user(user: User) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role,
    }


def _parse_iso_date(val: str | None) -> date | None:
    if not val:
        return None
    try:
        return date.fromisoformat(val.strip())
    except ValueError:
        return None


def _serialize_booking(booking: Booking, *, include_tickets: bool = True) -> dict:
    seats_qs = (
        booking.booking_seats.select_related("seat", "section", "ticket")
        .order_by("seat__row__sort_order", "seat__seat_number")
    )
    seats_data = []
    tickets_data = []
    for bs in seats_qs:
        ticket_obj = getattr(bs, "ticket", None) if include_tickets else None
        seats_data.append(
            {
                "seat_id": bs.seat_id,
                "label": bs.seat.label,
                "section_code": bs.section.code,
                "section_name": bs.section.name,
                "status": bs.status,
                "base_price_poisha": bs.base_price_poisha,
                "early_bird_discount_poisha": bs.early_bird_discount_poisha,
                "allocated_booking_discount_poisha": bs.allocated_booking_discount_poisha,
                "net_price_poisha": bs.net_price_poisha,
                "refund_bps": bs.refund_bps,
                "refund_poisha": bs.refund_poisha,
                "cancelled_at": bs.cancelled_at.isoformat() if bs.cancelled_at else None,
            }
        )
        if ticket_obj is not None:
            tickets_data.append(
                {
                    "id": str(ticket_obj.id),
                    "ticket_code": ticket_obj.ticket_code,
                    "seat_label": bs.seat.label,
                    "section_name": bs.section.name,
                    "status": ticket_obj.status,
                    "qr_payload": ticket_obj.qr_payload,
                    "issued_at": ticket_obj.issued_at.isoformat(),
                }
            )
    payments = [
        {
            "id": str(p.id),
            "payment_ref": p.payment_ref,
            "status": p.status,
            "amount_bdt": p.amount_bdt,
            "expected_bdt": p.expected_bdt,
            "failure_reason": p.failure_reason,
            "created_at": p.created_at.isoformat(),
        }
        for p in booking.payments.order_by("-created_at")
    ]
    return {
        "id": str(booking.id),
        "booking_code": booking.booking_code,
        "event_id": booking.event_id,
        "event_title": booking.event.title,
        "venue_name": booking.event.venue_name,
        "event_starts_at": booking.event.starts_at.isoformat(),
        "timezone_name": booking.event.timezone_name,
        "status": booking.status,
        "payment_ref": booking.payment_ref,
        "coupon_code": booking.coupon_code,
        "gross_poisha": booking.gross_poisha,
        "early_bird_poisha": booking.early_bird_poisha,
        "subtotal_poisha": booking.subtotal_poisha,
        "discount_poisha": booking.discount_poisha,
        "discount_source": booking.discount_source,
        "service_fee_poisha": booking.service_fee_poisha,
        "vat_poisha": booking.vat_poisha,
        "payable_raw_poisha": booking.payable_raw_poisha,
        "payable_poisha": booking.payable_poisha,
        "payable_bdt": booking.payable_bdt,
        "total_refunded_poisha": booking.total_refunded_poisha,
        "alert_reason": booking.alert_reason,
        "created_at": booking.created_at.isoformat(),
        "paid_at": booking.paid_at.isoformat() if booking.paid_at else None,
        "cancelled_at": booking.cancelled_at.isoformat() if booking.cancelled_at else None,
        "hold_id": str(booking.hold_id) if booking.hold_id else None,
        "hold_expires_at": booking.hold.expires_at.isoformat() if booking.hold_id else None,
        "seats": seats_data,
        "tickets": tickets_data,
        "payments": payments,
    }


@api_view(["GET"])
@permission_classes([permissions.AllowAny])
def health_view(request):
    return Response({"status": "ok", "server_now": get_now().isoformat()})


# ---------------------------------------------------------------------------
# Auth endpoints (HttpOnly session cookie + CSRF + optional bearer for API tests)
# ---------------------------------------------------------------------------
@api_view(["GET"])
@permission_classes([permissions.AllowAny])
def auth_csrf_view(request):
    return Response({"csrf_token": get_token(request)})


@api_view(["POST"])
@permission_classes([permissions.AllowAny])
def auth_register_view(request):
    email = str(request.data.get("email", "")).strip().lower()
    password = str(request.data.get("password", ""))
    full_name = str(request.data.get("full_name", "")).strip()
    if not email or "@" not in email:
        return Response({"error": "Valid email is required."}, status=status.HTTP_400_BAD_REQUEST)
    if len(password) < 6:
        return Response({"error": "Password must be at least 6 characters."}, status=status.HTTP_400_BAD_REQUEST)
    if User.objects.filter(email=email).exists():
        return Response({"error": "An account with this email already exists."}, status=status.HTTP_409_CONFLICT)

    # Public registration ALWAYS creates a customer (organizers are provisioned server-side)
    user = User.objects.create_user(email=email, password=password, role=User.Role.CUSTOMER, full_name=full_name)
    login(request, user)
    return Response(
        {
            "user": _serialize_user(user),
            "token": issue_auth_token(user.id),
            "ws_token": issue_ws_token(user.id),
        },
        status=status.HTTP_201_CREATED,
    )


@api_view(["POST"])
@permission_classes([permissions.AllowAny])
def auth_login_view(request):
    email = str(request.data.get("email", "")).strip().lower()
    password = str(request.data.get("password", ""))
    client_ip = request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[0].strip() or request.META.get("REMOTE_ADDR", "unknown")
    allowed, retry_after = check_auth_rate_limit(f"{client_ip}:{email}", limit_per_minute=20)
    if not allowed:
        resp = Response(
            {"error": f"Too many login attempts. Try again in {retry_after} seconds."},
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )
        resp["Retry-After"] = str(retry_after)
        return resp
    user = authenticate(request, username=email, password=password)
    if user is None:
        return Response({"error": "Invalid email or password."}, status=status.HTTP_401_UNAUTHORIZED)
    login(request, user)
    return Response(
        {
            "user": _serialize_user(user),
            "token": issue_auth_token(user.id),
            "ws_token": issue_ws_token(user.id),
        }
    )


@api_view(["POST"])
@permission_classes([permissions.AllowAny])
def auth_logout_view(request):
    logout(request)
    return Response({"ok": True})


@api_view(["GET"])
@permission_classes([permissions.AllowAny])
def auth_me_view(request):
    if not request.user.is_authenticated:
        return Response({"user": None}, status=status.HTTP_200_OK)
    return Response(
        {
            "user": _serialize_user(request.user),
            "ws_token": issue_ws_token(request.user.id),
        }
    )


# ---------------------------------------------------------------------------
# Public Event & Seat Map endpoints (100% data-driven from PostgreSQL)
# ---------------------------------------------------------------------------
@api_view(["GET"])
@permission_classes([permissions.AllowAny])
def events_list_view(request):
    include_benchmark = request.GET.get("include_benchmark") == "1"
    qs = Event.objects.filter(is_published=True).order_by("starts_at")
    if not include_benchmark:
        qs = qs.filter(is_benchmark=False)
    qs = qs.annotate(total_seats=Count("seats"))

    data = [
        {
            "id": e.id,
            "slug": e.slug,
            "title": e.title,
            "subtitle": e.subtitle,
            "venue_name": e.venue_name,
            "starts_at": e.starts_at.isoformat(),
            "timezone_name": e.timezone_name,
            "max_seats_per_booking": e.max_seats_per_booking,
            "hold_duration_seconds": e.hold_duration_seconds,
            "total_seats": e.total_seats,
            "is_benchmark": e.is_benchmark,
        }
        for e in qs
    ]
    return Response({"server_now": get_now().isoformat(), "events": data})


@api_view(["GET"])
@permission_classes([permissions.AllowAny])
def event_detail_seats_view(request, event_id: int):
    now = get_now()
    event = Event.objects.filter(pk=event_id).first()
    if event is None:
        return Response({"error": "Event not found."}, status=status.HTTP_404_NOT_FOUND)
    if not event.is_published and not (
        request.user.is_authenticated and request.user.role == "organizer" and request.user.id == event.organizer_id
    ):
        return Response({"error": "Event not found."}, status=status.HTTP_404_NOT_FOUND)

    sections = list(Section.objects.filter(event=event).order_by("sort_order", "code"))
    rows = list(Row.objects.filter(event=event).order_by("sort_order", "code"))

    # Avoid dumping 200k seats directly in seat map view
    if event.is_benchmark:
        return Response(
            {
                "event": {
                    "id": event.id,
                    "slug": event.slug,
                    "title": event.title,
                    "venue_name": event.venue_name,
                    "starts_at": event.starts_at.isoformat(),
                    "timezone_name": event.timezone_name,
                    "is_benchmark": True,
                },
                "server_now": now.isoformat(),
                "version": event.seat_state_version,
                "sections": [
                    {
                        "id": s.id,
                        "code": s.code,
                        "name": s.name,
                        "base_price_poisha": s.base_price_poisha,
                        "accent_color": s.accent_color,
                    }
                    for s in sections
                ],
                "rows": [],
            }
        )

    seats = list(Seat.objects.filter(event=event).order_by("row_id", "seat_number"))
    sold_ids = set(
        BookingSeat.objects.filter(event=event, status=BookingSeat.Status.ACTIVE).values_list(
            "seat_id", flat=True
        )
    )
    active_holds = list(
        HoldSeat.objects.select_related("hold")
        .filter(
            event=event,
            is_active=True,
            hold__status=Hold.Status.ACTIVE,
            hold__expires_at__gt=now,
        )
        .values("seat_id", "hold_id", "hold__user_id", "hold__expires_at")
    )
    held_map = {h["seat_id"]: h for h in active_holds}
    viewer_id = request.user.id if request.user.is_authenticated else None

    seats_by_row: dict[int, list[dict]] = {}
    for seat in seats:
        if seat.id in sold_ids:
            seat_state = "sold"
            expires_at = None
            is_mine = False
        elif seat.id in held_map:
            h = held_map[seat.id]
            seat_state = "held"
            expires_at = h["hold__expires_at"].isoformat()
            is_mine = viewer_id is not None and h["hold__user_id"] == viewer_id
        else:
            seat_state = "available"
            expires_at = None
            is_mine = False

        seats_by_row.setdefault(seat.row_id, []).append(
            {
                "id": seat.id,
                "label": seat.label,
                "seat_number": seat.seat_number,
                "section_code": next((s.code for s in sections if s.id == seat.section_id), ""),
                "state": seat_state,
                "is_mine": is_mine,
                "expires_at": expires_at,
            }
        )

    promos = list(Promotion.objects.filter(event=event, is_active=True).order_by("id"))
    coupons = list(Coupon.objects.filter(event=event, is_active=True).order_by("code"))
    refund_tiers = list(RefundTier.objects.filter(event=event).order_by("-min_hours_before_event"))

    return Response(
        {
            "server_now": now.isoformat(),
            "version": event.seat_state_version,
            "event": {
                "id": event.id,
                "slug": event.slug,
                "title": event.title,
                "subtitle": event.subtitle,
                "venue_name": event.venue_name,
                "starts_at": event.starts_at.isoformat(),
                "timezone_name": event.timezone_name,
                "max_seats_per_booking": event.max_seats_per_booking,
                "hold_duration_seconds": event.hold_duration_seconds,
                "service_fee_bps": event.service_fee_bps,
                "service_fee_min_poisha": event.service_fee_min_poisha,
                "service_fee_max_poisha": event.service_fee_max_poisha,
                "vat_bps": event.vat_bps,
                "is_benchmark": event.is_benchmark,
            },
            "sections": [
                {
                    "id": s.id,
                    "code": s.code,
                    "name": s.name,
                    "base_price_poisha": s.base_price_poisha,
                    "accent_color": s.accent_color,
                    "sort_order": s.sort_order,
                }
                for s in sections
            ],
            "rows": [
                {
                    "id": r.id,
                    "code": r.code,
                    "section_id": r.section_id,
                    "section_code": next((s.code for s in sections if s.id == r.section_id), ""),
                    "sort_order": r.sort_order,
                    "seat_count": r.seat_count,
                    "seats": seats_by_row.get(r.id, []),
                }
                for r in rows
            ],
            "promotions": [
                {
                    "code": p.code,
                    "name": p.name,
                    "kind": p.kind,
                    "discount_bps": p.discount_bps,
                    "eligible_section_codes": p.eligible_section_codes,
                    "min_seats": p.min_seats,
                    "max_discount_poisha": p.max_discount_poisha,
                    "starts_at": p.starts_at.isoformat() if p.starts_at else None,
                    "ends_at": p.ends_at.isoformat() if p.ends_at else None,
                }
                for p in promos
            ],
            "coupons": [
                {
                    "code": c.code,
                    "description": c.description,
                    "discount_bps": c.discount_bps,
                    "min_subtotal_poisha": c.min_subtotal_poisha,
                    "max_discount_poisha": c.max_discount_poisha,
                    "ends_at": c.ends_at.isoformat() if c.ends_at else None,
                }
                for c in coupons
            ],
            "refund_tiers": [
                {
                    "min_hours_before_event": t.min_hours_before_event,
                    "refund_bps": t.refund_bps,
                    "label": t.label,
                }
                for t in refund_tiers
            ],
        }
    )


@api_view(["POST"])
@permission_classes([permissions.AllowAny])
def price_preview_view(request, event_id: int):
    now = get_now()
    event = Event.objects.filter(pk=event_id).first()
    if event is None:
        return Response({"error": "Event not found."}, status=status.HTTP_404_NOT_FOUND)
    raw_seats = request.data.get("seats", [])
    coupon_code = request.data.get("coupon_code") or None
    if not isinstance(raw_seats, list) or not raw_seats:
        return Response({"pricing": serialize_quote(price_booking([], [], None, now))})

    int_ids = [s for s in raw_seats if isinstance(s, int) and not isinstance(s, bool)]
    labels = [str(s).strip().upper() for s in raw_seats if isinstance(s, str) and not str(s).isdigit()]
    seats = list(
        Seat.objects.select_related("row", "section").filter(event=event).filter(id__in=int_ids)
    ) if int_ids else []
    if labels:
        seats.extend(
            Seat.objects.select_related("row", "section").filter(event=event, label__in=labels)
        )
    dedup = {s.id: s for s in seats}
    quote = price_booking(
        build_seat_inputs(list(dedup.values())),
        load_promotion_rules(event),
        load_coupon_rule(event, coupon_code),
        now,
        fee_config=build_fee_config(event),
    )
    return Response({"server_now": now.isoformat(), "pricing": serialize_quote(quote)})


# ---------------------------------------------------------------------------
# Holds & Checkout (Part A)
# ---------------------------------------------------------------------------
@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
def create_hold_view(request, event_id: int):
    allowed, retry_after = check_hold_rate_limit(request.user.id)
    if not allowed:
        resp = Response(
            {"error": f"Too many hold requests. Please wait {retry_after} seconds and try again."},
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )
        resp["Retry-After"] = str(retry_after)
        return resp

    raw_seats = request.data.get("seats", [])
    if not isinstance(raw_seats, list):
        return Response({"error": "'seats' must be a list."}, status=status.HTTP_400_BAD_REQUEST)
    coupon_code = request.data.get("coupon_code") or request.data.get("coupon") or None
    idem_key = request.headers.get("Idempotency-Key") or request.headers.get("X-Idempotency-Key")

    try:
        result = create_hold(
            user=request.user,
            event_id=event_id,
            raw_seats=raw_seats,
            coupon_code=coupon_code,
            idempotency_key=idem_key,
        )
    except HoldError as exc:
        return Response(exc.to_response_body(), status=exc.status_code)

    resp = Response(result.body, status=result.status_code)
    if result.replayed:
        resp["X-Idempotent-Replay"] = "true"
    return resp


@api_view(["GET", "DELETE"])
@permission_classes([permissions.IsAuthenticated])
def hold_detail_view(request, hold_id: str):
    if request.method == "DELETE":
        try:
            data = release_hold(user=request.user, hold_id=hold_id)
            return Response(data)
        except HoldError as exc:
            return Response(exc.to_response_body(), status=exc.status_code)

    now = get_now()
    # Cross-customer access strictly returns 404 (not 403)
    hold = (
        Hold.objects.select_related("event")
        .filter(id=hold_id, user=request.user)
        .first()
    )
    if hold is None:
        return Response({"error": "Hold not found."}, status=status.HTTP_404_NOT_FOUND)

    hold_seats = list(
        HoldSeat.objects.select_related("seat__row", "seat__section")
        .filter(hold=hold)
        .order_by("seat__row__sort_order", "seat__seat_number")
    )
    effective_status = hold.status
    if effective_status == Hold.Status.ACTIVE and hold.expires_at <= now:
        effective_status = Hold.Status.EXPIRED

    coupon_rule = load_coupon_rule(hold.event, hold.coupon_code)
    quote = price_booking(
        build_seat_inputs([hs.seat for hs in hold_seats]),
        load_promotion_rules(hold.event),
        coupon_rule,
        hold.created_at,
        fee_config=build_fee_config(hold.event),
    )
    body = serialize_hold(hold, serialize_quote(quote), now)
    body["status"] = effective_status
    body["is_expired"] = effective_status == Hold.Status.EXPIRED
    body["event"] = {
        "id": hold.event.id,
        "title": hold.event.title,
        "venue_name": hold.event.venue_name,
        "starts_at": hold.event.starts_at.isoformat(),
        "timezone_name": hold.event.timezone_name,
    }
    existing_booking = Booking.objects.filter(hold=hold).first()
    body["booking_id"] = str(existing_booking.id) if existing_booking else None
    body["booking_status"] = existing_booking.status if existing_booking else None
    return Response(body)


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
def hold_coupon_view(request, hold_id: str):
    coupon_code = request.data.get("coupon_code")
    try:
        body = apply_coupon_to_hold(user=request.user, hold_id=hold_id, coupon_code=coupon_code)
    except BookingError as exc:
        return Response({"error": exc.message}, status=exc.status_code)
    return Response(body)


# ---------------------------------------------------------------------------
# Bookings & Fake Payment Gateway (Parts B, C, E)
# ---------------------------------------------------------------------------
@api_view(["GET", "POST"])
@permission_classes([permissions.IsAuthenticated])
def bookings_collection_view(request):
    if request.method == "GET":
        qs = (
            Booking.objects.select_related("event", "hold")
            .prefetch_related("booking_seats__seat__row", "booking_seats__section", "booking_seats__ticket", "payments")
            .filter(user=request.user)
            .order_by("-created_at")
        )
        return Response(
            {
                "server_now": get_now().isoformat(),
                "bookings": [_serialize_booking(b) for b in qs],
            }
        )

    # POST: initiate pending_payment booking from an active hold
    hold_id = request.data.get("hold_id")
    coupon_code = request.data.get("coupon_code")
    if not hold_id:
        return Response({"error": "hold_id is required."}, status=status.HTTP_400_BAD_REQUEST)
    try:
        booking = create_booking_from_hold(user=request.user, hold_id=str(hold_id), coupon_code=coupon_code)
    except BookingError as exc:
        return Response({"error": exc.message}, status=exc.status_code)
    return Response(_serialize_booking(booking), status=status.HTTP_201_CREATED)


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def booking_detail_view(request, booking_id: str):
    # STRICT RBAC (TC-20): Customer accessing another customer's booking returns 404!
    booking = (
        Booking.objects.select_related("event", "hold")
        .prefetch_related("booking_seats__seat__row", "booking_seats__section", "booking_seats__ticket", "payments")
        .filter(id=booking_id, user=request.user)
        .first()
    )
    if booking is None:
        return Response({"error": "Booking not found."}, status=status.HTTP_404_NOT_FOUND)
    return Response(_serialize_booking(booking))


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
def booking_cancel_preview_view(request, booking_id: str):
    seat_labels = request.data.get("seats") or None
    try:
        data = preview_cancel_refund(user=request.user, booking_id=booking_id, seat_labels=seat_labels)
    except BookingError as exc:
        return Response({"error": exc.message}, status=exc.status_code)
    return Response(data)


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
def booking_cancel_view(request, booking_id: str):
    seat_labels = request.data.get("seats") or None
    try:
        data = cancel_booking_seats(user=request.user, booking_id=booking_id, seat_labels=seat_labels)
    except BookingError as exc:
        return Response({"error": exc.message}, status=exc.status_code)
    return Response(data)


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
def fake_gateway_pay_view(request, booking_id: str):
    """Simulate one of the 4 Appendix C fake gateway buttons.

    Does NOT mutate booking status directly — it signs a real HMAC-SHA256 webhook
    and dispatches it through `process_payment_webhook`.
    """
    booking = Booking.objects.select_related("event", "hold").filter(id=booking_id, user=request.user).first()
    if booking is None:
        return Response({"error": "Booking not found."}, status=status.HTTP_404_NOT_FOUND)
    action = str(request.data.get("action", "")).strip()
    if action not in ("succeed", "fail", "succeed_twice", "succeed_late"):
        return Response(
            {"error": "action must be one of: succeed, fail, succeed_twice, succeed_late"},
            status=status.HTTP_400_BAD_REQUEST,
        )
    amount_override = request.data.get("amount_bdt")
    if amount_override is not None:
        if not isinstance(amount_override, int) or isinstance(amount_override, bool):
            return Response({"error": "amount_bdt must be an integer."}, status=status.HTTP_400_BAD_REQUEST)

    result = trigger_fake_gateway_action(booking=booking, action=action, amount_override_bdt=amount_override)
    booking.refresh_from_db()
    return Response(
        {
            "gateway": result,
            "booking": _serialize_booking(booking),
        }
    )


# ---------------------------------------------------------------------------
# Payment Webhook Endpoint (Appendix C — raw body HMAC-SHA256)
# ---------------------------------------------------------------------------
@csrf_exempt
@api_view(["POST"])
@permission_classes([permissions.AllowAny])
def payment_webhook_view(request):
    res = process_payment_webhook(
        raw_body=request.body,
        timestamp_header=request.headers.get("X-Timestamp"),
        signature_header=request.headers.get("X-Signature"),
    )
    return Response(res.body, status=res.status_code)


# ---------------------------------------------------------------------------
# Organizer Endpoints (STRICT RBAC: customer -> 403, other organizer -> 403)
# ---------------------------------------------------------------------------
def _get_owned_event_or_error(user: User, event_id: int):
    event = Event.objects.filter(pk=event_id).first()
    if event is None:
        return None, Response({"error": "Event not found."}, status=status.HTTP_404_NOT_FOUND)
    if event.organizer_id != user.id:
        return None, Response({"error": "You do not have access to this event."}, status=status.HTTP_403_FORBIDDEN)
    return event, None


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsOrganizerRole])
def organizer_events_view(request):
    qs = Event.objects.filter(organizer=request.user).annotate(total_seats=Count("seats")).order_by("-is_benchmark", "starts_at")
    return Response(
        {
            "events": [
                {
                    "id": e.id,
                    "slug": e.slug,
                    "title": e.title,
                    "venue_name": e.venue_name,
                    "starts_at": e.starts_at.isoformat(),
                    "timezone_name": e.timezone_name,
                    "total_seats": e.total_seats,
                    "is_benchmark": e.is_benchmark,
                }
                for e in qs
            ]
        }
    )


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsOrganizerRole])
def organizer_daily_report_view(request, event_id: int):
    event, err = _get_owned_event_or_error(request.user, event_id)
    if err is not None:
        return err
    start_day = _parse_iso_date(request.GET.get("start_date"))
    end_day = _parse_iso_date(request.GET.get("end_date"))
    return Response(get_daily_revenue_report(event.id, start_day=start_day, end_day=end_day))


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsOrganizerRole])
def organizer_sections_report_view(request, event_id: int):
    event, err = _get_owned_event_or_error(request.user, event_id)
    if err is not None:
        return err
    return Response(get_section_occupancy_report(event.id))


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsOrganizerRole])
def organizer_bookings_report_view(request, event_id: int):
    event, err = _get_owned_event_or_error(request.user, event_id)
    if err is not None:
        return err
    try:
        limit = int(request.GET.get("limit", "25"))
    except ValueError:
        limit = 25
    data = get_organizer_bookings_list(
        event_id=event.id,
        limit=limit,
        cursor=request.GET.get("cursor"),
        status_filter=request.GET.get("status") or None,
        email_search=request.GET.get("email") or request.GET.get("q") or None,
        start_day=_parse_iso_date(request.GET.get("start_date")),
        end_day=_parse_iso_date(request.GET.get("end_date")),
    )
    return Response(data)


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsOrganizerRole])
def organizer_alerts_view(request, event_id: int):
    event, err = _get_owned_event_or_error(request.user, event_id)
    if err is not None:
        return err
    return Response(get_organizer_alerts(event.id))
