---
name: vrp-loop
description: AI restructuring loop over the vrp MCP tools - navigate by fid, verify call edges, produce contract transactions, preview diffs, run them through the G0-G6 gates, read verdicts, fix-and-retry (max 3 per transaction). Use whenever an agent connected to a vrp MCP server must refactor, restructure, rename, move or delete symbols, or execute any change to a repo whose fact layer vrp manages - even if the user just says "clean this up", "rename X" or "extract this module".
---

# vrp-loop: AI restructuring loop protocol v2

## Prerequisites

- MCP server connected (`vrp mcp <repo>`, stdio, per-repo binding; `pip install -e ".[mcp]"`)
- Fact layer built (facts.db exists; if nav_* reports facts.db missing, ask the user to run `vrp run <repo>` first)
- Transaction contract: `docs/契约/事务契约.md` (schema / gate codes / production guide - read before producing)

## The 8-step loop

1. **Locate**: `vrp_query(query_type=search, target=<query>)` for candidate symbols (fid handles + file_path)
   - For the global map first call `vrp_query(query_type=architecture)` (prefers the AI-curated structure; directory aggregation fallback)
2. **Drill down and verify**: `vrp_query(query_type=module, target=<file_path>)` -> `vrp_query(query_type=symbol, target=<fid>)`
   - **Full-chain drilling**: keep drilling caller/callee fids until the blast radius is closed
   - Do not read raw source as a source of cognition - use the layered interfaces (`vrp_query(query_type=facts, target=<sql>)`, dossier)
3. **Produce the transaction**: assemble tx_json per the contract (`{"id","type","summary","declared_moves","edits"}`)
   - **Minimal transactions**: one intent per transaction; edits are full-file overwrites (fetch current content first)
   - T1 declared_moves must be complete (base them on symbol/qualified_name query results, never memory)
4. **Preview**: `tx_preview(tx_json)` - read the unified diff, confirm the change surface matches the declared intent
5. **Run**: `tx_run(tx_json)`
   - T4 returns needs_confirmation - **do not retry**; summarize the diff and hand it to the user for manual release (CLI `vrp transact --confirm`)
6. **Read the verdict**: `vrp_query(query_type=tx_verdicts)` (target=<tid> for a single record); on failure read `failed_gate` + `failed_codes`
7. **Fix and retry**: repair tx_json per the failure codes, preview -> run again; **max 3 retries per transaction** - after 3 failures change approach or drop the target and tell the user why
8. **Regression**: when the batch is done, ask the user to run `vrp run <repo>` to rebuild the fact layer + `vrp dossier` to re-check pathology (open verdicts feed into the dossier evidence section automatically)

## Worked example: rename a function (T1)

Goal: rename `p.a.old` -> `p.a.new` and update the two import sites.

1. `vrp_query(search, "old")` -> fid `S7`, file `pkg/a.py`, qualified_name `p.a.old`
2. `vrp_query(callers, "S7")` -> fids `S21` (pkg/b.py), `S34` (pkg/c.py) - blast radius closed at 2 callers
3. Produce tx_json (fetch current file content first; edits are full-file overwrites):

```json
{
  "id": "tx-rename-old",
  "type": "T1",
  "summary": "rename p.a.old -> p.a.new",
  "declared_moves": [{"from": "p.a.old", "to": "p.a.new"}],
  "edits": [
    {"file": "pkg/a.py", "op": "modify", "content": "def new():\n    return 1\n"},
    {"file": "pkg/b.py", "op": "modify", "content": "from .a import new\n..."},
    {"file": "pkg/c.py", "op": "modify", "content": "from .a import new\n..."}
  ]
}
```

4. `tx_preview(tx_json)` -> diff touches exactly 3 files, rename declared -> matches intent
5. `tx_run(tx_json)` -> verdict PASS, gate G0-G5 green, git commit created
6. `vrp_query(tx_verdicts, "tx-rename-old")` confirms `committed`

