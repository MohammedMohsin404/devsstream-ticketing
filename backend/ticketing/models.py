"""Normalized, data-driven PostgreSQL models for the Live Event Ticketing Platform.

All venue layouts, seat counts, base prices, hold limits, promotions, coupons,
fee parameters, and refund tiers live in PostgreSQL. Zero hardcoded venue data.
All monetary columns are integer poisha (BigIntegerField; 1 BDT = 100 poisha).
"""

from __future__ import annotations

import uuid

from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.db import models
from django.db.models import CheckConstraint, Index, Q, UniqueConstraint

from common.clock import get_now


class UserManager(BaseUserManager["User"]):
    def create_user(
        self,
        email: str,
        password: str | None = None,
        role: str = "customer",
        **extra_fields,
    ) -> "User":
        if not email:
            raise ValueError("Email is required")
        email = self.normalize_email(email).lower()
        username = extra_fields.pop("username", email)
        user = self.model(email=email, username=username, role=role, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email: str, password: str | None = None, **extra_fields) -> "User":
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        return self.create_user(email=email, password=password, role="organizer", **extra_fields)


class User(AbstractUser):
    class Role(models.TextChoices):
        CUSTOMER = "customer", "Customer"
        ORGANIZER = "organizer", "Organizer"

    email = models.EmailField(unique=True, db_index=True)
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.CUSTOMER)
    full_name = models.CharField(max_length=150, blank=True, default="")

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: list[str] = []

    objects = UserManager()

    class Meta:
        db_table = "ticketing_user"
        constraints = [
            CheckConstraint(
                condition=Q(role__in=["customer", "organizer"]),
                name="chk_user_valid_role",
            ),
        ]

    @property
    def is_organizer(self) -> bool:
        return self.role == self.Role.ORGANIZER

    @property
    def is_customer(self) -> bool:
        return self.role == self.Role.CUSTOMER

    def __str__(self) -> str:
        return f"{self.email} ({self.role})"


class Event(models.Model):
    slug = models.SlugField(max_length=120, unique=True)
    title = models.CharField(max_length=200)
    subtitle = models.CharField(max_length=300, blank=True, default="")
    venue_name = models.CharField(max_length=200)
    starts_at = models.DateTimeField(db_index=True)
    timezone_name = models.CharField(max_length=64, default="Asia/Dhaka")
    organizer = models.ForeignKey(User, on_delete=models.PROTECT, related_name="organized_events")

    # Data-driven booking & pricing rules (never hardcoded in code)
    max_seats_per_booking = models.PositiveIntegerField(default=6)
    hold_duration_seconds = models.PositiveIntegerField(default=480)  # 8 minutes
    service_fee_bps = models.PositiveIntegerField(default=250)  # 2.5%
    service_fee_min_poisha = models.BigIntegerField(default=4_000)  # 40 BDT
    service_fee_max_poisha = models.BigIntegerField(default=15_000)  # 150 BDT
    vat_bps = models.PositiveIntegerField(default=500)  # 5%

    # Monotonic version incremented on every seat state mutation (for WS gap detection / D6)
    seat_state_version = models.BigIntegerField(default=0)
    is_published = models.BooleanField(default=True)
    is_benchmark = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=get_now)

    class Meta:
        db_table = "ticketing_event"
        constraints = [
            CheckConstraint(condition=Q(max_seats_per_booking__gt=0), name="chk_event_max_seats_pos"),
            CheckConstraint(condition=Q(hold_duration_seconds__gt=0), name="chk_event_hold_dur_pos"),
            CheckConstraint(
                condition=Q(service_fee_min_poisha__gte=0)
                & Q(service_fee_max_poisha__gte=models.F("service_fee_min_poisha")),
                name="chk_event_fee_bounds_valid",
            ),
        ]

    def __str__(self) -> str:
        return self.title


class Section(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="sections")
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=100)
    sort_order = models.PositiveIntegerField(default=0)
    base_price_poisha = models.BigIntegerField()
    accent_color = models.CharField(max_length=24, default="#2563eb")

    class Meta:
        db_table = "ticketing_section"
        ordering = ["sort_order", "code"]
        constraints = [
            UniqueConstraint(fields=["event", "code"], name="uniq_section_event_code"),
            CheckConstraint(condition=Q(base_price_poisha__gte=0), name="chk_section_price_nonneg"),
        ]

    def __str__(self) -> str:
        return f"{self.event.slug}:{self.code}"


