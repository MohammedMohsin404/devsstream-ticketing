"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { QrCode, RefreshCw, Ticket, Undo2 } from "lucide-react";
import { useAuth } from "@/components/AuthProvider";
import { StateBanner } from "@/components/StateBanner";
import { apiFetch } from "@/lib/api";
import { formatDhakaDateTime, formatPoisha, formatWholeBdt } from "@/lib/money";
import type { BookingItem, RefundPreview } from "@/lib/types";

const STATUS_BADGE: Record<string, string> = {
  paid: "bg-emerald-100 text-emerald-900 border-emerald-300",
  partially_cancelled: "bg-amber-100 text-amber-900 border-amber-300",
  cancelled: "bg-slate-200 text-slate-800 border-slate-300",
  pending_payment: "bg-blue-100 text-blue-900 border-blue-300",
  failed: "bg-red-100 text-red-900 border-red-300",
  expired: "bg-slate-200 text-slate-700 border-slate-300",
  needs_refund: "bg-rose-100 text-rose-900 border-rose-300",
};

export default function MyBookingsPage() {
  const router = useRouter();
  const { user, loading: authLoading } = useAuth();
  const [bookings, setBookings] = useState<BookingItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [selectedSeats, setSelectedSeats] = useState<Record<string, string[]>>({});
  const [preview, setPreview] = useState<RefundPreview | null>(null);
  const [busyBookingId, setBusyBookingId] = useState<string | null>(null);
  const [actionMsg, setActionMsg] = useState<string | null>(null);

  const loadBookings = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiFetch<{ bookings: BookingItem[] }>("/api/bookings/");
      setBookings(data.bookings);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load bookings.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (authLoading) return;
    if (!user) {
      router.push("/login");
      return;
    }
    void loadBookings();
  }, [authLoading, user, router, loadBookings]);

  function toggleSeatForCancel(bookingId: string, label: string) {
    setPreview(null);
    setSelectedSeats((prev) => {
      const current = prev[bookingId] ?? [];
      const next = current.includes(label)
        ? current.filter((l) => l !== label)
        : [...current, label];
      return { ...prev, [bookingId]: next };
    });
  }

  async function handlePreviewRefund(bookingId: string) {
    setBusyBookingId(bookingId);
    setActionMsg(null);
    setError(null);
    try {
      const seats = selectedSeats[bookingId] ?? [];
      const res = await apiFetch<RefundPreview>(`/api/bookings/${bookingId}/cancel-preview/`, {
        method: "POST",
        body: JSON.stringify({ seats: seats.length > 0 ? seats : null }),
      });
      setPreview(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not calculate refund preview.");
    } finally {
      setBusyBookingId(null);
    }
  }

  async function handleConfirmCancel(bookingId: string) {
    setBusyBookingId(bookingId);
    setActionMsg(null);
    setError(null);
    try {
      const seats = selectedSeats[bookingId] ?? [];
      const res = await apiFetch<{
        booking_code: string;
        cancelled_seats: string[];
        refund_poisha: number;
        refund_percent: number;
      }>(`/api/bookings/${bookingId}/cancel/`, {
        method: "POST",
        body: JSON.stringify({ seats: seats.length > 0 ? seats : null }),
      });
      setPreview(null);
      setSelectedSeats((prev) => ({ ...prev, [bookingId]: [] }));
      setActionMsg(
        `Cancelled ${res.cancelled_seats.join(", ")} on ${res.booking_code} (${res.refund_percent}% tier — refund ${formatPoisha(
          res.refund_poisha
        )}). Seats are immediately back on sale.`
      );
      await loadBookings();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Cancellation failed.");
    } finally {
      setBusyBookingId(null);
    }
  }

  if (loading || authLoading) {
    return <StateBanner variant="loading" title="Loading your bookings..." />;
  }

  return (
    <div className="mx-auto max-w-5xl space-y-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">My Bookings</h1>
          <p className="text-sm text-slate-600">
            View verified tickets, check refund tiers, and cancel individual seats or whole bookings.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadBookings()}
          className="inline-flex items-center gap-1.5 self-start rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50"
        >
          <RefreshCw className="h-4 w-4" aria-hidden="true" />
          Refresh
        </button>
      </div>

      {actionMsg && (
        <div role="status" className="rounded-xl border border-emerald-300 bg-emerald-50 p-4 text-sm font-medium text-emerald-900">
          {actionMsg}
        </div>
      )}
      {error && <StateBanner variant="error" title="Error" message={error} />}

      {bookings.length === 0 ? (
        <StateBanner
          variant="empty"
          title="No bookings yet"
          message="Head to the live seat map to pick seats and reserve them for checkout."
          action={
            <Link href="/" className="rounded-lg bg-blue-700 px-4 py-2 text-sm font-semibold text-white">
              Browse Seat Map
            </Link>
          }
        />
      ) : (
        <div className="space-y-5">
          {bookings.map((b) => {
            const activeSeats = b.seats.filter((s) => s.status === "active");
            const canCancel = b.status === "paid" || b.status === "partially_cancelled";
            const chosen = selectedSeats[b.id] ?? [];
            const showPreview = preview && preview.booking_id === b.id;

            return (
              <article
                key={b.id}
                className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm"
              >
                <div className="flex flex-col gap-3 border-b border-slate-100 bg-slate-50 p-4 sm:flex-row sm:items-center sm:justify-between">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-base font-bold text-slate-900">{b.booking_code}</span>
                      <span
                        className={`rounded-full border px-2.5 py-0.5 text-xs font-bold uppercase ${
                          STATUS_BADGE[b.status] ?? "bg-slate-100 text-slate-800 border-slate-300"
                        }`}
                      >
                        {b.status.replace(/_/g, " ")}
                      </span>
                    </div>
                    <p className="mt-1 text-sm font-medium text-slate-800">
                      {b.event_title} · {formatDhakaDateTime(b.event_starts_at, b.timezone_name)}
                    </p>
                  </div>
                  <div className="text-left sm:text-right">
                    <p className="font-mono text-lg font-bold text-slate-900">{formatWholeBdt(b.payable_bdt)}</p>
                    {b.total_refunded_poisha > 0 && (
                      <p className="font-mono text-xs font-semibold text-amber-800">
                        Refunded: {formatPoisha(b.total_refunded_poisha)}
                      </p>
                    )}
                  </div>
                </div>

                <div className="space-y-4 p-4">
                  {b.alert_reason && (
                    <p role="alert" className="rounded-xl border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-950">
                      {b.alert_reason}
                    </p>
                  )}

                  {b.status === "pending_payment" && b.hold_id && (
                    <div className="flex items-center justify-between rounded-xl border border-blue-200 bg-blue-50 px-4 py-3 text-sm text-blue-900">
                      <span>Payment not yet confirmed via webhook.</span>
                      <Link
                        href={`/checkout/${b.hold_id}`}
                        className="rounded-lg bg-blue-700 px-3 py-1.5 text-xs font-bold text-white"
                      >
                        Open Checkout
                      </Link>
                    </div>
                  )}

                  {/* Seats table */}
                  <div className="overflow-x-auto">
                    <table className="w-full min-w-[460px] text-left text-xs sm:text-sm">
                      <thead className="border-b border-slate-200 text-slate-600">
                        <tr>
                          {canCancel && <th className="py-2 pr-2">Select</th>}
                          <th className="py-2 pr-3">Seat</th>
                          <th className="py-2 pr-3">Section</th>
                          <th className="py-2 pr-3">Status</th>
                          <th className="py-2 pr-3 text-right">Net Price</th>
                          <th className="py-2 text-right">Refund</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {b.seats.map((s) => (
                          <tr key={s.seat_id}>
                            {canCancel && (
                              <td className="py-2 pr-2">
                                {s.status === "active" ? (
                                  <input
                                    type="checkbox"
                                    checked={chosen.includes(s.label)}
                                    onChange={() => toggleSeatForCancel(b.id, s.label)}
                                    aria-label={`Select seat ${s.label} to cancel`}
                                    className="h-4 w-4 rounded border-slate-400 text-blue-700"
                                  />
                                ) : (
                                  <span className="text-slate-400">—</span>
                                )}
                              </td>
                            )}
                            <td className="py-2 pr-3 font-mono font-bold text-slate-900">{s.label}</td>
                            <td className="py-2 pr-3 text-slate-700">{s.section_name}</td>
                            <td className="py-2 pr-3 uppercase text-slate-700">{s.status}</td>
                            <td className="py-2 pr-3 text-right font-mono tabular-nums">
                              {formatPoisha(s.net_price_poisha)}
                            </td>
                            <td className="py-2 text-right font-mono tabular-nums text-amber-800">
                              {s.refund_poisha > 0 ? formatPoisha(s.refund_poisha) : "—"}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>

                  {/* Refund Tier Preview & Cancel Controls */}
                  {canCancel && activeSeats.length > 0 && (
                    <div className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <p className="text-xs text-slate-700">
                          {chosen.length > 0
                            ? `Selected for cancellation: ${chosen.join(", ")}`
                            : "Select specific seats above, or preview cancelling all remaining seats."}
                        </p>
                        <button
                          type="button"
                          disabled={busyBookingId === b.id}
                          onClick={() => void handlePreviewRefund(b.id)}
                          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-400 bg-white px-3 py-1.5 text-xs font-semibold text-slate-900 hover:bg-slate-100"
                        >
                          <Undo2 className="h-3.5 w-3.5" aria-hidden="true" />
                          Preview Refund ({chosen.length > 0 ? `${chosen.length} seat${chosen.length > 1 ? "s" : ""}` : "all"})
                        </button>
                      </div>

                      {showPreview && (
                        <div className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-xs text-amber-950">
                          <p className="font-bold">
                            Refund tier: {preview.refund_percent}% of seat net price (service fee & VAT are non-refundable)
                          </p>
                          <p className="mt-1 font-mono text-sm font-bold">
                            Estimated refund: {formatPoisha(preview.total_refund_poisha)}
                          </p>
                          <div className="mt-2 flex flex-wrap gap-2">
                            <button
                              type="button"
                              disabled={busyBookingId === b.id}
                              onClick={() => void handleConfirmCancel(b.id)}
                              className="rounded-lg bg-red-700 px-3 py-1.5 text-xs font-bold text-white hover:bg-red-800"
                            >
                              Confirm Cancellation
                            </button>
                            <button
                              type="button"
                              onClick={() => setPreview(null)}
                              className="rounded-lg border border-amber-400 bg-white px-3 py-1.5 text-xs font-semibold text-amber-900"
                            >
                              Keep Seats
                            </button>
                          </div>
                        </div>
                      )}
                    </div>
                  )}

                  {/* Issued Tickets */}
                  {b.tickets.length > 0 && (
                    <div className="space-y-2 border-t border-slate-100 pt-3">
                      <h3 className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wide text-slate-600">
                        <Ticket className="h-4 w-4 text-blue-700" aria-hidden="true" />
                        Issued Tickets ({b.tickets.length})
                      </h3>
                      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                        {b.tickets.map((t) => (
                          <div
                            key={t.id}
                            className={`flex items-center justify-between rounded-xl border p-3 text-xs ${
                              t.status === "valid"
                                ? "border-emerald-200 bg-emerald-50/50"
                                : "border-slate-200 bg-slate-100 opacity-70"
                            }`}
                          >
                            <div className="min-w-0">
                              <p className="font-mono font-bold text-slate-900">{t.seat_label} · {t.status.toUpperCase()}</p>
                              <p className="truncate font-mono text-[11px] text-slate-600">{t.ticket_code}</p>
                            </div>
                            <QrCode className="h-7 w-7 shrink-0 text-slate-700" aria-hidden="true" />
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}
