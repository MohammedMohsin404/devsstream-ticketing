# Frontend Architecture, Accessibility & Realtime UX

## Stack & Strictness
- **Next.js (App Router) or React + Vite** with **TypeScript (`strict: true`)**.
- Zero `any` leaks on API/domain types; keep pricing/state models strongly typed and matching backend payloads.
- Pick **one consistent UI foundation** (Tailwind CSS + semantic accessible primitives + `lucide-react` icons + lightweight `motion` transitions). Do **not** mix multiple conflicting UI kits, heavy 3D/glass effects, or sound effects.

## 4 Mandatory Screens
1. **Seat Map** — event view with live section/row layout fetched strictly from API, legend, selection tray, keyboard navigation.
2. **Checkout** — hold summary, server-synced countdown surviving page refresh, coupon input, full price breakdown (`gross`, `early bird`, `discount`, `service fee`, `VAT`, `payable`), fake gateway with 4 action buttons.
3. **My Bookings** — ticket viewer, per-seat status, partial/full cancel with live refund tier preview.
4. **Organizer Dashboard** — daily revenue chart + table (`Asia/Dhaka`), per-section occupancy & refunds, mismatched/late payment alerts, searchable/filterable cursor-paginated bookings list.

## Realtime WebSocket & Recovery
- Broadcast every seat state change via Redis-backed WebSocket channel in **`< 1 second`**.
- Include monotonic sequence/version number (or snapshot timestamp) so clients detect missed messages on disconnect (`D6`).
- On disconnect/reconnect, show a visible `reconnecting` banner and **auto-resync full seat state without page reload** (`TC-21`).
- If another user grabs a seat currently in the user's local selection, remove only that seat, preserve the rest of the selection, and display a clear toast/alert naming the exact taken seat ID.

## Accessibility & Responsive States
- Fully usable at **360 px mobile width** with no horizontal breakage blocking core actions.
- **Keyboard-only navigation** across seats (arrow keys / Tab + Enter/Space), forms, dialogs, and controls with visible focus rings.
- **Never convey seat state by color alone** — combine distinct icons/patterns/glyphs, text labels, and `aria-label`s (available, selected, held, sold, mine, disabled).
- Meet **WCAG AA contrast** (`>= 4.5:1` normal text, `>= 3:1` large text & UI indicators).
- Implement all 5 UI states on data views: `loading`, `empty`, `error`, `reconnecting`, and `expired`.
- Respect `prefers-reduced-motion` for all transitions (`motion`).
