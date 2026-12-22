# ADR 017: Job notes

- Status: **Accepted (2026-12-23)**; backend and mobile in CP-15.
- Supersedes [ADR 009](009-job-team-notes.md) (job-based team notes and the
  `workers_can_create_notes` setting) for notes. `team_notes.JobNote` was never wired to an API or
  services and is left unused; dropping it is a later cleanup.
- Builds on ADR 011 (capabilities) and the scope selectors in `apps/jobs/selectors/scope.py`.

## Context

Crews need to leave each other short instructions and updates on a job. ADR 009 sketched a model
and a company setting but no rules that matched how jobs are staffed.

## Decisions (confirmed by the product owner)

| # | Decision |
| --- | --- |
| N1 | **"Assigned" means an active `JobAssignment` on the job**, exactly as `scope.assigned_jobs` defines it. A Crew Leader leading a job has one (`scope.managed_jobs`). The helpers are reused; there is no second definition. |
| N2 | Notes are **separate entries** on a job: plain text, 1 to 2,000 characters after stripping, line breaks kept. No markdown, links, attachments or notifications. |
| N3 | **Assigned users (any role)** see, add and edit any note on the job, and delete notes. **Managers and Admins** see every job's notes and delete for moderation; they add or edit only when assigned to the job themselves. **Everyone else has no access**: people whose assignment ended, and Crew Leaders who can see the job (`jobs.view_any`) but are not assigned. They get **404**, as for an invisible job. Losing the assignment removes access on the next request. |
| N4 | Edits are audited. A note stores its author, `created_at`, `last_edited_by`, `last_edited_at` and a `version`. Every change appends a `JobNoteRevision` (note, action, text, edited_by, edited_at, version): creation, each edit, and deletion. Revisions are append-only (model and queryset guards, read-only admin). |
| N5 | An edit sends the `version` it started from. If the note has moved on it is refused with **409 `note_edit_conflict`**, with the current text, version and editor in the details. Nothing is silently overwritten. |
| N6 | Delete is a **soft delete** (`deleted_by`, `deleted_at` set together, a revision row, and the version goes up). A deleted note leaves the list and cannot be edited (409 `note_deleted`). There is no restore yet. |
| N7 | Newest first by `created_at`. The app shows "Edited by <name> at <time>" once a note has been edited. |

## Implementation notes

- Company-wide access ("every job") is `jobs.edit_any`, the marker ADR 011 already uses for
  Managers and Admins. No new capability.
- The services (`apps/jobs/services/notes.py`) lock the note row, re-check N3 against the **current**
  assignment inside the transaction, then write the note and its revision. The order of refusals is
  403 `note_not_editable`, 409 `note_deleted`, 409 `note_edit_conflict`.
- Job payloads carry `can_view_notes` and `notes_count` (0 when the viewer may not open notes).
- An edit that leaves the text unchanged writes no new version and no revision.
- Line breaks are normalised to `\n` before the limit is counted, so the app's character counter
  and the server agree.
- The database enforces non-blank, at most 2,000 characters, `deleted_by`/`deleted_at` together and
  `version >= 1`.
- Reading works offline from the app's cache; adding, editing and deleting are online only and
  nothing is queued.

## Consequences

- A Manager who is not assigned can read and delete but not write, which keeps notes the crew's
  own voice while allowing moderation.
- A worker who is removed from a job keeps no access to notes they wrote; their notes stay, shown
  under their name.
- `jobs.0003` adds two tables. `team_notes.JobNote` stays in the schema, unused.
