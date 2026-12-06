# YouTube Visibility Engine design system

Use shadcn/ui tokens and primitives (`new-york` / `zinc` palette in [frontend/app/globals.css](frontend/app/globals.css) and CVA primitives in [frontend/components/ui.tsx](frontend/components/ui.tsx)) with Tailwind CSS v4 for page layout, spacing, and responsive behavior. Product components compose these primitives around domain logic while keeping the static export compact.

## Components

- Keep shared primitives in `frontend/components/ui.tsx` (`Card`, `Button`, `buttonVariants`, `Input`, `Select`, `Textarea`, `Label`, `Badge`) configured via [frontend/components.json](frontend/components.json). Preserve keyboard focus rings (`:focus-visible`), accessible names, and explicit `<Label htmlFor>` associations.
- Keep light/dark `light-dark(...)` semantic CSS variables in `frontend/app/globals.css` driven by `<meta name="color-scheme">` and `@theme inline`, paired with Geist typography.
- Use `rounded-lg` cards with compact `p-3.5`/`p-4` padding and `space-y-3`/`space-y-4` rhythm; keep badges `w-fit shrink-0` so status pills never stretch in stacked mobile flex containers.

## Buttons and actions

| Pattern | Use |
| --- | --- |
| Default size, 32 px (`h-8`) | Main form submissions and aligned inline input/button bars (`Input` / `Select` match at 32 px) |
| `size="sm"`, 28 px (`h-7`) | Row actions, queue/channel cards with multiple actions, toggles, and compact toolbars |
| `size="icon"` (32 px) or `size="icon-sm"` (28 px) | Icon-only controls with an accessible `aria-label` |
| `size="lg"`, 36 px (`h-9`) | A deliberately prominent action needing extra emphasis |

- Use `primary` (`default`) for the primary action in a group, `outline` or `secondary` for alternatives, and `danger` (`destructive`) for destructive actions like removing a channel, disconnecting credentials, or closing an account. Use `ghost` for utility controls, and `buttonVariants` when a Next.js `Link` needs button styling.
- Write short, specific labels such as “Save Control Panel Settings” and “Approve”. Keep labels on one line, let action groups wrap with `flex flex-wrap gap-1.5` (or `gap-2`), and avoid per-button overrides for height, vertical padding, or font size.

## Review

Check affected screens on narrow mobile (`320 px`–`390 px`) and desktop viewports. Verify buttons stay on one line, badges stay pill-sized, action groups wrap without horizontal overflow, and keyboard focus and disabled states are visible in both light and dark modes. Run `bun run lint && bun run build` before deploying.

[Official component registry](https://ui.shadcn.com/docs/components) · [Button](https://ui.shadcn.com/docs/components/radix/button) · [Theming](https://ui.shadcn.com/docs/theming)
