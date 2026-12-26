"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  AlertTriangle,
  BarChart3,
  ChevronRight,
  RefreshCw,
  Search,
  ShieldAlert,
} from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { useAuth } from "@/components/AuthProvider";
import { StateBanner } from "@/components/StateBanner";
import { ApiError, apiFetch } from "@/lib/api";
import { formatDhakaDateTime, formatPoisha, formatWholeBdt } from "@/lib/money";
import type {
  DailyRevenuePoint,
  EventSummary,
  OrganizerAlertItem,
  OrganizerBookingRow,
  SectionOccupancyItem,
  WebhookLogItem,
} from "@/lib/types";

export default function OrganizerDashboardPage() {
  const { user, loading: authLoading } = useAuth();
  const [events, setEvents] = useState<EventSummary[]>([]);
  const [eventId, setEventId] = useState<number | null>(null);

  const [daily, setDaily] = useState<{
    timezone: string;
    total_bookings: number;
    total_revenue_poisha: number;
    total_refund_poisha: number;
    days: DailyRevenuePoint[];
  } | null>(null);
  const [sections, setSections] = useState<{
    total_capacity: number;
    total_sold: number;
    total_occupancy_pct: string;
    total_refund_poisha: number;
    sections: SectionOccupancyItem[];
  } | null>(null);
  const [alerts, setAlerts] = useState<OrganizerAlertItem[]>([]);
  const [webhookLogs, setWebhookLogs] = useState<WebhookLogItem[]>([]);

  const [bookings, setBookings] = useState<OrganizerBookingRow[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [cursorHistory, setCursorHistory] = useState<Array<string | null>>([]);
  const [currentCursor, setCurrentCursor] = useState<string | null>(null);
  const [emailSearch, setEmailSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [forbidden, setForbidden] = useState(false);

  useEffect(() => {
    if (authLoading) return;
    if (!user) {
      setLoading(false);
      return;
    }
    let cancelled = false;
    async function loadEvents() {
      try {
        const res = await apiFetch<{ events: EventSummary[] }>("/api/organizer/events/");
        if (cancelled) return;
        setEvents(res.events);
        if (res.events[0]) setEventId(res.events[0].id);
        else setLoading(false);
      } catch (e) {
        if (!cancelled) {
          if (e instanceof ApiError && e.status === 403) setForbidden(true);
          else setError(e instanceof Error ? e.message : "Failed to load organizer events.");
          setLoading(false);
        }
      }
    }
    void loadEvents();
    return () => {
      cancelled = true;
    };
  }, [authLoading, user]);

  const loadReports = useCallback(async (id: number) => {
    setLoading(true);
    setError(null);
    try {
      const [dRes, sRes, aRes] = await Promise.all([
        apiFetch<NonNullable<typeof daily>>(`/api/organizer/events/${id}/reports/daily/`),
        apiFetch<NonNullable<typeof sections>>(`/api/organizer/events/${id}/reports/sections/`),
        apiFetch<{ alerts: OrganizerAlertItem[]; webhook_events: WebhookLogItem[] }>(
          `/api/organizer/events/${id}/alerts/`
        ),
      ]);
      setDaily(dRes);
      setSections(sRes);
      setAlerts(aRes.alerts);
      setWebhookLogs(aRes.webhook_events);
    } catch (e) {
      if (e instanceof ApiError && e.status === 403) setForbidden(true);
      else setError(e instanceof Error ? e.message : "Failed to load reports.");
    } finally {
      setLoading(false);
    }
  }, []);

  const loadBookings = useCallback(
    async (id: number, cursor: string | null, q: string, st: string) => {
      const qs = new URLSearchParams({ limit: "20" });
      if (cursor) qs.set("cursor", cursor);
      if (q.trim()) qs.set("email", q.trim());
      if (st) qs.set("status", st);
      try {
        const res = await apiFetch<{
          results: OrganizerBookingRow[];
          next_cursor: string | null;
        }>(`/api/organizer/events/${id}/reports/bookings/?${qs.toString()}`);
        setBookings(res.results);
        setNextCursor(res.next_cursor);
      } catch (e) {
        setError(e instanceof Error ? e.message : "Failed to load bookings list.");
      }
    },
    []
  );

  useEffect(() => {
    if (eventId === null) return;
    setCurrentCursor(null);
    setCursorHistory([]);
    void loadReports(eventId);
    void loadBookings(eventId, null, emailSearch, statusFilter);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [eventId]);

  if (authLoading) {
    return <StateBanner variant="loading" title="Checking organizer access..." />;
  }

  if (!user) {
    return (
      <StateBanner
        variant="empty"
        title="Sign in required"
        message="Please sign in with an organizer account to view sales reports and webhook alerts."
        action={
          <Link href="/login" className="rounded-lg bg-blue-700 px-4 py-2 text-sm font-semibold text-white">
            Sign in
          </Link>
        }
      />
    );
  }

  if (forbidden || user.role !== "organizer") {
    return (
      <StateBanner
        variant="error"
        title="Access denied (403)"
        message="Organizer reports are restricted to organizer accounts. Customers cannot view organizer analytics."
        action={
          <Link href="/" className="rounded-lg bg-red-700 px-4 py-2 text-sm font-semibold text-white">
            Back to Seat Map
          </Link>
        }
      />
    );
  }

  function handleSearchSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!eventId) return;
    setCurrentCursor(null);
    setCursorHistory([]);
    void loadBookings(eventId, null, emailSearch, statusFilter);
  }

  function handleNextPage() {
    if (!eventId || !nextCursor) return;
    setCursorHistory((prev) => [...prev, currentCursor]);
    setCurrentCursor(nextCursor);
    void loadBookings(eventId, nextCursor, emailSearch, statusFilter);
  }

  function handlePrevPage() {
    if (!eventId || cursorHistory.length === 0) return;
    const prev = cursorHistory[cursorHistory.length - 1] ?? null;
    setCursorHistory((h) => h.slice(0, -1));
    setCurrentCursor(prev);
    void loadBookings(eventId, prev, emailSearch, statusFilter);
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <div className="flex items-center gap-2">
            <BarChart3 className="h-6 w-6 text-blue-700" aria-hidden="true" />
            <h1 className="text-2xl font-bold text-slate-900">Organizer Dashboard</h1>
          </div>
          <p className="text-sm text-slate-600">
            Business-day revenue in <code className="font-mono font-semibold">Asia/Dhaka</code>, occupancy, refunds, and cursor-paginated bookings.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {events.length > 0 && (
            <select
              aria-label="Select event"
              value={eventId ?? ""}
              onChange={(e) => setEventId(Number(e.target.value))}
              className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-900"
            >
              {events.map((ev) => (
                <option key={ev.id} value={ev.id}>
                  {ev.title}
                </option>
              ))}
            </select>
          )}
          <button
            type="button"
            onClick={() => {
              if (eventId) {
                void loadReports(eventId);
                void loadBookings(eventId, currentCursor, emailSearch, statusFilter);
              }
            }}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50"
          >
            <RefreshCw className="h-4 w-4" aria-hidden="true" />
            Refresh
          </button>
        </div>
      </div>

      {error && <StateBanner variant="error" title="Report error" message={error} />}
      {loading && <StateBanner variant="loading" title="Loading organizer metrics..." />}

      {/* KPI Cards */}
      {daily && sections && (
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
            <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">Total Revenue</p>
            <p className="mt-1 font-mono text-xl font-bold text-slate-900 sm:text-2xl">
              {formatPoisha(daily.total_revenue_poisha, { decimals: false })}
            </p>
          </div>
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
            <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">Paid Bookings</p>
            <p className="mt-1 font-mono text-xl font-bold text-slate-900 sm:text-2xl">
              {daily.total_bookings.toLocaleString("en-US")}
            </p>
          </div>
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
            <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">Occupancy</p>
            <p className="mt-1 font-mono text-xl font-bold text-blue-800 sm:text-2xl">
              {sections.total_occupancy_pct}%
            </p>
            <p className="text-[11px] text-slate-600">
              {sections.total_sold.toLocaleString("en-US")} / {sections.total_capacity.toLocaleString("en-US")} seats
            </p>
          </div>
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
            <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">Total Refunds</p>
            <p className="mt-1 font-mono text-xl font-bold text-amber-800 sm:text-2xl">
              {formatPoisha(sections.total_refund_poisha)}
            </p>
          </div>
        </div>
      )}

      {/* Daily Revenue Chart */}
      {daily && (
        <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
          <h2 className="text-sm font-bold text-slate-900">
            Daily Revenue (BDT) — {daily.timezone} (includes zero-sale days)
          </h2>
          {daily.days.length === 0 ? (
            <p className="mt-4 text-sm text-slate-600">No sales recorded in this date window yet.</p>
          ) : (
            <div className="mt-4 h-64 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={daily.days}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis dataKey="date" tick={{ fontSize: 11, fill: "#334155" }} />
                  <YAxis tick={{ fontSize: 11, fill: "#334155" }} />
                  <Tooltip
                    formatter={(value: number) => [`৳${Number(value).toLocaleString("en-US")}`, "Revenue"]}
                  />
                  <Bar dataKey="revenue_bdt" fill="#1d4ed8" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </section>
      )}

      {/* Section Occupancy & Refunds */}
      {sections && (
        <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
          <h2 className="text-sm font-bold text-slate-900">Per-Section Occupancy & Refunds</h2>
          <div className="mt-3 overflow-x-auto">
            <table className="w-full min-w-[520px] text-left text-xs sm:text-sm">
              <thead className="border-b border-slate-200 text-slate-600">
                <tr>
                  <th className="py-2 pr-3">Section</th>
                  <th className="py-2 pr-3 text-right">Base Price</th>
                  <th className="py-2 pr-3 text-right">Sold</th>
                  <th className="py-2 pr-3 text-right">Capacity</th>
                  <th className="py-2 pr-3 text-right">Occupancy %</th>
                  <th className="py-2 text-right">Refunds</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {sections.sections.map((s) => (
                  <tr key={s.section_id}>
                    <td className="py-2.5 pr-3 font-semibold text-slate-900">
                      {s.name} <span className="ml-1 font-mono text-xs text-slate-500">({s.code})</span>
                    </td>
                    <td className="py-2.5 pr-3 text-right font-mono">{formatPoisha(s.base_price_poisha, { decimals: false })}</td>
                    <td className="py-2.5 pr-3 text-right font-mono">{s.sold_seats.toLocaleString("en-US")}</td>
                    <td className="py-2.5 pr-3 text-right font-mono">{s.capacity.toLocaleString("en-US")}</td>
                    <td className="py-2.5 pr-3 text-right font-mono font-bold text-blue-800">{s.occupancy_pct}%</td>
                    <td className="py-2.5 text-right font-mono text-amber-800">{formatPoisha(s.refund_poisha)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* Alerts (Mismatches & Late Payments) */}
      <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
        <h2 className="flex items-center gap-2 text-sm font-bold text-slate-900">
          <ShieldAlert className="h-4 w-4 text-amber-700" aria-hidden="true" />
          Payment Alerts & Exceptions ({alerts.length})
        </h2>
        {alerts.length === 0 ? (
          <p className="mt-2 text-sm text-slate-600">No amount mismatches or late-payment refund alerts.</p>
        ) : (
          <div className="mt-3 space-y-2">
            {alerts.map((a) => (
              <div
                key={a.booking_id}
                className="flex flex-col gap-1 rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs text-amber-950 sm:flex-row sm:items-center sm:justify-between"
              >
                <div className="flex items-start gap-2">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" aria-hidden="true" />
                  <div>
                    <p className="font-mono font-bold">
                      {a.booking_code} · {a.payment_ref} · {a.customer_email}
                    </p>
                    <p className="mt-0.5">{a.alert_reason}</p>
                  </div>
                </div>
                <span className="font-mono font-bold">{formatWholeBdt(a.payable_bdt)}</span>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Searchable, Cursor-Paginated Bookings List */}
      <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <h2 className="text-sm font-bold text-slate-900">Bookings (Keyset Cursor Paginated)</h2>
          <form onSubmit={handleSearchSubmit} className="flex flex-wrap gap-2">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-slate-400" aria-hidden="true" />
              <input
                type="text"
                value={emailSearch}
                onChange={(e) => setEmailSearch(e.target.value)}
                placeholder="Search email..."
                aria-label="Search bookings by email"
                className="rounded-lg border border-slate-300 py-1.5 pl-8 pr-3 text-sm text-slate-900"
              />
            </div>
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              aria-label="Filter by status"
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900"
            >
              <option value="">All statuses</option>
              <option value="paid">Paid</option>
              <option value="pending_payment">Pending payment</option>
              <option value="partially_cancelled">Partially cancelled</option>
              <option value="cancelled">Cancelled</option>
              <option value="needs_refund">Needs refund</option>
              <option value="failed">Failed</option>
            </select>
            <button
              type="submit"
              className="rounded-lg bg-blue-700 px-3 py-1.5 text-sm font-semibold text-white hover:bg-blue-800"
            >
              Filter
            </button>
          </form>
        </div>

        <div className="mt-4 overflow-x-auto">
          <table className="w-full min-w-[640px] text-left text-xs sm:text-sm">
            <thead className="border-b border-slate-200 text-slate-600">
              <tr>
                <th className="py-2 pr-3">Code</th>
                <th className="py-2 pr-3">Customer</th>
                <th className="py-2 pr-3">Seats</th>
                <th className="py-2 pr-3">Status</th>
                <th className="py-2 pr-3 text-right">Payable</th>
                <th className="py-2">Created (Asia/Dhaka)</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {bookings.length === 0 ? (
                <tr>
                  <td colSpan={6} className="py-6 text-center text-slate-500">
                    No matching bookings found.
                  </td>
                </tr>
              ) : (
                bookings.map((r) => (
                  <tr key={r.id}>
                    <td className="py-2 pr-3 font-mono font-bold text-slate-900">{r.booking_code}</td>
                    <td className="py-2 pr-3 text-slate-700">{r.customer_email}</td>
                    <td className="py-2 pr-3 font-mono text-xs text-slate-700">{r.seats.join(", ")}</td>
                    <td className="py-2 pr-3 uppercase text-xs font-semibold text-slate-700">
                      {r.status.replace(/_/g, " ")}
                    </td>
                    <td className="py-2 pr-3 text-right font-mono">{formatWholeBdt(r.payable_bdt)}</td>
                    <td className="py-2 text-xs text-slate-600">{formatDhakaDateTime(r.created_at)}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        <div className="mt-4 flex items-center justify-between border-t border-slate-100 pt-3">
          <button
            type="button"
            disabled={cursorHistory.length === 0}
            onClick={handlePrevPage}
            className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-semibold text-slate-800 disabled:opacity-40"
          >
            Previous
          </button>
          <span className="text-xs text-slate-500">Page {cursorHistory.length + 1}</span>
          <button
            type="button"
            disabled={!nextCursor}
            onClick={handleNextPage}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-semibold text-slate-800 disabled:opacity-40"
          >
            Next
            <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>
      </section>

      {/* Append-Only Webhook Audit Log */}
      {webhookLogs.length > 0 && (
        <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
          <h2 className="text-sm font-bold text-slate-900">Recent Webhook Events (Append-Only Audit Log)</h2>
          <div className="mt-3 overflow-x-auto">
            <table className="w-full min-w-[600px] text-left text-xs">
              <thead className="border-b border-slate-200 text-slate-600">
                <tr>
                  <th className="py-2 pr-3">Event ID</th>
                  <th className="py-2 pr-3">Type</th>
                  <th className="py-2 pr-3">Payment Ref</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2">Note</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {webhookLogs.map((w) => (
                  <tr key={w.id}>
                    <td className="py-2 pr-3 font-mono">{w.event_id ?? "—"}</td>
                    <td className="py-2 pr-3 font-mono">{w.event_type}</td>
                    <td className="py-2 pr-3 font-mono">{w.payment_ref}</td>
                    <td className="py-2 pr-3 font-semibold uppercase">{w.processing_status}</td>
                    <td className="py-2 text-slate-600">{w.processing_note}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
