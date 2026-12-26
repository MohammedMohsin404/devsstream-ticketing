import React from "react";
import { AlertTriangle, Clock, RefreshCw, Inbox, Loader2 } from "lucide-react";

type Variant = "loading" | "empty" | "error" | "reconnecting" | "expired";

const STYLES: Record<Variant, { box: string; icon: React.ReactNode }> = {
  loading: {
    box: "border-slate-200 bg-white text-slate-700",
    icon: <Loader2 className="h-5 w-5 animate-spin text-blue-700" aria-hidden="true" />,
  },
  empty: {
    box: "border-slate-200 bg-slate-50 text-slate-700",
    icon: <Inbox className="h-5 w-5 text-slate-500" aria-hidden="true" />,
  },
  error: {
    box: "border-red-300 bg-red-50 text-red-900",
    icon: <AlertTriangle className="h-5 w-5 text-red-700" aria-hidden="true" />,
  },
  reconnecting: {
    box: "border-amber-300 bg-amber-50 text-amber-900",
    icon: <RefreshCw className="h-5 w-5 animate-spin text-amber-700" aria-hidden="true" />,
  },
  expired: {
    box: "border-rose-300 bg-rose-50 text-rose-900",
    icon: <Clock className="h-5 w-5 text-rose-700" aria-hidden="true" />,
  },
};

export function StateBanner({
  variant,
  title,
  message,
  action,
}: {
  variant: Variant;
  title: string;
  message?: string;
  action?: React.ReactNode;
}) {
  const s = STYLES[variant];
  const role = variant === "error" || variant === "expired" ? "alert" : "status";
  return (
    <div
      role={role}
      className={`flex w-full min-w-0 flex-col gap-3 rounded-2xl border p-4 sm:flex-row sm:items-center sm:justify-between ${s.box}`}
    >
      <div className="flex min-w-0 items-start gap-3">
        <div className="mt-0.5 shrink-0">{s.icon}</div>
        <div className="min-w-0 break-words">
          <p className="text-sm font-semibold">{title}</p>
          {message && <p className="mt-0.5 text-sm opacity-90">{message}</p>}
        </div>
      </div>
      {action && <div className="shrink-0">{action}</div>}
    </div>
  );
}
