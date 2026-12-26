"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Clock,
  Copy,
  CreditCard,
  XCircle,
} from "lucide-react";
import { useAuth } from "@/components/AuthProvider";
import { PriceBreakdownCard } from "@/components/PriceBreakdownCard";
import { StateBanner } from "@/components/StateBanner";
import { ApiError, apiFetch } from "@/lib/api";
import { formatCountdown, formatDhakaDateTime, formatWholeBdt } from "@/lib/money";
import type { BookingItem, HoldResponse } from "@/lib/types";

export default function CheckoutPage() {
  const params = useParams<{ holdId: string }>();
  const holdId = params.holdId;
  const router = useRouter();
  const { user, loading: authLoading } = useAuth();

  const [hold, setHold] = useState<HoldResponse | null>(null);
  const [booking, setBooking] = useState<BookingItem | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [remainingSeconds, setRemainingSeconds] = useState<number>(0);

  const [couponInput, setCouponInput] = useState("");
  const [applyingCoupon, setApplyingCoupon] = useState(false);
  const [couponMsg, setCouponMsg] = useState<string | null>(null);

  const [payingAction, setPayingAction] = useState<string | null>(null);
  const [gatewayLog, setGatewayLog] = useState<string | null>(null);

  // Offset between server clock and browser monotonic clock so countdown tracks SERVER time
  const expiresAtServerMsRef = useRef<number>(0);
  const clockOffsetMsRef = useRef<number>(0);

  const syncClock = useCallback((expiresIso: string, serverNowIso: string) => {
    const exp = new Date(expiresIso).getTime();
    const srv = new Date(serverNowIso).getTime();
    expiresAtServerMsRef.current = exp;
    clockOffsetMsRef.current = srv - Date.now();
    setRemainingSeconds(Math.max(0, Math.floor((exp - srv) / 1000)));
  }, []);

  const loadHold = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiFetch<HoldResponse>(`/api/holds/${holdId}/`);
      setHold(data);
      setCouponInput(data.coupon_code ?? "");
      syncClock(data.expires_at, data.server_now);
      if (data.booking_id) {
        const b = await apiFetch<BookingItem>(`/api/bookings/${data.booking_id}/`);
        setBooking(b);
      }
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        setError("Hold not found or belongs to another account.");
      } else {
        setError(e instanceof Error ? e.message : "Failed to load checkout hold.");
      }
    } finally {
      setLoading(false);
    }
  }, [holdId, syncClock]);

  useEffect(() => {
    if (authLoading) return;
    if (!user) {
      router.push("/login");
      return;
    }
    void loadHold();
  }, [authLoading, user, router, loadHold]);

  // Live 1s countdown synced to server timestamp (survives page refresh)
  useEffect(() => {
    if (!hold || hold.status !== "active") return;
    const id = setInterval(() => {
      const estServerNow = Date.now() + clockOffsetMsRef.current;
      const secs = Math.max(0, Math.floor((expiresAtServerMsRef.current - estServerNow) / 1000));
      setRemainingSeconds(secs);
    }, 500);
    return () => clearInterval(id);
  }, [hold]);

  async function handleApplyCoupon(e: React.FormEvent) {
    e.preventDefault();
    if (!hold) return;
    setApplyingCoupon(true);
    setCouponMsg(null);
    try {
      const updated = await apiFetch<HoldResponse>(`/api/holds/${hold.hold_id}/coupon/`, {
        method: "POST",
        body: JSON.stringify({ coupon_code: couponInput.trim() || null }),
      });
      setHold(updated);
      syncClock(updated.expires_at, updated.server_now);
      setCouponMsg(
        updated.pricing.applied_coupon_code
          ? `Coupon ${updated.pricing.applied_coupon_code} applied!`
          : updated.pricing.coupon_rejected_reason || "Coupon updated."
      );
    } catch (err) {
      setCouponMsg(err instanceof Error ? err.message : "Could not apply coupon.");
    } finally {
      setApplyingCoupon(false);
    }
  }

  async function handleStartPayment() {
    if (!hold) return;
    setError(null);
    try {
      const created = await apiFetch<BookingItem>("/api/bookings/", {
        method: "POST",
        body: JSON.stringify({
          hold_id: hold.hold_id,
          coupon_code: couponInput.trim() || null,
        }),
      });
      setBooking(created);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to start checkout.");
    }
  }

  async function handleGatewayAction(
    action: "succeed" | "fail" | "succeed_twice" | "succeed_late"
  ) {
    if (!booking) return;
    setPayingAction(action);
    setGatewayLog(null);
    setError(null);
    try {
      const res = await apiFetch<{
        gateway: { action: string; deliveries: Array<Record<string, unknown>> };
        booking: BookingItem;
      }>(`/api/bookings/${booking.id}/pay/`, {
        method: "POST",
        body: JSON.stringify({ action }),
      });
      setBooking(res.booking);
      setGatewayLog(
        `Webhook delivered (${res.gateway.deliveries.length}×): ${JSON.stringify(
          res.gateway.deliveries.map((d) => d.status)
        )}`
      );
      if (res.booking.status === "paid") {
        setHold((prev) => (prev ? { ...prev, status: "converted" } : prev));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Gateway simulation failed.");
    } finally {
      setPayingAction(null);
    }
  }

  async function handleReleaseHold() {
    if (!hold) return;
    try {
      await apiFetch(`/api/holds/${hold.hold_id}/`, { method: "DELETE" });
      router.push("/");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not release hold.");
    }
  }

  if (loading || authLoading) {
    return <StateBanner variant="loading" title="Loading checkout..." message="Syncing hold timer and locked price breakdown from server." />;
  }

  if (error && !hold) {
    return (
      <StateBanner
        variant="error"
        title="Checkout unavailable"
        message={error}
        action={
          <Link href="/" className="rounded-lg bg-red-700 px-3 py-1.5 text-sm font-semibold text-white">
            Back to Seat Map
          </Link>
        }
      />
    );
  }

  if (!hold) return null;

  const isExpired =
    hold.status === "expired" ||
    hold.is_expired ||
    (hold.status === "active" && remainingSeconds <= 0 && booking?.status !== "paid");

  return (
    <div className="mx-auto max-w-4xl space-y-5">
      <Link
        href="/"
        className="inline-flex items-center gap-1.5 text-sm font-semibold text-blue-700 hover:underline"
      >
        <ArrowLeft className="h-4 w-4" aria-hidden="true" />
        Back to seat map
      </Link>

      <div className="flex flex-col gap-3 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:flex-row sm:items-center sm:justify-between sm:p-6">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Checkout</h1>
          {hold.event && (
            <p className="mt-1 text-sm text-slate-600">
              {hold.event.title} · {formatDhakaDateTime(hold.event.starts_at, hold.event.timezone_name)}
            </p>
          )}
          <p className="mt-1 text-xs text-slate-500">
            Hold ID: <code className="font-mono">{hold.hold_id}</code> · Prices locked at{" "}
            {formatDhakaDateTime(hold.created_at)}
          </p>
        </div>

        {hold.status === "active" && !isExpired && booking?.status !== "paid" && (
          <div
            className={`inline-flex items-center gap-2 rounded-xl border px-4 py-2 font-mono text-lg font-bold tabular-nums ${
              remainingSeconds <= 60
                ? "border-rose-300 bg-rose-50 text-rose-800"
                : "border-blue-200 bg-blue-50 text-blue-900"
            }`}
            aria-live="polite"
            aria-label={`Hold expires in ${formatCountdown(remainingSeconds)}`}
          >
            <Clock className="h-5 w-5" aria-hidden="true" />
            {formatCountdown(remainingSeconds)}
          </div>
        )}
      </div>

      {isExpired && booking?.status !== "paid" && booking?.status !== "needs_refund" && (
        <StateBanner
          variant="expired"
          title="Your seat hold has expired"
          message="These seats have been immediately released so other buyers can book them. Please return to the seat map to pick available seats again."
          action={
            <Link
              href="/"
              className="rounded-lg bg-rose-700 px-3 py-2 text-sm font-semibold text-white hover:bg-rose-800"
            >
              Choose seats again
            </Link>
          }
        />
      )}

      {error && <StateBanner variant="error" title="Action failed" message={error} />}

      {booking?.status === "paid" && (
        <div
          role="status"
          className="rounded-2xl border border-emerald-300 bg-emerald-50 p-5 text-emerald-950"
        >
          <div className="flex items-start gap-3">
            <CheckCircle2 className="mt-0.5 h-6 w-6 shrink-0 text-emerald-700" aria-hidden="true" />
            <div>
              <h2 className="text-base font-bold">Payment verified via webhook — Booking confirmed!</h2>
              <p className="mt-1 text-sm">
                Booking <code className="font-mono font-bold">{booking.booking_code}</code> is paid (
                {formatWholeBdt(booking.payable_bdt)}). Your tickets are issued asynchronously by the Redis worker.
              </p>
              <div className="mt-3 flex flex-wrap gap-2">
                <Link
                  href="/bookings"
                  className="rounded-lg bg-emerald-700 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-800"
                >
                  View My Tickets
                </Link>
                <button
                  type="button"
                  onClick={() => void handleGatewayAction("fail")}
                  disabled={payingAction !== null}
                  className="rounded-lg border border-emerald-700 bg-white px-3 py-2 text-xs font-semibold text-emerald-900 hover:bg-emerald-100"
                >
                  Test TC-17: Send late payment.failed
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {booking?.status === "needs_refund" && (
        <div
          role="alert"
          className="rounded-2xl border border-amber-400 bg-amber-50 p-5 text-amber-950"
        >
          <div className="flex items-start gap-3">
            <AlertTriangle className="mt-0.5 h-6 w-6 shrink-0 text-amber-700" aria-hidden="true" />
            <div>
              <h2 className="text-base font-bold">Late payment recorded — Refund required</h2>
              <p className="mt-1 text-sm">{booking.alert_reason}</p>
              <Link
                href="/bookings"
                className="mt-3 inline-block rounded-lg bg-amber-800 px-4 py-2 text-sm font-semibold text-white"
              >
                View in My Bookings
              </Link>
            </div>
          </div>
        </div>
      )}

      {booking?.status === "failed" && (
        <StateBanner
          variant="error"
          title="Payment failed"
          message="The gateway reported a failed payment and your held seats have been released."
          action={
            <Link href="/" className="rounded-lg bg-red-700 px-3 py-2 text-sm font-semibold text-white">
              Return to Seat Map
            </Link>
          }
        />
      )}

      <div className="grid grid-cols-1 gap-5 md:grid-cols-12">
        <div className="space-y-4 md:col-span-7">
          {/* Seats held */}
          <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
            <h2 className="text-sm font-bold text-slate-900">Held Seats</h2>
            <div className="mt-3 divide-y divide-slate-100">
              {hold.pricing.seats.map((s) => (
                <div key={s.seat_id} className="flex items-center justify-between py-2 text-sm">
                  <div>
                    <span className="font-mono font-bold text-slate-900">{s.label}</span>
                    <span className="ml-2 text-xs text-slate-600">{s.section_code}</span>
                  </div>
                  <div className="text-right font-mono tabular-nums">
                    <span className="text-slate-900">৳{(s.net_price_poisha / 100).toFixed(2)}</span>
                    {s.early_bird_discount_poisha > 0 && (
                      <span className="ml-2 text-[11px] text-emerald-700">
                        (EB -৳{(s.early_bird_discount_poisha / 100).toFixed(2)})
                      </span>
                    )}
                  </div>
                </div>
              ))}
            </div>

            {!booking && !isExpired && hold.status === "active" && (
              <form onSubmit={handleApplyCoupon} className="mt-4 flex flex-col gap-2 border-t border-slate-100 pt-4 sm:flex-row">
                <input
                  type="text"
                  value={couponInput}
                  onChange={(e) => setCouponInput(e.target.value.toUpperCase())}
                  placeholder="Coupon code (e.g. STAGE15)"
                  aria-label="Coupon code"
                  className="flex-1 rounded-lg border border-slate-300 px-3 py-2 font-mono text-sm uppercase text-slate-900"
                />
                <button
                  type="submit"
                  disabled={applyingCoupon}
                  className="rounded-lg border border-slate-300 bg-slate-50 px-4 py-2 text-sm font-semibold text-slate-900 hover:bg-slate-100"
                >
                  {applyingCoupon ? "Applying..." : "Apply"}
                </button>
              </form>
            )}
            {couponMsg && (
              <p role="status" className="mt-2 text-xs font-medium text-slate-700">
                {couponMsg}
              </p>
            )}
          </section>

          {/* Fake Payment Gateway (Appendix C — 4 mandatory buttons) */}
          <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
            <div className="flex items-center gap-2">
              <CreditCard className="h-5 w-5 text-blue-700" aria-hidden="true" />
              <h2 className="text-sm font-bold text-slate-900">Fake Payment Gateway (Appendix C)</h2>
            </div>
            <p className="mt-1 text-xs text-slate-600">
              No real card data is used. Every button signs a real HMAC-SHA256 webhook and delivers it to{" "}
              <code className="font-mono">POST /webhooks/payment</code>.
            </p>

            {!booking ? (
              <div className="mt-4 flex flex-wrap gap-3">
                <button
                  type="button"
                  disabled={isExpired || hold.status !== "active"}
                  onClick={handleStartPayment}
                  className="rounded-xl bg-blue-700 px-5 py-2.5 text-sm font-bold text-white hover:bg-blue-800 disabled:bg-slate-300 disabled:text-slate-600"
                >
                  Proceed to Fake Payment ({formatWholeBdt(hold.pricing.payable_bdt)})
                </button>
                {hold.status === "active" && !isExpired && (
                  <button
                    type="button"
                    onClick={handleReleaseHold}
                    className="rounded-xl border border-slate-300 px-4 py-2.5 text-sm font-semibold text-slate-700 hover:bg-slate-50"
                  >
                    Release Hold
                  </button>
                )}
              </div>
            ) : (
              <div className="mt-4 space-y-3">
                <p className="text-xs text-slate-700">
                  Booking: <code className="font-mono font-bold">{booking.booking_code}</code> · Payment Ref:{" "}
                  <code className="font-mono font-bold">{booking.payment_ref}</code> · Status:{" "}
                  <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono font-bold uppercase">
                    {booking.status}
                  </span>
                </p>

                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  <button
                    type="button"
                    disabled={payingAction !== null}
                    onClick={() => void handleGatewayAction("succeed")}
                    className="inline-flex items-center justify-center gap-2 rounded-xl bg-emerald-700 px-4 py-2.5 text-sm font-bold text-white hover:bg-emerald-800 disabled:opacity-60"
                  >
                    <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                    Succeed
                  </button>
                  <button
                    type="button"
                    disabled={payingAction !== null}
                    onClick={() => void handleGatewayAction("fail")}
                    className="inline-flex items-center justify-center gap-2 rounded-xl bg-red-700 px-4 py-2.5 text-sm font-bold text-white hover:bg-red-800 disabled:opacity-60"
                  >
                    <XCircle className="h-4 w-4" aria-hidden="true" />
                    Fail
                  </button>
                  <button
                    type="button"
                    disabled={payingAction !== null}
                    onClick={() => void handleGatewayAction("succeed_twice")}
                    className="inline-flex items-center justify-center gap-2 rounded-xl border-2 border-blue-700 bg-blue-50 px-4 py-2.5 text-sm font-bold text-blue-900 hover:bg-blue-100 disabled:opacity-60"
                  >
                    <Copy className="h-4 w-4" aria-hidden="true" />
                    Succeed & send webhook twice
                  </button>
                  <button
                    type="button"
                    disabled={payingAction !== null}
                    onClick={() => void handleGatewayAction("succeed_late")}
                    className="inline-flex items-center justify-center gap-2 rounded-xl border-2 border-amber-700 bg-amber-50 px-4 py-2.5 text-sm font-bold text-amber-950 hover:bg-amber-100 disabled:opacity-60"
                  >
                    <Clock className="h-4 w-4" aria-hidden="true" />
                    Succeed after 9 min (hook)
                  </button>
                </div>

                {gatewayLog && (
                  <p
                    role="status"
                    className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 font-mono text-xs text-slate-800"
                  >
                    {gatewayLog}
                  </p>
                )}
              </div>
            )}
          </section>
        </div>

        <div className="md:col-span-5">
          <PriceBreakdownCard quote={hold.pricing} title="Locked Price Breakdown" />
        </div>
      </div>
    </div>
  );
}
