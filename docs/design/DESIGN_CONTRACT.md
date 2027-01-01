# AegisTrace Console — Frontend Design Contract (v0.9.3)

## Direction
- **Purpose**: AegisTrace console lets security/trust engineers verify, investigate, and prove what happened during AI executions — evidence-first, not a marketing dashboard.
- **Audience**: Security analysts, platform engineers, and audit/compliance leads who repeat daily triage in the console.
- **Tone**: Forensic, calm, precise, infrastructural — "Ledger" design system (`docs/design/aegistrace-design-system.md`), dark-first with a fully designed paper theme.
- **Memorable detail**: The provenance rail + trust-state color/glyph system; every machine value is mono + tabular; deviation visuals (dashed red) appear only when data says so.

## Primary actions and hierarchy
1. **Trust posture first** (Overview): executions by trust state, components by trust state, open detections/incidents.
2. **Drill-down**: Executions → Execution Passport (steps, prompts, outputs, certificate) → Evidence bundle export.
3. **Provenance**: `/app/graph` forward/backward causal traversal with per-hop confidence/basis.
4. **Triage**: Security Centre detections with severity/confidence/basis and feedback actions.
5. **Govern**: Policies, Evidence Centre, Certificates, Incidents, Administration.

## Target viewports
`["390x844", "1440x900"]`

## Constraints (checkable)
- [ ] No stale version text in app chrome (footer reflects 0.9.3).
- [ ] Trust states never carried by color alone: `TrustBadge` includes glyph redundancy and `aria-label`.
- [ ] Overview trust bars use the state's actual palette color (not inherited text color).
- [ ] Empty / loading / error / permission states exist and show a recovery path.
- [ ] Keyboard focus visible (`:focus-visible` accent ring); nav links have `aria-current`.
- [ ] 44px minimum touch targets on mobile nav controls.
- [ ] No layout shift on label/hover changes; long labels wrap/truncate with `title`.
- [ ] Reduced-motion preference disables ambient loops (`@media (prefers-reduced-motion: reduce)`).
- [ ] Contrast: body text ≥4.5:1; trust colors meet design-system table against theme backgrounds.

## Reference observations (local product)
- `frontend/app/globals.css` tokens (Ledger dark + paper).
- `frontend/components/ui.tsx` primitives (Card, StatTile, TrustBadge, SeverityBadge, EmptyState, JsonEvidence).
- `frontend/components/ConsoleNav.tsx` sidebar + mobile bar.
- `docs/design/aegistrace-design-system.md` full spec.

## Content states
| State | Trigger | Visible feedback | Safe next action |
|---|---|---|---|
| Loading | SSR route transition (`/app/loading.tsx`) | Skeleton rows + `role=status` | Wait / cancel by navigation |
| Empty | No executions/detections/investigations | `EmptyState` with explanation + hint | Run demo / open docs |
| Error | Backend unreachable or 4xx/5xx | `EmptyState`/banner with specific message | Retry / check backend |
| Partial | Non-admin role lacks admin/audit data | Page loads with allowed sections; admin-only sections absent | Sign in as admin |
| Success | Action succeeded (feedback/triage, notes) | Inline state update (badge/status) | Continue triage |
| Permission | Unauthorized role | 401/403 handled in UI (login redirect / message) | Sign in / request role |

## Evidence
Rendered evidence is recorded in `.ecc/frontend-evidence/` and validated by the bundled
`frontend-design-direction/scripts/check-evidence.js` checker.
