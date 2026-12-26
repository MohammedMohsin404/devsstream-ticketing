/**
 * Integer-poisha formatting helpers (zero floating-point arithmetic in money display).
 */
export function formatPoisha(poisha: number, opts?: { decimals?: boolean; currency?: boolean }): string {
  const decimals = opts?.decimals ?? true;
  const currency = opts?.currency ?? true;
  const sign = poisha < 0 ? "-" : "";
  const abs = Math.abs(Math.trunc(poisha));
  const bdt = Math.floor(abs / 100);
  const rem = abs % 100;
  const bdtStr = bdt.toLocaleString("en-US");
  const numStr = decimals ? `${bdtStr}.${String(rem).padStart(2, "0")}` : bdtStr;
  return currency ? `${sign}৳${numStr}` : `${sign}${numStr}`;
}

export function formatWholeBdt(bdt: number): string {
  return `৳${Math.trunc(bdt).toLocaleString("en-US")}`;
}

export function formatDhakaDateTime(iso: string, timeZone = "Asia/Dhaka"): string {
  try {
    return new Intl.DateTimeFormat("en-GB", {
      timeZone,
      year: "numeric",
      month: "short",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hour12: true,
    }).format(new Date(iso));
  } catch {
    return iso;
  }
}

export function formatCountdown(totalSeconds: number): string {
  const clamped = Math.max(0, Math.floor(totalSeconds));
  const mm = Math.floor(clamped / 60);
  const ss = clamped % 60;
  return `${String(mm).padStart(2, "0")}:${String(ss).padStart(2, "0")}`;
}