class Row(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="rows")
    section = models.ForeignKey(Section, on_delete=models.CASCADE, related_name="rows")
    code = models.CharField(max_length=16)
    sort_order = models.PositiveIntegerField(default=0)
    seat_count = models.PositiveIntegerField()

    class Meta:
        db_table = "ticketing_row"
        ordering = ["sort_order", "code"]
        constraints = [
            UniqueConstraint(fields=["event", "code"], name="uniq_row_event_code"),
            CheckConstraint(condition=Q(seat_count__gt=0), name="chk_row_seat_count_pos"),
        ]
        indexes = [
            Index(fields=["event", "sort_order"], name="idx_row_event_sort"),
        ]

    def __str__(self) -> str:
        return f"{self.event.slug}:{self.code}"


class Seat(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="seats")
    section = models.ForeignKey(Section, on_delete=models.CASCADE, related_name="seats")
    row = models.ForeignKey(Row, on_delete=models.CASCADE, related_name="seats")
    seat_number = models.PositiveIntegerField()
    label = models.CharField(max_length=32)  # e.g. "C-7"

    class Meta:
        db_table = "ticketing_seat"
        ordering = ["row__sort_order", "seat_number"]
        constraints = [
            UniqueConstraint(fields=["row", "seat_number"], name="uniq_seat_row_number"),
            UniqueConstraint(fields=["event", "label"], name="uniq_seat_event_label"),
            CheckConstraint(condition=Q(seat_number__gt=0), name="chk_seat_number_pos"),
        ]
        indexes = [
            Index(fields=["event", "row", "seat_number"], name="idx_seat_event_row_num"),
            Index(fields=["event", "section"], name="idx_seat_event_section"),
        ]

    def __str__(self) -> str:
        return f"{self.event.slug}:{self.label}"


class Promotion(models.Model):
    class Kind(models.TextChoices):
        EARLY_BIRD_SEAT = "early_bird_seat", "Early Bird (Per Seat)"
        GROUP_BOOKING = "group_booking", "Group Discount (Booking)"

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="promotions")
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=32, choices=Kind.choices)
    discount_bps = models.PositiveIntegerField()
    eligible_section_codes = models.JSONField(default=list, blank=True)
    min_seats = models.PositiveIntegerField(default=1)
    max_discount_poisha = models.BigIntegerField(null=True, blank=True)
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = "ticketing_promotion"
        constraints = [
            UniqueConstraint(fields=["event", "code"], name="uniq_promo_event_code"),
            CheckConstraint(
                condition=Q(discount_bps__gte=0) & Q(discount_bps__lte=10_000),
                name="chk_promo_bps_range",
            ),
            CheckConstraint(condition=Q(min_seats__gt=0), name="chk_promo_min_seats_pos"),
        ]

    def __str__(self) -> str:
        return f"{self.event.slug}:{self.code}"


class Coupon(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="coupons")
    code = models.CharField(max_length=40)
    description = models.CharField(max_length=200, blank=True, default="")
    discount_bps = models.PositiveIntegerField()
    min_subtotal_poisha = models.BigIntegerField(default=0)
    max_discount_poisha = models.BigIntegerField(null=True, blank=True)
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = "ticketing_coupon"
        constraints = [
            UniqueConstraint(fields=["event", "code"], name="uniq_coupon_event_code"),
            CheckConstraint(
                condition=Q(discount_bps__gte=0) & Q(discount_bps__lte=10_000),
                name="chk_coupon_bps_range",
            ),
            CheckConstraint(condition=Q(min_subtotal_poisha__gte=0), name="chk_coupon_min_sub_nonneg"),
        ]

    def __str__(self) -> str:
        return f"{self.event.slug}:{self.code}"


