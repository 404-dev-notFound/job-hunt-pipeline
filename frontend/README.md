# Frontend (WP7)

React 19, Vite, TypeScript, Tailwind 4, shadcn/ui-style components (Radix), Motion, dnd-kit, TanStack Query,
react-router (hash routes, so any static server can host it).

## Run it

    npm ci --ignore-scripts
    npm run dev:mock     # whole UI on MSW handlers built from backend/contracts/fixtures, no backend needed
    npm run dev          # against the real API on 127.0.0.1:8765 (open the login link first)

## Test it

    npm test             # vitest + Testing Library + axe-core, MSW in node
    npm run typecheck
    npm run build        # also enforces the bundle budget (scripts/check-bundle-budget.mjs)
    npm run generate     # regenerate src/api/generated from backend/contracts/openapi.json
    npm run generate:check

`tests/api-generated.test.ts` fails when the committed client is stale: after a contract change run
`npm run generate` and commit the result.

## Layout

- `src/api`: generated types and operation table, `client.ts` (X-App on every request, same-origin cookie),
  `access.ts` (login link `#access=` exchange), `hooks.ts` (queries and mutations), `proposed.ts` (reads the
  contract does not define yet).
- `src/mocks`: MSW handlers and an in-memory state built from the contract fixtures (never in production builds).
- `src/features/*`: one folder per screen. `features/wizard` is the first-run wizard, mounted at `/setup/*`: `steps.ts`
  (order and rules, compared with the backend in `tests/wizard-contract.test.ts`), `api.ts` (saving), `steps/` (screens).
  Once setup is finished, `/setup` shows `SetupOverview.tsx` and each screen saves and returns there. `features/sources` is
  the list of companies used by both the wizard and Settings; `state.ts` turns the stored fields into plain words.
- `src/components/ui`: shadcn-style base components. `src/components/charts`: Bklit UI funnel (MIT, see `third_party/bklit-ui/LICENSE`).

## Rules this code keeps

The UI never applies, sends or submits anything. Keys are write-only. Posting and draft text is rendered as text
(no `dangerouslySetInnerHTML`). No external fonts, CDNs or telemetry. Every drag has a keyboard and a menu alternative.
