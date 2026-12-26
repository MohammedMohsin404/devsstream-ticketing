export type UserRole = "customer" | "organizer";

export interface AuthUser {
  id: number;
  email: string;
  full_name: string;
  role: UserRole;
}

export interface EventSummary {
  id: number;
  slug: string;
  title: string;
  subtitle?: string;
  venue_name: string;
  starts_at: string;
  timezone_name: string;
  max_seats_per_booking: number;
  hold_duration_seconds: number;
  total_seats: number;
  is_benchmark: boolean;
}

export interface SectionInfo {
  id: number;
  code: string;
  name: string;
  base_price_poisha: number;
  accent_color: string;
  sort_order: number;
}

export type SeatState = "available" | "held" | "sold";

export interface SeatInfo {
  id: number;
  label: string;
  seat_number: number;
  section_code: string;
  state: SeatState;
  is_mine: boolean;
  expires_at: string | null;
}

export interface RowInfo {
  id: number;
  code: string;
  section_id: number;
  section_code: string;
  sort_order: number;
  seat_count: number;
  seats: SeatInfo[];
}

export interface PromotionInfo {
  code: string;
  name: string;
  kind: string;
  discount_bps: number;
  eligible_section_codes: string[];
  min_seats: number;
  max_discount_poisha: number | null;
  starts_at: string | null;
  ends_at: string | null;
}

export interface CouponInfo {
  code: string;
  description: string;
  discount_bps: number;
  min_subtotal_poisha: number;
  max_discount_poisha: number | null;
  ends_at: string | null;
}

export interface RefundTierInfo {
  min_hours_before_event: number;
  refund_bps: number;
  label: string;
}

export interface EventSeatMapResponse {
  server_now: string;
  version: number;
  event: EventSummary & {
    service_fee_bps: number;
    service_fee_min_poisha: number;
    service_fee_max_poisha: number;
    vat_bps: number;
  };
  sections: SectionInfo[];
  rows: RowInfo[];
  promotions: PromotionInfo[];
  coupons: CouponInfo[];
  refund_tiers: RefundTierInfo[];
}

export interface SeatPriceBreakdown {
  seat_id: number;
  label: string;
  section_code: string;
  row_code: string;
  seat_number: number;
  base_price_poisha: number;
  early_bird_discount_poisha: number;
  post_early_bird_poisha: number;
  allocated_booking_discount_poisha: number;
  net_price_poisha: number;
}

export interface PriceQuote {
  gross_poisha: number;
  early_bird_poisha: number;
  subtotal_poisha: number;
  discount_poisha: number;
  discount_source: string | null;
  discount_source_type: "promotion" | "coupon" | null;
  after_discount_poisha: number;
  service_fee_poisha: number;
  vat_poisha: number;
  payable_raw_poisha: number;
  payable_poisha: number;
  payable_bdt: number;
  applied_coupon_code: string | null;
  coupon_rejected_reason: string | null;
  seats: SeatPriceBreakdown[];
}

export interface HoldResponse {
  hold_id: string;
  event_id: number;
  status: "active" | "converted" | "released" | "expired";
  is_expired?: boolean;
  coupon_code: string | null;
  created_at: string;
  expires_at: string;
  server_now: string;
  remaining_seconds: number;
  pricing: PriceQuote;
  event?: {
    id: number;
    title: string;
    venue_name: string;
    starts_at: string;
    timezone_name: string;
  };
  booking_id?: string | null;
  booking_status?: string | null;
}

export interface ViolationItem {
  rule_id: string;
  seat: string;
  message: string;
}

export interface TicketItem {
  id: string;
  ticket_code: string;
  seat_label: string;
  section_name: string;
  status: "valid" | "cancelled";
  qr_payload: string;
  issued_at: string;
}

export interface BookingSeatItem {
  seat_id: number;
  label: string;
  section_code: string;
  section_name: string;
  status: "pending" | "active" | "cancelled" | "released";
  base_price_poisha: number;
  early_bird_discount_poisha: number;
  allocated_booking_discount_poisha: number;
  net_price_poisha: number;
  refund_bps: number;
  refund_poisha: number;
  cancelled_at: string | null;
}

export interface PaymentItem {
  id: string;
  payment_ref: string;
  status: string;
  amount_bdt: number;
  expected_bdt: number;
  failure_reason: string;
  created_at: string;
}

export interface BookingItem {
  id: string;
  booking_code: string;
  event_id: number;
  event_title: string;
  venue_name: string;
  event_starts_at: string;
  timezone_name: string;
  status:
    | "pending_payment"
    | "paid"
    | "partially_cancelled"
    | "cancelled"
    | "failed"
    | "expired"
    | "needs_refund";
  payment_ref: string;
  coupon_code: string | null;
  gross_poisha: number;
  early_bird_poisha: number;
  subtotal_poisha: number;
  discount_poisha: number;
  discount_source: string | null;
  service_fee_poisha: number;
  vat_poisha: number;
  payable_raw_poisha: number;
  payable_poisha: number;
  payable_bdt: number;
  total_refunded_poisha: number;
  alert_reason: string;
  created_at: string;
  paid_at: string | null;
  cancelled_at: string | null;
  hold_id: string | null;
  hold_expires_at: string | null;
  seats: BookingSeatItem[];
  tickets: TicketItem[];
  payments: PaymentItem[];
}

export interface RefundPreview {
  booking_id: string;
  booking_code: string;
  cancel_at: string;
  event_starts_at: string;
  refund_bps: number;
  refund_percent: number;
  tier_min_hours: number;
  total_refund_poisha: number;
  seats: Array<{
    seat_id: number;
    label: string;
    net_price_poisha: number;
    refund_bps: number;
    refund_poisha: number;
  }>;
}

export interface DailyRevenuePoint {
  date: string;
  booking_count: number;
  revenue_poisha: number;
  revenue_bdt: number;
  refund_poisha: number;
}

export interface SectionOccupancyItem {
  section_id: number;
  code: string;
  name: string;
  base_price_poisha: number;
  capacity: number;
  sold_seats: number;
  cancelled_seats: number;
  occupancy_bps: number;
  occupancy_pct: string;
  refund_poisha: number;
  net_revenue_poisha: number;
}

export interface OrganizerBookingRow {
  id: string;
  booking_code: string;
  status: string;
  payment_ref: string;
  customer_email: string;
  payable_poisha: number;
  payable_bdt: number;
  total_refunded_poisha: number;
  alert_reason: string;
  created_at: string;
  paid_at: string | null;
  seats: string[];
}

export interface OrganizerAlertItem {
  booking_id: string;
  booking_code: string;
  payment_ref: string;
  status: string;
  payable_bdt: number;
  alert_reason: string;
  customer_email: string;
  created_at: string;
}

export interface WebhookLogItem {
  id: string;
  event_id: string | null;
  event_type: string;
  payment_ref: string;
  amount_bdt: number | null;
  signature_valid: boolean;
  timestamp_valid: boolean;
  processing_status: string;
  processing_note: string;
  received_at: string;
}