class RefundTier(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="refund_tiers")
    min_hours_before_event = models.PositiveIntegerField()
    refund_bps = models.PositiveIntegerField()
    label = models.CharField(max_length=120, blank=True, default="")

    class Meta:
        db_table = "ticketing_refund_tier"
        ordering = ["-min_hours_before_event"]
        constraints = [
            UniqueConstraint(fields=["event", "min_hours_before_event"], name="uniq_refund_tier_hours"),
            CheckConstraint(
                condition=Q(refund_bps__gte=0) & Q(refund_bps__lte=10_000),
                name="chk_refund_tier_bps_range",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.event.slug}:>={self.min_hours_before_event}h->{self.refund_bps}bps"


class Hold(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        CONVERTED = "converted", "Converted to Booking"
        RELEASED = "released", "Released"
        EXPIRED = "expired", "Expired"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="holds")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="holds")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    coupon_code = models.CharField(max_length=40, null=True, blank=True)
    created_at = models.DateTimeField(default=get_now)
    expires_at = models.DateTimeField(db_index=True)

    # Locked price snapshot computed at hold creation time (integer poisha)
    gross_poisha = models.BigIntegerField(default=0)
    early_bird_poisha = models.BigIntegerField(default=0)
    subtotal_poisha = models.BigIntegerField(default=0)
    discount_poisha = models.BigIntegerField(default=0)
    discount_source = models.CharField(max_length=64, null=True, blank=True)
    service_fee_poisha = models.BigIntegerField(default=0)
    vat_poisha = models.BigIntegerField(default=0)
    payable_raw_poisha = models.BigIntegerField(default=0)
    payable_poisha = models.BigIntegerField(default=0)
    payable_bdt = models.BigIntegerField(default=0)

    class Meta:
        db_table = "ticketing_hold"
        constraints = [
            CheckConstraint(
                condition=Q(expires_at__gt=models.F("created_at")),
                name="chk_hold_expiry_after_created",
            ),
            CheckConstraint(condition=Q(payable_poisha__gte=0), name="chk_hold_payable_nonneg"),
        ]
        indexes = [
            Index(fields=["event", "status", "expires_at"], name="idx_hold_event_status_exp"),
            Index(fields=["user", "status", "expires_at"], name="idx_hold_user_status_exp"),
        ]

    def is_currently_active(self, now=None) -> bool:
        now = now or get_now()
        return self.status == self.Status.ACTIVE and self.expires_at > now


class HoldSeat(models.Model):
    hold = models.ForeignKey(Hold, on_delete=models.CASCADE, related_name="hold_seats")
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="hold_seats")
    seat = models.ForeignKey(Seat, on_delete=models.CASCADE, related_name="hold_seats")
    is_active = models.BooleanField(default=True)

    base_price_poisha = models.BigIntegerField(default=0)
    early_bird_discount_poisha = models.BigIntegerField(default=0)
    allocated_booking_discount_poisha = models.BigIntegerField(default=0)
    net_price_poisha = models.BigIntegerField(default=0)

    class Meta:
        db_table = "ticketing_hold_seat"
        constraints = [
            UniqueConstraint(fields=["hold", "seat"], name="uniq_hold_seat_pair"),
        ]
        indexes = [
            Index(fields=["event", "seat", "is_active"], name="idx_holdseat_event_seat_active"),
        ]


class IdempotencyKey(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="idempotency_keys")
    endpoint = models.CharField(max_length=120)
    key = models.CharField(max_length=255)
    request_hash = models.CharField(max_length=64)
    status_code = models.PositiveIntegerField()
    response_body = models.JSONField()
    hold = models.ForeignKey(Hold, on_delete=models.SET_NULL, null=True, blank=True, related_name="idempotency_keys")
    created_at = models.DateTimeField(default=get_now)

    class Meta:
        db_table = "ticketing_idempotency_key"
        constraints = [
            UniqueConstraint(fields=["user", "endpoint", "key"], name="uniq_idem_user_ep_key"),
        ]


