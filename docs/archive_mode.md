# Archive & Institution Mode

This system must support partnerships with Holocaust archives,
museums and academic institutions.  Such organisations have strict
requirements around consent, attribution, audit logging and
non‑commercial use.  This document defines a specialised mode
tailored for these partners.

## Consent Tracking

* **Consent records** – Use the `consent_records` table to
  store detailed rights information: whether the testimony can be
  used, the license terms (e.g. Creative Commons or custom
  archive licences), expiry dates and any restrictions on image
  generation.
* **Multiple consents** – Some testimonies may have different
  consent versions over time.  The latest record is referenced in
  the FilmSpec metadata.  All usage of the testimony must check
  that consent is valid and unexpired before processing.
* **User confirmation** – When a project is created, staff must
  confirm that appropriate consent exists and assign the correct
  `consent_record_id`.  If consent is missing, the system
  disallows asset generation.

## Attribution Metadata

Projects created under archive mode include additional metadata:

| Field                  | Description                                        |
|------------------------|----------------------------------------------------|
| `archive_source`       | Name of the archive or institution providing the testimony. |
| `collection_id`        | Identifier of the collection within the archive.   |
| `original_id`          | Archive’s original testimony identifier.          |
| `curator_name`         | Person responsible for preparing the project.      |
| `institution_contact`  | Contact info for licensing or rights inquiries.    |

These fields appear in the `projects` and `film_spec_versions`
tables and are included in the FilmSpec metadata.  Attribution is
shown prominently in the film credits.

## Audit Logs

Archives require full traceability.  The system logs:

* All agent prompts and outputs (stored in `film_spec_versions.metadata`).
* All state transitions and regeneration events with user ID and
  timestamps.
* All ethical flags and decisions (in `ethical_flags`).
* Who viewed or downloaded a film (web server logs), if required.

Audit logs are immutable and stored for the life of the project.

## Non‑Commercial Mode

When the project belongs to an archive or museum, the platform
operates in **non‑commercial mode**:

* No advertising or paid upgrades are shown in the UI.
* Download links are restricted to registered users or IP ranges
  specified by the institution.
* Data cannot be used to train commercial models; this is enforced
  via separate compute clusters and flagged in consent records.
* The rendered film includes a watermark with the archive’s logo.

## Content Watermarking

To discourage misuse of generated films, the renderer can embed a
semi‑transparent watermark in a corner of the video.  The watermark
includes the archive’s logo and a unique project identifier.

Watermark injection occurs in the `render_video` task via FFmpeg:

```bash
ffmpeg -i final_without_watermark.mp4 -i watermark.png -filter_complex \
  "overlay=W-w-20:H-h-20" -c:v libx264 -c:a copy final.mp4
```

This positions the watermark 20 pixels from the bottom‑right.

By implementing these archive‑mode features, the platform can
confidently partner with cultural heritage institutions while
respecting rights, attribution and usage constraints.
