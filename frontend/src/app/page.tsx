"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import {
  CalendarDays,
  Check,
  Clock,
  Lock,
  MapPin,
  RefreshCw,
  ShieldCheck,
  Wifi,
  WifiOff,
  X,
} from "lucide-react";
import { useAuth } from "@/components/AuthProvider";
import { PriceBreakdownCard } from "@/components/PriceBreakdownCard";
import { StateBanner } from "@/components/StateBanner";
import { ApiError, apiFetch, getWsBaseUrl } from "@/lib/api";
import { formatDhakaDateTime, formatPoisha } from "@/lib/money";
import type {
  EventSeatMapResponse,
  EventSummary,
  HoldResponse,
  PriceQuote,
  SeatInfo,
  ViolationItem,
} from "@/lib/types";

type WsStatus = "connecting" | "live" | "reconnecting";

function seatKey(rowIdx: number, colIdx: number) {
  return `${rowIdx}:${colIdx}`;
}

export default function SeatMapPage() {
  const router = useRouter();
  const { user, wsToken } = useAuth();

  const [events, setEvents] = useState<EventSummary[]>([]);
  const [selectedEventId, setSelectedEventId] = useState<number | null>(null);
  const [mapData, setMapData] = useState<EventSeatMapResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [selectedLabels, setSelectedLabels] = useState<string[]>([]);
  const [couponCode, setCouponCode] = useState("");
  const [quote, setQuote] = useState<PriceQuote | null>(null);
  const [quoting, setQuoting] = useState(false);

  const [holding, setHolding] = useState(false);
  const [holdViolations, setHoldViolations] = useState<ViolationItem[]>([]);
  const [holdError, setHoldError] = useState<string | null>(null);
  const [conflictAlert, setConflictAlert] = useState<string | null>(null);
  const [wsStatus, setWsStatus] = useState<WsStatus>("connecting");

  const versionRef = useRef<number>(0);
  const selectedLabelsRef = useRef<string[]>([]);
  selectedLabelsRef.current = selectedLabels;
  const seatButtonRefs = useRef<Record<string, HTMLButtonElement | null>>({});

  // Load published non-benchmark events
  useEffect(() => {
    let cancelled = false;
    async function loadEvents() {
      setLoading(true);
      setError(null);
      try {
        const res = await apiFetch<{ events: EventSummary[] }>("/api/events/");
        if (cancelled) return;
        setEvents(res.events);
        if (res.events[0]) {
          setSelectedEventId((prev) => prev ?? res.events[0]!.id);
        } else {
          setLoading(false);
        }
      } catch (e) {
        if (!cancelled) {
          setError(e instanceof Error ? e.message : "Failed to load events.");
          setLoading(false);
        }
      }
    }
    void loadEvents();
    return () => {
      cancelled = true;
    };
  }, []);

  const fetchSeatMap = useCallback(
    async (eventId: number, { silent = false }: { silent?: boolean } = {}) => {
      if (!silent) setLoading(true);
      setError(null);
      try {
        const data = await apiFetch<EventSeatMapResponse>(`/api/events/${eventId}/seats/`);
        setMapData(data);
        versionRef.current = data.version;

        // Prune any selected seats that became sold/held by someone else during resync
        const stateByLabel = new Map<string, SeatInfo>();
        for (const r of data.rows) {
          for (const s of r.seats) stateByLabel.set(s.label, s);
        }
        const stolen: string[] = [];
        const stillFree = selectedLabelsRef.current.filter((lbl) => {
          const info = stateByLabel.get(lbl);
          if (!info || info.state !== "available") {
            stolen.push(lbl);
            return false;
          }
          return true;
        });
        if (stolen.length > 0) {
          setSelectedLabels(stillFree);
          setConflictAlert(
            `Seat${stolen.length > 1 ? "s" : ""} ${stolen.join(", ")} ${
              stolen.length > 1 ? "were" : "was"
            } just taken by another buyer. Your remaining selection has been kept.`
          );
        }
      } catch (e) {
        if (!silent) {
          setError(e instanceof Error ? e.message : "Failed to load seat map.");
        }
      } finally {
        if (!silent) setLoading(false);
      }
    },
    []
  );

  useEffect(() => {
    if (selectedEventId === null) return;
    void fetchSeatMap(selectedEventId);
  }, [selectedEventId, fetchSeatMap]);

  // WebSocket live updates (<1s) + automatic reconnect & gap resync (TC-21, D6)
  useEffect(() => {
    if (selectedEventId === null) return;
    let active = true;
    let ws: WebSocket | null = null;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let retryDelay = 500;
    let hadDisconnect = false;

    const connect = () => {
      if (!active) return;
      setWsStatus(hadDisconnect ? "reconnecting" : "connecting");
      const tokenQuery = wsToken ? `?token=${encodeURIComponent(wsToken)}` : "";
      ws = new WebSocket(`${getWsBaseUrl()}/ws/events/${selectedEventId}/seats/${tokenQuery}`);

      ws.onopen = () => {
        if (!active) return;
        setWsStatus("live");
        retryDelay = 500;
        if (hadDisconnect) {
          // Resync full seat state after reconnect with no page reload (TC-21)
          void fetchSeatMap(selectedEventId, { silent: true });
        }
      };

      ws.onmessage = (evt) => {
        if (!active) return;
        try {
          const msg = JSON.parse(evt.data) as {
            type: string;
            version?: number;
            seats?: Array<{
              seat_id: number;
              label: string;
              state: "available" | "held" | "sold";
              expires_at: string | null;
              is_mine: boolean;
            }>;
          };

          if (msg.type === "connected" && typeof msg.version === "number") {
            if (msg.version > versionRef.current) {
              void fetchSeatMap(selectedEventId, { silent: true });
            }
            return;
          }

          if (msg.type === "seat_update" && msg.seats) {
            if (typeof msg.version === "number" && msg.version > versionRef.current + 1) {
              // Detected missed messages (D6) -> full silent resync!
              void fetchSeatMap(selectedEventId, { silent: true });
              return;
            }
            if (typeof msg.version === "number") {
              versionRef.current = Math.max(versionRef.current, msg.version);
            }

            const deltaMap = new Map(msg.seats.map((s) => [s.seat_id, s]));
            const stolen: string[] = [];

            setMapData((prev) => {
              if (!prev) return prev;
              return {
                ...prev,
                version: versionRef.current,
                rows: prev.rows.map((row) => ({
                  ...row,
                  seats: row.seats.map((seat) => {
                    const d = deltaMap.get(seat.id);
                    if (!d) return seat;
                    if (
                      d.state !== "available" &&
                      !d.is_mine &&
                      selectedLabelsRef.current.includes(seat.label)
                    ) {
                      stolen.push(seat.label);
                    }
                    return {
                      ...seat,
                      state: d.state,
                      expires_at: d.expires_at,
                      is_mine: d.is_mine,
                    };
                  }),
                })),
              };
            });

            if (stolen.length > 0) {
              setSelectedLabels((prev) => prev.filter((lbl) => !stolen.includes(lbl)));
              setConflictAlert(
                `Seat${stolen.length > 1 ? "s" : ""} ${stolen.join(", ")} ${
                  stolen.length > 1 ? "were" : "was"
                } just grabbed by another customer. Your remaining selected seats are still selected.`
              );
            }
          }
        } catch {
          // Ignore malformed WS frames
        }
      };

      ws.onclose = () => {
        if (!active) return;
        hadDisconnect = true;
        setWsStatus("reconnecting");
        reconnectTimer = setTimeout(connect, retryDelay);
        retryDelay = Math.min(retryDelay * 2, 5000);
      };

      ws.onerror = () => {
        ws?.close();
      };
    };

    connect();

    return () => {
      active = false;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      ws?.close();
    };
  }, [selectedEventId, wsToken, fetchSeatMap]);

  // Live server price preview whenever selection or coupon changes
  useEffect(() => {
    if (!selectedEventId || selectedLabels.length === 0) {
      setQuote(null);
      return;
    }
    let cancelled = false;
    const timer = setTimeout(async () => {
      setQuoting(true);
      try {
        const res = await apiFetch<{ pricing: PriceQuote }>(
          `/api/events/${selectedEventId}/price-preview/`,
          {
            method: "POST",
            body: JSON.stringify({
              seats: selectedLabels,
              coupon_code: couponCode.trim() || null,
            }),
          }
        );
        if (!cancelled) setQuote(res.pricing);
      } catch {
        // Keep last quote cleanly
      } finally {
        if (!cancelled) setQuoting(false);
      }
    }, 120);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [selectedEventId, selectedLabels, couponCode]);

  const sectionsByCode = useMemo(() => {
    const map = new Map<string, { name: string; price: number; color: string }>();
    for (const s of mapData?.sections ?? []) {
      map.set(s.code, { name: s.name, price: s.base_price_poisha, color: s.accent_color });
    }
    return map;
  }, [mapData]);

  const groupedRows = useMemo(() => {
    if (!mapData) return [];
    const groups: Array<{
      sectionCode: string;
      name: string;
      price: number;
      color: string;
      rows: typeof mapData.rows;
    }> = [];
    for (const sec of mapData.sections) {
      groups.push({
        sectionCode: sec.code,
        name: sec.name,
        price: sec.base_price_poisha,
        color: sec.accent_color,
        rows: mapData.rows.filter((r) => r.section_id === sec.id),
      });
    }
    return groups;
  }, [mapData]);

  const maxSeats = mapData?.event.max_seats_per_booking ?? 6;

  function toggleSeat(seat: SeatInfo) {
    if (seat.state !== "available") return;
    setHoldViolations([]);
    setHoldError(null);
    setSelectedLabels((prev) => {
      if (prev.includes(seat.label)) {
        return prev.filter((lbl) => lbl !== seat.label);
      }
      if (prev.length >= maxSeats) {
        setHoldError(`Maximum ${maxSeats} seats can be held per booking.`);
        return prev;
      }
      return [...prev, seat.label];
    });
  }

  // Keyboard-only grid navigation (Arrow keys + Enter/Space)
  function handleSeatKeyDown(
    e: React.KeyboardEvent<HTMLButtonElement>,
    rowIdx: number,
    colIdx: number
  ) {
    if (!mapData) return;
    const totalRows = mapData.rows.length;
    const currentRow = mapData.rows[rowIdx];
    if (!currentRow) return;

    let targetRow = rowIdx;
    let targetCol = colIdx;

    if (e.key === "ArrowRight") targetCol = Math.min(currentRow.seats.length - 1, colIdx + 1);
    else if (e.key === "ArrowLeft") targetCol = Math.max(0, colIdx - 1);
    else if (e.key === "ArrowDown") targetRow = Math.min(totalRows - 1, rowIdx + 1);
    else if (e.key === "ArrowUp") targetRow = Math.max(0, rowIdx - 1);
    else return;

    e.preventDefault();
    const destRow = mapData.rows[targetRow];
    if (!destRow) return;
    const clampedCol = Math.min(targetCol, destRow.seats.length - 1);
    seatButtonRefs.current[seatKey(targetRow, clampedCol)]?.focus();
  }

  async function handleHoldSeats() {
    if (!selectedEventId || selectedLabels.length === 0) return;
    if (!user) {
      router.push(`/login?next=/`);
      return;
    }
    setHolding(true);
    setHoldViolations([]);
    setHoldError(null);

    // Deterministic idempotency key per distinct click payload (protects double-click — TC-15)
    const idemKey = `hold-${user.id}-${selectedEventId}-${[...selectedLabels]
      .sort()
      .join(",")}-${couponCode.trim().toUpperCase()}-${Math.floor(Date.now() / 5000)}`;

    try {
      const hold = await apiFetch<HoldResponse>(`/api/events/${selectedEventId}/holds/`, {
        method: "POST",
        headers: { "Idempotency-Key": idemKey },
        body: JSON.stringify({
          seats: selectedLabels,
          coupon_code: couponCode.trim() || null,
        }),
      });
      router.push(`/checkout/${hold.hold_id}`);
    } catch (e) {
      if (e instanceof ApiError) {
        setHoldError(e.message);
        setHoldViolations(e.violations);
        if (e.status === 409 && e.takenSeats.length > 0) {
          setSelectedLabels((prev) => prev.filter((lbl) => !e.takenSeats.includes(lbl)));
          setConflictAlert(
            `Seat${e.takenSeats.length > 1 ? "s" : ""} ${e.takenSeats.join(", ")} ${
              e.takenSeats.length > 1 ? "were" : "was"
            } already taken. Your remaining selection is preserved.`
          );
          void fetchSeatMap(selectedEventId, { silent: true });
        }
      } else {
        setHoldError(e instanceof Error ? e.message : "Could not hold seats.");
      }
    } finally {
      setHolding(false);
    }
  }

  if (loading) {
    return <StateBanner variant="loading" title="Loading live seat map..." message="Fetching venue layout and real-time availability from PostgreSQL." />;
  }

  if (error) {
    return (
      <StateBanner
        variant="error"
        title="Unable to load event"
        message={error}
        action={
          <button
            type="button"
            onClick={() => selectedEventId && void fetchSeatMap(selectedEventId)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-red-700 px-3 py-1.5 text-sm font-semibold text-white hover:bg-red-800"
          >
            <RefreshCw className="h-4 w-4" aria-hidden="true" />
            Retry
          </button>
        }
      />
    );
  }

  if (!mapData || events.length === 0) {
    return (
      <StateBanner
        variant="empty"
        title="No published events"
        message="There are no active events open for ticketing right now."
      />
    );
  }

  const rowIndexMap = new Map<number, number>();
  mapData.rows.forEach((r, idx) => rowIndexMap.set(r.id, idx));

  return (
    <div className="space-y-5 pb-28 lg:pb-8">
      {/* Event Header */}
      <section className="w-full min-w-0 overflow-hidden rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-6">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-xl font-bold tracking-tight text-slate-900 sm:text-2xl">
                {mapData.event.title}
              </h1>
              <span
                className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-semibold ${
                  wsStatus === "live"
                    ? "bg-emerald-100 text-emerald-800"
                    : "bg-amber-100 text-amber-900"
                }`}
                aria-live="polite"
              >
                {wsStatus === "live" ? (
                  <Wifi className="h-3.5 w-3.5" aria-hidden="true" />
                ) : (
                  <WifiOff className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                {wsStatus === "live" ? "Live" : wsStatus === "reconnecting" ? "Reconnecting..." : "Connecting..."}
              </span>
            </div>
            {mapData.event.subtitle && (
              <p className="mt-1 text-sm text-slate-600">{mapData.event.subtitle}</p>
            )}
            <div className="mt-3 flex flex-wrap gap-x-5 gap-y-2 text-xs text-slate-700 sm:text-sm">
              <span className="inline-flex items-center gap-1.5">
                <CalendarDays className="h-4 w-4 text-blue-700" aria-hidden="true" />
                {formatDhakaDateTime(mapData.event.starts_at, mapData.event.timezone_name)} ({mapData.event.timezone_name})
              </span>
              <span className="inline-flex items-center gap-1.5">
                <MapPin className="h-4 w-4 text-blue-700" aria-hidden="true" />
                {mapData.event.venue_name}
              </span>
              <span className="inline-flex items-center gap-1.5">
                <Clock className="h-4 w-4 text-blue-700" aria-hidden="true" />
                {Math.floor(mapData.event.hold_duration_seconds / 60)}-min hold · max {maxSeats} seats
              </span>
            </div>
          </div>

          {events.length > 1 && (
            <label className="block text-xs font-semibold text-slate-700">
              Event
              <select
                value={selectedEventId ?? ""}
                onChange={(e) => {
                  setSelectedLabels([]);
                  setSelectedEventId(Number(e.target.value));
                }}
                className="mt-1 block rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
              >
                {events.map((ev) => (
                  <option key={ev.id} value={ev.id}>
                    {ev.title}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>

        {/* Active promotions banner (100% data-driven from PostgreSQL) */}
        {(mapData.promotions.length > 0 || mapData.coupons.length > 0) && (
          <div className="mt-4 flex flex-wrap gap-2 border-t border-slate-100 pt-3">
            {mapData.promotions.map((p) => (
              <span
                key={p.code}
                className="inline-flex items-center gap-1 rounded-full border border-blue-200 bg-blue-50 px-2.5 py-1 text-xs font-medium text-blue-900"
              >
                <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                {p.name}
              </span>
            ))}
            {mapData.coupons.map((c) => (
              <span
                key={c.code}
                className="inline-flex max-w-full flex-wrap items-center gap-1 rounded-xl border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-xs font-medium text-emerald-900 break-words"
              >
                Coupon <code className="font-mono font-bold">{c.code}</code>: {c.description}
              </span>
            ))}
          </div>
        )}
      </section>

      {wsStatus === "reconnecting" && (
        <StateBanner
          variant="reconnecting"
          title="Connection lost — reconnecting to live seat map"
          message="Your selection is safe. Availability will automatically resync as soon as the connection returns."
        />
      )}

      {conflictAlert && (
        <div
          role="alert"
          className="flex items-start justify-between gap-3 rounded-2xl border border-amber-400 bg-amber-50 p-4 text-sm text-amber-950"
        >
          <p className="font-medium">{conflictAlert}</p>
          <button
            type="button"
            onClick={() => setConflictAlert(null)}
            aria-label="Dismiss seat conflict alert"
            className="rounded p-1 hover:bg-amber-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      )}

      <div className="grid w-full min-w-0 grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Seat Map Column */}
        <section
          aria-label="Interactive Seat Map"
          className="min-w-0 overflow-hidden rounded-2xl border border-slate-200 bg-white p-3 shadow-sm sm:p-5 lg:col-span-8"
        >
          {/* Stage */}
          <div className="mx-auto mb-5 max-w-md rounded-xl border-2 border-slate-800 bg-slate-900 py-2 text-center text-xs font-bold uppercase tracking-[0.25em] text-white sm:text-sm">
            Stage / Main Arena
          </div>

          {/* Non-color accessible legend */}
          <div className="mb-5 flex flex-wrap items-center justify-center gap-3 text-xs text-slate-700 sm:gap-4">
            <span className="inline-flex items-center gap-1.5">
              <span className="inline-flex h-6 w-6 items-center justify-center rounded border-2 border-slate-600 bg-white text-[10px] font-bold text-slate-800">
                1
              </span>
              Available
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="inline-flex h-6 w-6 items-center justify-center rounded border-2 border-blue-800 bg-blue-700 text-white">
                <Check className="h-3.5 w-3.5" aria-hidden="true" />
              </span>
              Selected
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="seat-pattern-held inline-flex h-6 w-6 items-center justify-center rounded border-2 border-amber-700 text-amber-900">
                <Lock className="h-3 w-3" aria-hidden="true" />
              </span>
              Held
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="seat-pattern-sold inline-flex h-6 w-6 items-center justify-center rounded border-2 border-slate-500 text-slate-700">
                <X className="h-3 w-3" aria-hidden="true" />
              </span>
              Sold
            </span>
          </div>

          <p className="mb-4 text-center text-[11px] text-slate-600">
            Keyboard: use Arrow keys to move between seats, Enter or Space to select. Swipe horizontally on small screens for wider rows.
          </p>

          {/* Sections & Rows */}
          <div className="space-y-6">
            {groupedRows.map((group) => (
              <div key={group.sectionCode} className="space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-1.5">
                  <div className="flex items-center gap-2">
                    <span
                      className="inline-block h-3 w-3 rounded-sm"
                      style={{ backgroundColor: group.color }}
                      aria-hidden="true"
                    />
                    <h2 className="text-sm font-bold text-slate-900">{group.name}</h2>
                    <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] font-semibold text-slate-700">
                      {group.sectionCode}
                    </span>
                  </div>
                  <span className="font-mono text-xs font-semibold text-slate-800 sm:text-sm">
                    {formatPoisha(group.price, { decimals: false })} / seat
                  </span>
                </div>

                <div className="w-full min-w-0 overflow-x-auto pb-1">
                  <div className="w-max space-y-2">
                    {group.rows.map((row) => {
                      const rIdx = rowIndexMap.get(row.id) ?? 0;
                      return (
                        <div key={row.id} className="flex items-center gap-2">
                          <span
                            className="w-7 shrink-0 text-center font-mono text-xs font-bold text-slate-800"
                            aria-hidden="true"
                          >
                            {row.code}
                          </span>
                          <div
                            className="flex items-center gap-1.5"
                            role="group"
                            aria-label={`Row ${row.code}, ${group.name}`}
                          >
                            {row.seats.map((seat, colIdx) => {
                              const isSelected = selectedLabels.includes(seat.label);
                              const secInfo = sectionsByCode.get(seat.section_code);
                              const stateLabel = isSelected
                                ? "selected"
                                : seat.state === "held"
                                ? seat.is_mine
                                  ? "held by you"
                                  : "held"
                                : seat.state;
                              const priceText = secInfo
                                ? formatPoisha(secInfo.price, { decimals: false })
                                : "";

                              let btnClasses =
                                "inline-flex h-9 w-9 shrink-0 flex-col items-center justify-center rounded-md border-2 text-[11px] font-bold transition focus-visible:ring-2 focus-visible:ring-blue-600 ";
                              if (isSelected) {
                                btnClasses +=
                                  "border-blue-900 bg-blue-700 text-white shadow-sm";
                              } else if (seat.state === "sold") {
                                btnClasses +=
                                  "seat-pattern-sold cursor-not-allowed border-slate-500 text-slate-700";
                              } else if (seat.state === "held") {
                                btnClasses +=
                                  "seat-pattern-held cursor-not-allowed border-amber-700 text-amber-950";
                              } else {
                                btnClasses +=
                                  "cursor-pointer border-slate-500 bg-white text-slate-900 hover:border-blue-700 hover:bg-blue-50";
                              }

                              return (
                                <button
                                  key={seat.id}
                                  ref={(el) => {
                                    seatButtonRefs.current[seatKey(rIdx, colIdx)] = el;
                                  }}
                                  type="button"
                                  disabled={seat.state !== "available"}
                                  aria-pressed={isSelected}
                                  aria-label={`Seat ${seat.label}, ${group.name}, ${priceText}, ${stateLabel}`}
                                  onClick={() => toggleSeat(seat)}
                                  onKeyDown={(e) => handleSeatKeyDown(e, rIdx, colIdx)}
                                  className={btnClasses}
                                >
                                  {isSelected ? (
                                    <>
                                      <Check className="h-3 w-3 leading-none" aria-hidden="true" />
                                      <span className="text-[9px] leading-none">{seat.seat_number}</span>
                                    </>
                                  ) : seat.state === "sold" ? (
                                    <>
                                      <X className="h-3 w-3 leading-none" aria-hidden="true" />
                                      <span className="sr-only">Sold</span>
                                    </>
                                  ) : seat.state === "held" ? (
                                    <>
                                      <Lock className="h-2.5 w-2.5 leading-none" aria-hidden="true" />
                                      <span className="text-[8px] leading-none">{seat.is_mine ? "YOU" : seat.seat_number}</span>
                                    </>
                                  ) : (
                                    <span>{seat.seat_number}</span>
                                  )}
                                </button>
                              );
                            })}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </section>

        {/* Selection & Pricing Column */}
        <aside className="min-w-0 space-y-4 lg:col-span-4">
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-bold text-slate-900">
                Selected Seats ({selectedLabels.length}/{maxSeats})
              </h2>
              {selectedLabels.length > 0 && (
                <button
                  type="button"
                  onClick={() => {
                    setSelectedLabels([]);
                    setHoldViolations([]);
                    setHoldError(null);
                  }}
                  className="text-xs font-semibold text-blue-700 hover:underline"
                >
                  Clear all
                </button>
              )}
            </div>

            {selectedLabels.length === 0 ? (
              <p className="mt-3 text-sm text-slate-600">
                Select up to {maxSeats} contiguous seats on the map to see exact pricing and hold them for checkout.
              </p>
            ) : (
              <div className="mt-3 flex flex-wrap gap-1.5">
                {[...selectedLabels].sort().map((lbl) => (
                  <button
                    key={lbl}
                    type="button"
                    onClick={() => setSelectedLabels((p) => p.filter((x) => x !== lbl))}
                    aria-label={`Remove seat ${lbl} from selection`}
                    className="inline-flex items-center gap-1 rounded-full border border-blue-200 bg-blue-50 px-2.5 py-1 text-xs font-bold text-blue-900 hover:bg-blue-100"
                  >
                    {lbl}
                    <X className="h-3 w-3" aria-hidden="true" />
                  </button>
                ))}
              </div>
            )}

            <div className="mt-4">
              <label htmlFor="coupon-input" className="block text-xs font-semibold text-slate-700">
                Coupon code (optional)
              </label>
              <input
                id="coupon-input"
                type="text"
                value={couponCode}
                onChange={(e) => setCouponCode(e.target.value.toUpperCase())}
                placeholder="e.g. STAGE15"
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-sm uppercase text-slate-900 placeholder:text-slate-400"
              />
            </div>

            {holdError && (
              <div
                role="alert"
                className="mt-4 rounded-xl border border-red-300 bg-red-50 p-3 text-xs text-red-900"
              >
                <p className="font-semibold">{holdError}</p>
                {holdViolations.length > 0 && (
                  <ul className="mt-1.5 list-disc space-y-1 pl-4">
                    {holdViolations.map((v, i) => (
                      <li key={`${v.rule_id}-${v.seat}-${i}`}>
                        <span className="font-mono font-bold">{v.seat || v.rule_id}</span>: {v.message}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}

            <button
              type="button"
              disabled={selectedLabels.length === 0 || holding}
              onClick={handleHoldSeats}
              className="mt-4 w-full rounded-xl bg-blue-700 px-4 py-3 text-sm font-bold text-white shadow-sm transition hover:bg-blue-800 disabled:cursor-not-allowed disabled:bg-slate-300 disabled:text-slate-600"
            >
              {holding
                ? "Holding seats..."
                : user
                ? `Hold ${selectedLabels.length || ""} seat${selectedLabels.length === 1 ? "" : "s"} for ${Math.floor(
                    mapData.event.hold_duration_seconds / 60
                  )} min`
                : "Sign in to Hold Seats"}
            </button>
          </div>

          {quote && selectedLabels.length > 0 && (
            <div className={quoting ? "opacity-75 transition" : ""}>
              <PriceBreakdownCard quote={quote} title="Live Price Preview" />
            </div>
          )}
        </aside>
      </div>

      {/* Sticky mobile action bar (360px friendly) */}
      {selectedLabels.length > 0 && (
        <div className="fixed inset-x-0 bottom-0 z-30 border-t border-slate-200 bg-white/95 p-3 shadow-lg backdrop-blur lg:hidden">
          <div className="mx-auto flex max-w-xl items-center justify-between gap-3">
            <div className="min-w-0">
              <p className="truncate text-xs font-semibold text-slate-700">
                {selectedLabels.length} seat{selectedLabels.length === 1 ? "" : "s"}: {selectedLabels.join(", ")}
              </p>
              <p className="font-mono text-sm font-bold text-blue-800">
                {quote ? `৳${quote.payable_bdt.toLocaleString("en-US")}` : "Calculating..."}
              </p>
            </div>
            <button
              type="button"
              disabled={holding}
              onClick={handleHoldSeats}
              className="shrink-0 rounded-xl bg-blue-700 px-4 py-2.5 text-sm font-bold text-white hover:bg-blue-800 disabled:opacity-60"
            >
              {holding ? "Holding..." : user ? "Hold Seats" : "Sign in"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
