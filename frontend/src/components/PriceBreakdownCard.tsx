"use client";

import { formatPoisha, formatWholeBdt } from "@/lib/money";
import type { PriceQuote } from "@/lib/types";

export function PriceBreakdownCard({
  quote,
  title = "Price Breakdown",
}: {
  quote: PriceQuote;
  title?: string;
}) {
  return (
    <section
      aria-label={title}
      className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm"
    >
      <h2 className="text-sm font-semibold text-slate-900">{title}</h2>
      <dl className="mt-3 space-y-2 text-sm">
        <div className="flex items-center justify-between text-slate-700">
          <dt>Gross ({quote.seats.length} seat{quote.seats.length === 1 ? "" : "s"})</dt>
          <dd className="font-mono tabular-nums">{formatPoisha(quote.gross_poisha)}</dd>
        </div>

        <div className="flex items-center justify-between text-emerald-700">
          <dt>Early bird</dt>
          <dd className="font-mono tabular-nums">
            {quote.early_bird_poisha > 0 ? `-${formatPoisha(quote.early_bird_poisha)}` : formatPoisha(0)}
          </dd>
        </div>

        <div className="flex items-center justify-between border-t border-dashed border-slate-200 pt-2 text-slate-800">
          <dt className="font-medium">Subtotal</dt>
          <dd className="font-mono font-medium tabular-nums">{formatPoisha(quote.subtotal_poisha)}</dd>
        </div>

        <div className="flex items-center justify-between text-emerald-700">
          <dt>
            Discount
            {quote.discount_source ? (
              <span className="ml-1.5 rounded bg-emerald-50 px-1.5 py-0.5 text-[11px] font-semibold text-emerald-800">
                {quote.discount_source}
              </span>
            ) : null}
          </dt>
          <dd className="font-mono tabular-nums">
            {quote.discount_poisha > 0 ? `-${formatPoisha(quote.discount_poisha)}` : formatPoisha(0)}
          </dd>
        </div>

        <div className="flex items-center justify-between text-slate-700">
          <dt>Service fee</dt>
          <dd className="font-mono tabular-nums">{formatPoisha(quote.service_fee_poisha)}</dd>
        </div>

        <div className="flex items-center justify-between text-slate-700">
          <dt>VAT</dt>
          <dd className="font-mono tabular-nums">{formatPoisha(quote.vat_poisha)}</dd>
        </div>

        <div className="flex items-center justify-between border-t border-slate-300 pt-3 text-base font-bold text-slate-900">
          <dt>Payable (rounded BDT)</dt>
          <dd className="font-mono tabular-nums text-blue-800">{formatWholeBdt(quote.payable_bdt)}</dd>
        </div>
      </dl>

      {quote.coupon_rejected_reason && (
        <p
          role="status"
          className="mt-3 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900"
        >
          {quote.coupon_rejected_reason}
        </p>
      )}
    </section>
  );
}
