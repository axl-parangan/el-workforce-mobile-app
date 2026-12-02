# Job reconciliation report (runbook)

`report_job_reconciliation` is a Django management command (ADR 012, Phase 2d;
Phase 2 decision D9). It reads existing jobs and **suggests** which ones may
need to be classified as internal.

## Purpose and limits

- **Advisory only.** It changes nothing: no job, client or audit row is
  written, and it has no `--apply` option.
- **Its suggestions are not business decisions.** They are hints from a
  reviewed keyword list. A person must review every row.
- **No job is classified automatically.** Classification is a separate step,
  done by a Manager or Admin through the audited API workflow
  (`PUT jobs/{id}/client/`, see [jobs.md](../api/jobs.md)). Until Phase 2e
  (not implemented) there are no app screens for it.
- Having **no client is never evidence** of an internal job. Every job that
  existed before `jobs.0002` is client-pending, which is a valid state.

## Running it

Run it from `backend/`, against a copy of the data when possible.

```bash
# Client-pending jobs only (the default), as a table on screen
python manage.py report_job_reconciliation

# Recommended first review: every job, written to a CSV file
python manage.py report_job_reconciliation --scope all --output /tmp/jobs-review.csv

# Replace an earlier report
python manage.py report_job_reconciliation --scope all --output /tmp/jobs-review.csv --overwrite
```

**Recommended initial review: use `--scope all`**, so jobs that already have a
client, and existing internal jobs, are examined too. The rules were drawn from
the company's time-log workbook, and the real job list may differ, so expect to
tune them (see [Changing the rules](#changing-the-rules)).

### Arguments

| Argument | Default | Meaning |
| --- | --- | --- |
| `--output PATH` | none (table on screen) | Write the report as CSV to `PATH` |
| `--overwrite` | off | Replace `--output` if it exists; otherwise the command refuses |
| `--scope pending\|all` | `pending` | `pending`: client jobs without a client. `all`: every job |
| `--include-unmatched` | off | Also list jobs that no rule matched |

The folder of `--output` must exist. The screen always ends with a summary, and
the line `ADVISORY REPORT. No database records were changed.` is printed first
and last.

## What is examined

Only `job_number` and `name`, **each on its own** (never joined). `address` and
`site` are shown in the report but never matched, because words such as
"Office Park Blvd" would give false positives.

### Normalisation

`None` becomes empty; accents are removed ("Administración" matches
"administracion"); text is case-folded; every character that is not a letter or
digit becomes a space; whitespace is collapsed. So `U-HAUL`, `u_haul` and
`U Haul` are all `u haul`.

### Exact and contained matches

Matching is by **whole words**, never by substring ("admin" does not match
"Badminton" or "Administrator Road").

- **Exact:** the whole normalised field equals a listed phrase.
- **Contained:** the phrase's words appear contiguously inside a longer field.

## Categories and approved phrases

Phrases are given normalised (no accents or punctuation).

| Category | Phrases | Behaviour |
| --- | --- | --- |
| `admin-office` | admin, administration, administracion, office, office time, oficina | **Always ambiguous**, even on an exact match |
| `training` | training, staff training, orientation, entrenamiento, capacitacion | **Always ambiguous** |
| `demo` | demo, demo site, test, sandbox | **Always ambiguous** (may mean demolition) |
| `vehicle` | u haul, uhaul, vehicle, company vehicle, truck, van, trailer | Normal tiers |
| `premises` | shop, yard, warehouse operations, warehouse | Normal tiers; `warehouse` alone is at most possible |

Why the first three are always ambiguous: administrative work may be internal or
billable to a client and the business rule is not established; Training
appears in the workbook's time-log notes, not reliably in job names or numbers;
"Demo" may be demolition work for a client.

Time-off categories are not examined.

### Placeholders

`n/a`, `na`, `tbd`, `unknown`, `none`, and values made only of punctuation or
symbols (`-`, `?`) are **placeholders**. They are never an internal
suggestion: `N/A` was used for client work of four clients in the workbook.

## Confidence

| Confidence | Meaning |
| --- | --- |
| `strong` | One ordinary category, an exact match, no counter-evidence |
| `possible` | One ordinary category, a contained match (or an exact `warehouse`), no counter-evidence |
| `ambiguous` | Several categories; any counter-evidence; an always-ambiguous category; or a placeholder next to a category |
| `placeholder` | A placeholder value only |
| `none` | No rule matched |

**Counter-evidence** turns an internal match into `ambiguous`:

- the job already has a client; or
- the job number looks like a client project number: `26-2640-WTR`,
  `2678-STC`, `R0713-E`, `CAT 09-26` (patterns from the workbook).

The `suggestion` column is `internal` (strong or possible), `review`
(ambiguous or placeholder), `none`, or `already_internal` (the job is already
internal; shown for completeness).

## CSV output

- UTF-8 **with a byte-order mark**, so Excel reads accents correctly.
- **Formula-injection protection:** a text cell starting with `=`, `+`, `-`,
  `@`, a tab or a carriage return is prefixed with an apostrophe.
- Columns, in order: `job_id`, `job_number`, `name`, `address`, `site`,
  `status`, `current_kind`, `client_id`, `client_name`, `has_sessions`,
  `suggestion`, `confidence`, `category`, `matched_field`, `matched_text`,
  `rule`, `explanation`.
- **Ordering** is deterministic: confidence (strong, possible, ambiguous,
  placeholder, none), then category, then job number (case-insensitive), then
  id. Repeated runs on unchanged data give identical files.
- **Overwrite:** an existing `--output` file is never replaced without
  `--overwrite`; the file is created exclusively, so a race cannot clobber it.

### `has_sessions`

`true` when **any** work session exists on **any** assignment of the job, in
any state (open or closed; any review status; any assignment status). Those are
the jobs where reclassifying needs a reason, so the explanation says so on
`internal` and `review` rows.

## Read-only guarantees

- The work runs in a transaction whose first statement is
  `SET TRANSACTION READ ONLY`, before any query, so PostgreSQL itself rejects
  any write.
- The transaction is always rolled back at the end. The setting does not leak
  into a surrounding transaction.
- It reads jobs with one streaming query (no per-job queries) and imports no
  services, workflows or API code.
- Tests check that no record or timestamp changes, that no write SQL runs, and
  that PostgreSQL rejects an injected write.

## After the report

1. A person reviews the CSV; the suggestions are not decisions.
2. For jobs that really are internal, a Manager or Admin calls
   `PUT jobs/{id}/client/` (audited; a reason is required when the job has
   sessions).
3. Anything unresolved stays client-pending.

## Changing the rules

The rules live in `backend/apps/jobs/selectors/reconciliation.py` on purpose
(decision D8), and the approved list is pinned in
`backend/apps/jobs/tests/test_reconciliation_rules.py`. Any change is a
reviewed code change that updates both.

See also: [ADR 012](../decisions/012-client-billing.md),
[open questions](open-questions.md) (CB-f, CB-g).
