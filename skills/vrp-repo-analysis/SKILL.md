---
name: vrp-repo-analysis
description: vrp full-repo analysis with a fixed 18-section English report template (vrp-report-tpl) - zero-drift md report covering every read-only vrp analysis face (assess/run/s2/status/brief/findings/groups/profile/graph/complexity/testdebt/cochange/timeline/coverage + enforce/seams/layermetrics/pitindex status lines + sqlite distribution queries). Every number in the report comes from tool output, none hand-typed. Use when the user asks to analyze a local repo with VRP/vrp and produce an md analysis report - triggers include "vrp analysis", "analyze this project/repo", "repo health check", "pre-refactor checkup", "vrp-report".
---

# vrp-repo-analysis: fixed-template repo analysis report

Scenario skill: run the full read-only vrp battery against a target repo and
emit one md report from a fixed 18-section template. Zero drift - section
order, titles, and the template version are frozen. Each section carries a
fill mode: **[direct fill]** = paste/lightly reformat tool stdout or JSON
fields, never touch the numbers; **[compose]** = synthesis, but every cited
number must come from tool output; **[status line]** = one fixed line. The
whole pass is read-only: no target-repo code changes (`.vrp/` artifact dir
excepted), no transact / curate / propose / scaffold write-path commands.

The report is emitted in English; the template block below is the literal
output format.

## Prerequisites

- Invoke from the **VRP repo root**: `python -m vrp <cmd> <target-repo-abs-path>`
  (live source, 0.2.0). **A globally installed `vrp.exe` may be stale
  (0.1.3 seen in the wild) - do not use it**; when in doubt check
  `python -m vrp --version`.
- PowerShell 5.1: set `$env:PYTHONIOENCODING='utf-8'` (CJK output); complex
  inline `python -c` gets mangled by PS - write query scripts to .py files
  first; dump JSON with `| Out-File -Encoding utf8` and read back with
  `encoding='utf-8-sig'` (BOM).
- Exclusion scope: when the user names an exclusion (e.g. `docs/**`), pass
  the same `--exclude` to **both** `run` and `s2` (two layers, both
  required: the ETL layer governs facts.db, the s2 layer governs the
  worktree scan surface). No user-specified exclusion = no flag, but report
  §1 must still say "Exclusions: none".

## The 16-step battery (run in full, fixed order; `<R>` = target repo abs path)

```
 0. git -C <R> log --oneline -1 ; git -C <R> status --short
 1. python -m vrp assess <R> --json          # T10 fit assessment: language census / engine capability / dirty snapshot / verdict
 2. python -m vrp run <R> --reindex [--exclude GLOB...]   # S0→S1→ETL→xcheck builds facts.db
 3. python -m vrp s2 <R> [--exclude GLOB...] # six-engine pathology
 4. python -m vrp status <R> --json
 5. python -m vrp brief <R> --json           # T12 executive summary: debt / risk concentration / trend arrows
 6. python -m vrp findings <R> --json --limit 60
 7. python -m vrp groups <R> --json          # root-cause groups (multi-member clusters)
 8. python -m vrp profile <R> --json         # Gini / concentration / hubs
 9. python -m vrp graph <R> --json           # PageRank + LPA communities
10. python -m vrp complexity <R> --json --limit 40
11. python -m vrp testdebt <R> --json --limit 20
12. python -m vrp cochange <R> --json        # git co-change coupling
13. python -m vrp timeline <R> --samples 12  # git evolution / decay timeline
14. python -m vrp coverage <R> --json        # index coverage gaps
15. four status lines (run each; record honest skips too): enforce / seams / layermetrics / pitindex
16. distribution queries (sqlite script, below) -> kind×source / by-dir / by-file top15
```

## The report template (18 sections + appendix, fixed zero drift)

Output location: `<target-repo>\vrp-analysis-report-<YYYY-MM-DD>.md`;
same-day reruns mark `(vN)` in the filename and overwrite the previous
version. Every section carries its fill mode (direct fill / compose /
status line). Compose sections have line caps to prevent bloat.

````markdown
# VRP Repository Analysis Report — {repo name}

> Template vrp-report-tpl v2 · VRP {version} · {date} · HEAD {short sha}

## 1. Scope & Metadata [direct fill]
- Target: {abs path} · branch {branch} · HEAD {short sha} ({commit subject})
- Working tree: {dirty file count + one-line summary}
- Exclusions: {--exclude globs, or "none"}
- Language census (assess): {language × files × lines table}
- Engine fit (assess): s7 {available language count} gates · mutate engines {list} · verdict: {assess.verdict}
- Warnings (assess.warnings): {one per line; "none" if empty}

## 2. Verdict [compose]
≤5 lines. Attach the five-dimension rating table (four grades only: excellent / good / fair / poor):

| Dimension | Grade | One-line basis |
|---|---|---|
| Structure | | |
| Pathology | | |
| Complexity | | |
| Testing | | |
| Evolution | | |

## 3. Executive Summary · Tool Version [direct fill]
brief: {debt per_1000_symbols} per 1000 symbols · risk-concentration top-files table · trend-arrow table (trend.by_pathology directions).

## 4. Overview [direct fill]
status counts table (symbols/edges/linkage/findings/xcheck ledger/file_hashes) + one line of edge-evidence composition.

## 5. git Evolution [direct fill + compose ≤5 lines]
Paste timeline stdout verbatim - sparklines, sampling table, turning points (middle sampling rows may be dropped if long; keep first/last and turning points);
then ≤5 lines of evolution narrative (growth shape / turning day / recent churn).

