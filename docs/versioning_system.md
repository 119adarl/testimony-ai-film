# Project Versioning and Rollback System

To ensure auditability, reproducibility and user control, every
regeneration of a film specification or its assets must be versioned.
This document defines a robust versioning system covering storage
layout, database changes, diff logging and rollback mechanisms.

## Version Identifiers

Each project has a unique UUID.  Every time the `PlannerAgent`
produces a new FilmSpec (due to revisions, QA failures or manual
changes) it assigns a new **version string**.  A simple format is
`v1`, `v2`, `v3`, …, stored in the `projects.current_version` and
`film_spec_versions.version` fields.

## Folder Structure

```
projects/
  {project_id}/
    versions/
      v1/
        filmspec.json
        images/
        audio/
        final.mp4
        subtitles.srt
        qa_report.md
        ethical_flags.json
      v2/
        filmspec.json
        ...
    diffs/
      v1_to_v2.json
      v2_to_v3.json
    current/  (symlink or copy of latest version)
```

* `versions/vN/` contains all assets for that version.
* `diffs/` stores machine‑readable diffs between successive
  FilmSpecs (see below).
* `current/` points to the most recent version for convenience.

Assets are never overwritten.  Old versions remain intact even after
new versions are created.  Lifecycle policies may transition older
versions to cheaper storage tiers.

## Database Schema Changes

The `regeneration_history` table is extended with a `diff` column to
store JSON describing changes between the previous and new
FilmSpec.  The `reason` column records why regeneration occurred
(e.g. “QA revision”, “Manual edit”, “Ethical correction”).

```sql
ALTER TABLE regeneration_history
    ADD COLUMN IF NOT EXISTS diff JSONB;
```

The `film_spec_versions.metadata` JSONB can also include a
`parent_version` field to link to the prior version.

## Diff Format

Diffs are JSON objects summarising changes at a high level, for
example:

```json
{
  "changed_scenes": [1, 3],
  "added_scenes": [5],
  "removed_scenes": [],
  "tone_adjustments": {"scene_2": {"old": "sad", "new": "somber"}},
  "visual_prompt_edits": {"scene_1": {"old": "dark alley", "new": "dim corridor"}},
  "timestamp": "2026-02-28T10:15:00Z"
}
```

Generating a diff involves comparing the old and new FilmSpecs and
listing scene indices where fields differ.  This can be computed by
the orchestrator or by a dedicated differ module.

## Rollback Procedure

1. **Identify target version** – A human selects an earlier version
   (e.g. `v2`).
2. **Restore assets** – Copy or link `projects/{id}/versions/v2`
   contents into `projects/{id}/current` and update object store
   pointer for public download.
3. **Update DB** – Set `projects.current_version = 'v2'` and add a
   regeneration history entry noting the rollback reason.
4. **Cache invalidation** – Invalidate caches for the rolled‑back
   version to ensure subsequent operations use the correct assets.

Rollbacks do not delete newer versions; they simply switch which
version is considered current.  To permanently remove a version
(e.g. due to a rights violation), mark it as deleted in the DB and
create an audit entry.

## Logging Differences and Reasons

Every regeneration and rollback must record:

* `project_id`
* `version`
* `parent_version`
* `reason` – free text, e.g. “QA revision: tone adjustment”,
  “User edit”, “Ethical correction”, “Rollback”.
* `diff` – JSON diff object (as above)
* `timestamp`

These fields allow auditors to trace the evolution of a film and
understand why changes were made【594038910116289†L137-L162】.

## API Implications

The API must expose endpoints to:

1. List available versions (`GET /projects/{id}/versions`).
2. Retrieve diffs (`GET /projects/{id}/diffs/{from}_to_{to}`).
3. Roll back to a version (`POST /projects/{id}/rollback`).

Proper access controls should restrict rollback and diff access to
authorised users.

By implementing this versioning system and diff logging, the
testimony‑to‑film platform gains full reproducibility and the
ability to confidently evolve films while preserving the integrity
of previous versions.
