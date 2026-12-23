# Frontend rules

Next.js 16 with Cache Components on. Its APIs differ from older versions: read
node_modules/next/dist/docs/ (see AGENTS.md) before using one. Commands: README.md.

Stack: Next.js (App Router) + React + TypeScript (strict) + Tailwind CSS v4 + shadcn/ui +
TanStack Query + openapi-fetch + React Hook Form + Zod + lucide-react. Use the frontend-design skill.

## Design system

- Colors only from theme tokens in app/globals.css (primary teal, success, warning, info,
  destructive). Never hard-code hex colors in components.
- Font Inter; text sizes 12/14/16/20/24/30; 4px spacing scale; radius 8px; subtle borders.
- Status = color + icon + text (Met, Not met, Unknown, Exception applies). Never color alone.
- Light and dark mode must both work.

## UX rules

- Every data view has loading (Skeleton), empty and error (message + how to fix + Retry) states.
- Confirm approve/reject in a Dialog. Notes required for reject/request changes.
- Show the disclaimer "Administrative support only. ..." on review and packet pages.
- Accessibility: WCAG 2.1 AA contrast, visible focus, keyboard reachable, labels, aria-live for progress.
- Responsive: 1280px design; at 768px sidebar collapses and columns stack.

## Code rules

- Components in components/features (PascalCase.tsx); shadcn primitives in components/ui.
- API access only through lib/api/client.ts (typed from schema.d.ts; regenerate with npm run gen:api).
- The browser calls only /api/ route handlers. Secrets and BACKEND_URL are server-only.
  Never use NEXT_PUBLIC_ for secrets.
- Data fetching: hooks in hooks/use-cases.ts (TanStack Query; errors are ApiError). The /api
  proxy (app/api/[...path]) adds X-API-Key, X-Reviewer, X-User-Id, X-Session-Version and
  X-Client-IP from the session and request; never send them from the browser, and it refuses
  `internal/*`. Server-only code lives in lib/server/ (`import "server-only"`).
- Roles: hiding a control (useCan, lib/auth/roles.ts) is convenience only; FastAPI, proxy.ts
  (/admin/*) and /api/uploads refuse the action themselves. Never show or log passwords, tokens
  or invite/reset links other than the one-time link dialog.
- `npm run test:bundle` (CI, after build) fails if a server secret reaches browser files.
- Server components by default; "use client" only when needed (state, effects, events).
- Cache Components: anything reading the session, cookies or search params renders inside a
  `<Suspense>` boundary; call `await connection()` before `auth()` (Auth.js uses
  crypto.getRandomValues, which is refused while prerendering). Signed-in pages live in
  app/(app)/ under AppShell; proxy.ts sends everyone else to /login.
- Status chips: components/features/StatusChip.tsx (typed from the API's CriterionStatus).
- API types: openapi.json (exported by priorauth.api.openapi_export) -> npm run gen:api ->
  lib/api/schema.d.ts. Commit both; CI runs npm run gen:api:check.
- shadcn style radix-nova: `cn` comes from the `cn` package (shadcn's own); forms use the
  `field` component (the old `form` component does not exist in this style).
- Before finishing UI work: `npm run lint && npm run typecheck && npm test`, then screenshots at
  1280 and 768 px with Playwright MCP.
