# ForgeStruct design system

## Principles

ForgeStruct uses a restrained, information-first interface for long developer sessions. Prefer clear hierarchy, compact but breathable spacing, and semantic colors over decorative effects. Do not invent project activity, usage metrics, or platform health; local presentation data is available only in the development preview and is labeled in the UI.

## Theme and tokens

`apps/web/src/index.css` defines the semantic color, type, radius, elevation, and sidebar tokens. Components should use the matching Tailwind utilities (`bg-background`, `bg-card`, `text-foreground`, `text-muted-foreground`, `border-border`, `bg-primary`, and `ring-ring`) rather than fixed palette classes.

The initial preference is `System` (light when the OS has no dark preference). `Light`, `Dark`, and `System` are selectable in the application header; the selection is stored under `forgestruct-theme`. The root `data-theme` is set before React renders, and System mode tracks OS preference changes.

Spacing follows Tailwind's 4px base scale. Typography uses the system sans-serif stack with a 16px body size and restrained 24–30px page headings. The shared radius is 10px, with smaller controls using the same scale; panel elevation is a subtle one-pixel shadow. The content area is capped at 1440px. Responsive layout uses Tailwind's 640px, 768px, 1024px, and 1280px breakpoints; the sidebar collapses into an accessible mobile disclosure below 768px.

## Component conventions

- `Button`, `Input`, `Card`, and `Badge` are the shared interactive and surface foundations. Button variants are default, outline, ghost, and destructive; badges represent neutral, active, archived, warning, or other concise states.
- `Table` elements provide semantic headers, row separators, and compact responsive cells. Keep labels short and truncate unbounded project/workspace names.
- `Dialog` wraps the native modal dialog for built-in focus containment, Escape handling, and accessible labeling. `DropdownMenu` uses the native `details`/`summary` disclosure so it remains keyboard operable without custom menu scripting.
- `ThemeSelector` is a labeled native select. `AppShell` owns primary navigation, mobile disclosure, page title, account controls, and the theme selector.
- `LoadingState`, `EmptyState`, and `ErrorState` communicate data availability and retry without introducing fake content.

Use visible `focus-visible` rings, native landmarks and controls, and semantic table headings. For responsive pages, constrain grid children with `min-w-0`, allow action groups to wrap, and avoid page-level horizontal scrolling. The development-only `/__design-preview` route exists solely for visual review; its local fixture notice must remain visible and it redirects to sign-in in production builds.