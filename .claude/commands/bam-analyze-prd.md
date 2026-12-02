# /bam-analyze-prd

Run the full PRD analysis pipeline: catalog → (live inventory) → requirements → structure design → gap report.

## Usage

```
/bam-analyze-prd <prd-path> [prd-stem]
```

Examples:
```
/bam-analyze-prd BAM_PRD_Workflow_FB72_v2.md welded_fatigue_v2     # workflow-style PRD (current)
/bam-analyze-prd BAM_PRD_Workflow_FB72.md welded_fatigue           # legacy type-style PRD
```

## Pipeline

| # | Step | Agent / tool | Output |
|---|---|---|---|
| 1 | Sync standard | `/bam-sync` (pinned release) | `../bam-masterdata` at `BMD_REF` (`tools/cloud_setup.sh`) |
| 2 | Catalog the standard | `bam-masterdata-explorer` → `python tools/build_catalog.py` | `generated/CATALOG.md`, `generated/catalog.json` |
| 3 | Inventory the instance (optional, recommended) | from a committed `generated/live/<instance>_inventory.json` (`tools/openbis_inventory.js`, run by a human in the ELN tab — the only way in cloud sessions, see `CLOUD.md`); otherwise a browser session on the target instance, **read-only** V3 `search*` calls | `generated/live/<instance>_inventory.md` |
| 4 | Transcribe the PRD | `prd-requirements-extractor` | `generated/<stem>/requirements.json` |
| 5 | Design the structure with 2–4 variants (workflow PRDs only) | `structure-designer` | `generated/<stem>/design.json`, `design.md` |
| 6 | Find catalog candidates (script, seconds) | `python tools/catalog_candidates.py design generated/<stem>/design.json -k 8 -o generated/<stem>/candidates.json` | `generated/<stem>/candidates.json` |
| 7 | Classify + options | `gap-analyzer` (REUSE / EXTEND / CREATE / LIVE-ONLY, up to 3 options per entity) | `generated/<stem>/gap-report.md` |
| 8 | **Human review** | — | stop |

Step 2 is skipped if the CATALOG SHA equals `git -C ../bam-masterdata rev-parse HEAD`.
Step 6 runs in the main session (the gap-analyzer has no shell) and must be re-run whenever the catalog
or `design.json` changed; the gap-analyzer stops if the SHAs differ. It replaces the agent's own catalog
searching: matching tolerates non-catalog wording (EN/DE, typos, compounds), the agent only judges.
Legacy type-style PRDs have no `design.json`: skip step 6; the gap-analyzer then searches `CATALOG.md` itself.
Step 3 must never write to the instance. Credentials are never typed by an agent — the user signs in
in the browser and the agent reuses that session, or the user runs a script with their own token.
If the inventory JSON is older than the instance's last known change (or missing in a cloud session),
say so in the inventory MD header and ask for a fresh export instead of guessing.

## Human review checkpoint

```
════════════════════════════════════════════════════════
  Design:     generated/<stem>/design.md
  Gap report: generated/<stem>/gap-report.md
════════════════════════════════════════════════════════
Check:
  [ ] Every workflow step has exactly one location (design.md step→location table)
  [ ] The graph of one specimen is readable (workflow/strukturmuster.md); variants with one recommendation
  [ ] REUSE/EXTEND rows cite file:line; LIVE-ONLY rows name their replacement
  [ ] "Options": pick one option per row where the recommendation says "decide"; check "Design remarks"
  [ ] No new dataset types; no live-only legacy type reused
  [ ] Domain decisions from the PRD are reflected verbatim

Then: /bam-generate-types <prd> <stem> → provisioning (/bam-generate-notebook) → /bam-generate-parser
```

## Anti-patterns
- Do NOT auto-run `/bam-generate-types` — human review is mandatory.
- Do NOT skip the catalog refresh check — a stale catalog causes false CREATE classifications.
- Do NOT treat the live instance as the standard: live-only types are migrated or proposed for PR, not reused.