## 6. Pathology Engines (s2 six engines) [direct fill]
Paste s2 stdout engine lines verbatim (ast-grep/security/bandit/dead-code/p4/p2 + honest skip lines such as knip).

## 7. Pathology Distribution [direct fill]
Distribution query output -> two tables: kind×source×count; by-dir (src/tests/tools/docs/other).

## 8. Findings Ranking (Top 20) [direct fill]
findings --json -> table: id · pathology · kind · file:line · score.

## 9. Root-Cause Groups (multi-member clusters) [direct fill]
groups --json -> table: cluster size · pathology/kind · sample file:line (list all multi-member groups or top 20).

## 10. Hotspot Files [direct fill]
by-file top 15 -> table: file · findings count · one-line composition.

## 11. Structure Profile [direct fill + compose ≤5 lines]
profile: hubs fan-in/fan-out top5 each · one line of Gini/concentration;
graph: nodes/edge pairs · PageRank top10 · community count/largest community;
then ≤5 lines of structural interpretation.

## 12. Layers & Modules [status line ×4]
- enforce: {ok: N P9 rules / skipped: reason}
- seams: {ok: N cross-module edges / skipped: reason}
- layermetrics: {ok: N layers / skipped: reason}
- pitindex: {ok: N entries / skipped: reason}

## 13. Coupling (co-change) [direct fill]
cochange summary one line + top 10 pairs table (file_a/file_b/support/conf_max).

## 14. Complexity [direct fill]
complexity summary (function count / avg CC / over-threshold count / max) + top 10 functions table (file · name · line · CC · cognitive).

## 15. Test Debt [direct fill]
testdebt: formula one line + counts one line + top 10 table (symbol · file · chg/cc/fan_in · risk).

## 16. Coverage & Cross-Validation [direct fill]
coverage: gap count + distribution by kind (not_indexed_dir/file/parse_partial counts and samples);
xcheck: ledger rows · agreement % · ca_only/cbm_only.

## 17. Honest Boundaries [fixed checklist]
Enumerate every skip / degrade / scope limitation of this round (engine skips, structure not curated, timeline historical-scope note, fixture-style test-debt interpretation limits, ...). Write "no degradation this round" if none - this section is never omitted.

## 18. Action Recommendations [compose]
Ordered by leverage, numbered list, one line of justification each (citing numbers above).

## Appendix. Reproduction Commands [direct fill]
The command block actually executed this round (including --exclude scope), copy-paste reproducible.
````

## Fill discipline

- Numbers and paths in direct-fill sections come **verbatim from tool
  output**; reformatting is fine (JSON -> table), semantics are not.
- A field the tools did not produce: write "no data this round + why",
  never invent it.
- The template version `vrp-report-tpl v2` goes in the report header; any
  template change must bump the version and update this skill in the same
  commit.
- The 18 section titles and their order never change; an empty section says
  "no content this round", it is never deleted.

## Distribution query script (write to a .py in a temp dir and run; no inline -c)

```python
# -*- coding: utf-8 -*-
import sqlite3

con = sqlite3.connect(r"<R>\.vrp\facts.db")
print("--- kind x source ---")
for r in con.execute(
    "select pathology, kind, source, count(*) from findings "
    "group by pathology, kind, source order by count(*) desc"
):
    print(r)
print("--- by top-dir ---")
for r in con.execute(
    "select case when file_path like 'docs/%' then 'docs/' "
    "when file_path like 'tools/%' then 'tools/' "
    "when file_path like 'tests/%' then 'tests/' "
    "when file_path like 'src/%' then 'src/' else 'other' end as d, "
    "count(*) from findings group by d order by 2 desc"
):
    print(r)
print("--- by file top 15 ---")
for r in con.execute(
    "select file_path, count(*) from findings group by file_path "
    "order by 2 desc limit 15"
):
    print(r)
```

## On-demand commands (not in the battery; run only when the user asks or the report needs a drill-down)

| Command | Purpose | When |
|---|---|---|
| `xcheck-explain` | plain-language explanation of xcheck deltas (symptom -> cause -> fix) | agreement rate suspiciously low |
| `score <id> --weights` | score decomposition of one finding | disputing a score |
| `dossier --task T1-T4` | five-view info assembly | about to act on the report |
| `testcov --file <f>` | per-file static linkage vs measured coverage reconciliation | suspecting fake linkage |
| `impact <symbol>` | change blast-radius BFS | about to modify a symbol |
| `xrepo` | multi-repo federated query | cross-repo comparison |
| `pitindex` | pitfall -> regression index | repo has 踩坑历史.md (else honest skip status line) |
| `golden / mdcode / argcheck` | golden truth / doc code block / parameter-level reconciliation | respective targeted doubts |
| `sweep` | threshold sensitivity scan | choosing thresholds |

## Honesty rules

1. Every number comes from tool output, none hand-typed.
2. Read-only: no target-repo code changes (`.vrp/` artifact dir excepted).
3. Zero template drift: 18 section titles, order, and version are frozen.
4. The honest-boundary section (§17) is never omitted.

## Related

- Fixing what the report found (single finding) -> `skills/vrp-loop/` (transaction gate)
- Structure curation to unlock enforce/seams/layermetrics -> `skills/vrp-curation/`
- Read-first archaeology / Q&A scenarios -> `skills/vrp-archaeology/`
- Review / audit scenarios (SARIF, test-story reconciliation) -> `skills/vrp-review/`