class Booking(models.Model):
    class Status(models.TextChoices):
        PENDING_PAYMENT = "pending_payment", "Pending Payment"
        PAID = "paid", "Paid"
        PARTIALLY_CANCELLED = "partially_cancelled", "Partially Cancelled"
        CANCELLED = "cancelled", "Cancelled"
        FAILED = "failed", "Failed"
        EXPIRED = "expired", "Expired"
        NEEDS_REFUND = "needs_refund", "Needs Refund"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    booking_code = models.CharField(max_length=32, unique=True)
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="bookings")
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="bookings")
    hold = models.OneToOneField(Hold, on_delete=models.SET_NULL, null=True, blank=True, related_name="booking")
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.PENDING_PAYMENT)
    payment_ref = models.CharField(max_length=64, unique=True, db_index=True)
    coupon_code = models.CharField(max_length=40, null=True, blank=True)

    # All monetary columns in integer poisha
    gross_poisha = models.BigIntegerField()
    early_bird_poisha = models.BigIntegerField(default=0)
    subtotal_poisha = models.BigIntegerField()
    discount_poisha = models.BigIntegerField(default=0)
    discount_source = models.CharField(max_length=64, null=True, blank=True)
    service_fee_poisha = models.BigIntegerField(default=0)
    vat_poisha = models.BigIntegerField(default=0)
    payable_raw_poisha = models.BigIntegerField()
    payable_poisha = models.BigIntegerField()
    payable_bdt = models.BigIntegerField()
    total_refunded_poisha = models.BigIntegerField(default=0)

    # Visible organizer alert when amount mismatches or late payment needs refund
    alert_reason = models.TextField(blank=True, default="")

    created_at = models.DateTimeField(default=get_now)
    paid_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "ticketing_booking"
        constraints = [
            CheckConstraint(condition=Q(payable_poisha__gte=0), name="chk_booking_payable_nonneg"),
            CheckConstraint(condition=Q(total_refunded_poisha__gte=0), name="chk_booking_refund_nonneg"),
            CheckConstraint(
                condition=Q(
                    status__in=[
                        "pending_payment",
                        "paid",
                        "partially_cancelled",
                        "cancelled",
                        "failed",
                        "expired",
                        "needs_refund",
                    ]
                ),
                name="chk_booking_valid_status",
            ),
        ]
        indexes = [
            Index(fields=["event", "created_at", "id"], name="idx_bkg_evt_created_id"),
            Index(fields=["event", "status", "paid_at"], name="idx_bkg_evt_status_paid"),
            Index(fields=["user", "created_at"], name="idx_bkg_user_created"),
        ]

    def __str__(self) -> str:
        return f"{self.booking_code} ({self.status})"


class BookingSeat(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACTIVE = "active", "Active"
        CANCELLED = "cancelled", "Cancelled"
        RELEASED = "released", "Released"

    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="booking_seats")
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="booking_seats")
    section = models.ForeignKey(Section, on_delete=models.PROTECT, related_name="booking_seats")
    seat = models.ForeignKey(Seat, on_delete=models.PROTECT, related_name="booking_seats")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)

    base_price_poisha = models.BigIntegerField()
    early_bird_discount_poisha = models.BigIntegerField(default=0)
    allocated_booking_discount_poisha = models.BigIntegerField(default=0)
    net_price_poisha = models.BigIntegerField()
    refund_bps = models.PositiveIntegerField(default=0)
    refund_poisha = models.BigIntegerField(default=0)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "ticketing_booking_seat"
        constraints = [
            UniqueConstraint(fields=["booking", "seat"], name="uniq_booking_seat_pair"),
            # CRITICAL DB-level double-sell guard: at most ONE active sold seat per (event, seat)
            UniqueConstraint(
                fields=["event", "seat"],
                condition=Q(status="active"),
                name="uniq_active_booking_seat_per_event",
            ),
            CheckConstraint(condition=Q(net_price_poisha__gte=0), name="chk_bseat_net_nonneg"),
            CheckConstraint(condition=Q(refund_poisha__gte=0), name="chk_bseat_refund_nonneg"),
        ]
        indexes = [
            Index(fields=["event", "section", "status"], name="idx_bseat_evt_sec_status"),
            Index(fields=["event", "seat", "status"], name="idx_bseat_evt_seat_status"),
        ]


class Ticket(models.Model):
    class Status(models.TextChoices):
        VALID = "valid", "Valid"
        CANCELLED = "cancelled", "Cancelled"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="tickets")
    booking_seat = models.OneToOneField(BookingSeat, on_delete=models.CASCADE, related_name="ticket")
    ticket_code = models.CharField(max_length=40, unique=True)
    qr_payload = models.CharField(max_length=255)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.VALID)
    issued_at = models.DateTimeField(default=get_now)

    class Meta:
        db_table = "ticketing_ticket"
        indexes = [
            Index(fields=["booking", "status"], name="idx_ticket_booking_status"),
        ]