## Enforcement loop (S7)

Once a structure is ingested (`curate_submit` kind=structure), run `enforce()`:
- Broken layer contracts become P9 findings (idempotent replace-all) - feed them back into the loop as refactor targets
- Honestly skipped when no structure or status is not active

## Drift handling

Curated artifacts go stale as transactions land. `vrp_query(query_type=drift)` (read-only) reports per-artifact `fresh` / `missing_fids` / `missing_edges` plus relocation candidates from the fid ledger:
- A unique qualified_name candidate yields a direct `remap` (old fid -> new fid); re-curate with the remap and `curate_submit` again (full re-validation, no bypass)
- Non-empty `summary.active_but_drifted` means a hole in the revalidation chain - report it to the user immediately

## Failure code quick reference (contract §4)

| Code | Meaning | Fix direction |
|---|---|---|
| `gate/G0/apply-edits` | target missing/already exists | check file path and op; nav_module for current state |
| `gate/G1/parse-errors` | edit introduced syntax errors | regenerate full content |
| `gate/G2/static-check` | lint/typecheck failed | read detail, fix lint |
| `gate/G3/test` | tests failed | read detail.failed test names; transaction bug or stale test? |
| `gate/G4/undeclared-change` | T1 has undeclared symbol changes | complete declared_moves or split the transaction |
| `gate/G4/dangling-reference` | T2 removed a still-referenced symbol | shrink the deletion scope |
| `gate/G4/edge-mismatch` | T1 usage edges not preserved | missed a caller; verify via nav_symbol callees |
| `gate/G4/verify-broken` | code-atlas verify_changes BROKEN | structural breakage, redesign |
| `gate/G4/structural-change` | undeclared content change (difftastic) | revert the sneak edit or declare it honestly and change tier |
| `gate/G5/deadcode-increase` | T2/T4 introduced new dead code | delete the new dead paths |

## Trust modes (design doc v7 §3.3)

| Mode | Behavior | Deliverable |
|---|---|---|
| Supervised (default) | user approves each decision point (curate reject / T4 confirm / render material) | per-round verdicts + briefing material |
| Trust | zero interruptions across multi-round refactors | initial-vs-final comparison |

**Trust-mode flow**: `session(action=begin, target=<note>)` -> run the 8-step loop as usual (multiple rounds, uninterrupted) -> `session(action=end)` -> `session(action=report)` (count diff over four groups + side-by-side L0 graphs + verdict timeline within the window, written to the session directory report.html).
- The T4 safety gate does not open in trust mode: `tx_run` still always returns needs_confirmation - avoid T4 during the session, or leave T4 for manual handling after session_end
- Initial-vs-final comparison is the honest "side-by-side + counts" version; no graph diff (fid content is sensitive and always changes after refactors)

## Red lines

- **Never read raw source as cognition** (only fall back to query_facts when interfaces cannot answer)
- **Never release T4** (needs_confirmation means stop and hand over to a human)
- **Max 3 retries** per transaction
- **Never invent fids/qualified_names** (if the interfaces cannot find it, it does not exist)
- **Default output language is English** for everything you produce through vrp (curated artifacts, summaries, responsibilities), unless the user explicitly requests another language

## Related

- Curation loop (slices/structure) -> `skills/vrp-curation/` (curate_submit validation -> nav_slice drill-down -> drift remap)
- Read-first scenarios (understand/rot history) -> `skills/vrp-archaeology/`
- Evidence-based review -> `skills/vrp-review/`
- Reporting loop -> render tool: `render(kind=verdicts)` (T4 briefing), `render(kind=slice, target=<slice_id>)` (business-line Mermaid source), `render(kind=report)` (full static report at `.vrp/report/` - the user-facing product: how-to-read guide, AI-curated overview, pathology checkup in plain language, deep data folded for agents)
- Transaction schema authority: `docs/契约/事务契约.md`; curated-artifact schema authority: `docs/契约/梳理工件契约.md`
