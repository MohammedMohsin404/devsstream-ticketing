# UI & Tooling Reference Notes (Curated from User Link Library)

Curated from `ওয়েবসাইট লিংক লাইব্রেরি — ক্যাটাগরি অনুযায়ী.md` for this Live Event Ticketing Platform.

## Adopted Choices (Single Consistent Foundation)
- **Foundation:** Tailwind CSS + clean custom accessible components + `lucide-react` icons (per the library's warning: pick *one* consistent foundation rather than mixing multiple UI libraries).
- **Motion:** `motion` (`https://motion.dev`) / subtle `transitions.dev`-style transitions (respecting `prefers-reduced-motion`, lightweight for 360px mobile performance).
- **Dashboard Charts:** `recharts` styled cleanly with a BoardUI (`boardui.com`) / EvilCharts (`evilcharts.com`) inspired high-contrast dark/light palette for Organizer Dashboard revenue & occupancy views.
- **Design Inspiration:** `kokonutui.com`, `uiarc.dev`, `beui.dev` for clean cards, badges, and interactive state polish.

## Explicitly Avoided
- **Sound effects (`kobra.systems`)** — distracting on transactional booking UIs.
- **Heavy glass/3D shaders (`liquidglass.onemorethink.dev`)** — degrades performance on mobile and harms WCAG AA contrast.
- **Unverified third-party agent skills** — per Section 5 warning in the link library ("অজানা skill install করা মানে অজানা নির্দেশনা agent-কে দেওয়া"), we keep all project guidelines local, audited, and explicit inside `.agent/rules/`.
