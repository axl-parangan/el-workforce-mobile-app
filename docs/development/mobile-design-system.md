# Mobile design system

The mobile app follows the visual reference in
`docs/design-reference/el-workforce-app-home-screen.html`, rebuilt with native
React Native components (no WebView, no new dependencies).

## Tokens

`mobile/src/theme/tokens.ts` holds every colour, spacing step, radius, font
style, gradient and shadow. Screens and components use these instead of
literal values.

| Token | Value |
| --- | --- |
| Primary blue / deep blue | `#0B63E5` / `#084BB5` |
| Navy text / soft text | `#1B2A4A` / `#5B6B8C` |
| Page background | `#ECEEF1` |
| Green / amber / red | `#1A9E54` / `#B97A0C` / `#D64545` |

Gradients (`experimental_backgroundImage`) and shadows (`boxShadow`) are
rendered natively by React Native's New Architecture, with a solid-colour
fallback. Fonts use the platform system font; the reference's Inter web
font is not bundled.

## Components

| Component | File | Use |
| --- | --- | --- |
| `BrandHeader` | `components/app-header.tsx` | EL WORKFORCE lockup on the gradient (dashboard, sign-in, full-screen messages) |
| `AppHeader` | `components/app-header.tsx` | Gradient section header with back, title and subtitle; used by every stack screen through `components/navigation.tsx` |
| `Icon`, `IconTile` | `components/icon.tsx` | Line icons drawn with Views; blue tiles in the dashboard menu |
| `MenuItem` | `features/dashboard/screens/dashboard-screen.tsx` | Dashboard menu rows |
| `Card`, `ListCard`, `ListRow` | `components/ui.tsx` | Content cards; cards of rows separated by hairlines |
| `SectionHeader` | `components/ui.tsx` | Uppercase labels between cards |
| `StatusBadge`, `StatusDot` | `components/ui.tsx` | Pills (Assigned, Needs review, Coming soon) and on-site dots |
| `Avatar` | `components/ui.tsx` | Initials on a colour picked from the name |
| `KeyValue`, `StatCard`, `StatRow` | `components/ui.tsx` | Summary values and statistic tiles (`null` shows "—") |
| `EmptyState` | `components/ui.tsx` | Empty lists and unavailable data |
| `Button` | `components/ui.tsx` | `primary`, `secondary`, `danger`; `compact` for rows |
| `ComingSoonCard`, `MetricGrid` | `components/coming-soon.tsx` | Placeholders that show structure, never figures |

## Navigation

Each role group (`/worker`, `/leadhand`, `/manager`, `/admin`) is a native
stack whose index is the dashboard. Sections are pushed with a slide
transition. Every earlier route is kept; Time moved from the role root to
`/<role>/time`. New sections: `team` (LeadHand, Manager, Admin), `reports`
and `invoicing` (Manager, Admin), and `payroll` (Manager and Admin, with
`payroll.manage`; since 2026-12-09 a real stack of periods, preview and run
screens; Employees and Crew Leaders have no payroll section).

The dashboard menu (`features/dashboard/menu.ts`) chooses entries only from
the capabilities in `/auth/me/`. It grants nothing: every screen and API
still enforces access, and a test checks that every entry a role sees has a
route in that role's group.

## Placeholders

Invoicing has no backend for its content (Payroll became a real screen on
2026-12-09). Their screens show
the intended structure labelled "Coming soon" / "Not yet available", with
dashes instead of values and no buttons. Reports shows only counts returned
by existing endpoints (open sessions, sessions needing review, refused
punches, active jobs); trends are labelled placeholders.