class Payment(models.Model):
    class Status(models.TextChoices):
        INITIATED = "initiated", "Initiated"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        MISMATCH = "mismatch", "Amount Mismatch"
        NEEDS_REFUND = "needs_refund", "Needs Refund"
        REFUNDED = "refunded", "Refunded"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="payments")
    payment_ref = models.CharField(max_length=64, db_index=True)
    provider = models.CharField(max_length=32, default="fake_gateway")
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.INITIATED)
    amount_bdt = models.BigIntegerField()
    expected_bdt = models.BigIntegerField()
    failure_reason = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(default=get_now)
    updated_at = models.DateTimeField(default=get_now)

    class Meta:
        db_table = "ticketing_payment"
        indexes = [
            Index(fields=["booking", "status"], name="idx_payment_booking_status"),
        ]


class WebhookEvent(models.Model):
    """Append-only audit log of every received webhook event."""

    class ProcessingStatus(models.TextChoices):
        PROCESSED = "processed", "Processed"
        DUPLICATE = "duplicate", "Duplicate"
        REJECTED = "rejected", "Rejected"
        MISMATCH = "mismatch", "Amount Mismatch"
        LATE_REFUND = "late_refund", "Late Payment Needs Refund"
        IGNORED_OUT_OF_ORDER = "ignored_out_of_order", "Ignored Out of Order"
        ERROR = "error", "Error"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event_id = models.CharField(max_length=128, null=True, blank=True, unique=True)
    event_type = models.CharField(max_length=64, blank=True, default="")
    payment_ref = models.CharField(max_length=64, blank=True, default="", db_index=True)
    amount_bdt = models.BigIntegerField(null=True, blank=True)
    timestamp_header = models.CharField(max_length=64, blank=True, default="")
    signature_header = models.CharField(max_length=256, blank=True, default="")
    signature_valid = models.BooleanField(default=False)
    timestamp_valid = models.BooleanField(default=False)
    raw_body = models.TextField()
    processing_status = models.CharField(max_length=32, choices=ProcessingStatus.choices)
    processing_note = models.TextField(blank=True, default="")
    received_at = models.DateTimeField(default=get_now, db_index=True)

    class Meta:
        db_table = "ticketing_webhook_event"
        indexes = [
            Index(fields=["payment_ref", "received_at"], name="idx_webhook_payref_time"),
        ]

    def delete(self, *args, **kwargs):
        raise PermissionError("WebhookEvent is append-only and cannot be deleted.")


class TicketJob(models.Model):
    """Transactional outbox record ensuring ticket issuance survives crashes (C3)."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    booking = models.OneToOneField(Booking, on_delete=models.CASCADE, related_name="ticket_job")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING, db_index=True)
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(default=get_now)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "ticketing_ticket_job"


class EventDailyStat(models.Model):
    """Trigger-maintained Asia/Dhaka daily revenue rollup for <1ms 200k-booking reports."""

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="daily_stats")
    business_day = models.DateField()
    booking_count = models.BigIntegerField(default=0)
    revenue_poisha = models.BigIntegerField(default=0)
    refund_poisha = models.BigIntegerField(default=0)

    class Meta:
        db_table = "ticketing_event_daily_stat"
        constraints = [
            UniqueConstraint(fields=["event", "business_day"], name="uniq_event_daily_stat_day"),
        ]


class SectionStat(models.Model):
    """Trigger-maintained per-section occupancy and refund rollup."""

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="section_stats")
    section = models.ForeignKey(Section, on_delete=models.CASCADE, related_name="stats")
    sold_seats = models.BigIntegerField(default=0)
    cancelled_seats = models.BigIntegerField(default=0)
    refund_poisha = models.BigIntegerField(default=0)
    net_revenue_poisha = models.BigIntegerField(default=0)

    class Meta:
        db_table = "ticketing_section_stat"
        constraints = [
            UniqueConstraint(fields=["event", "section"], name="uniq_section_stat_pair"),
        ]
