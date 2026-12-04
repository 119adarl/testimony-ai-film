# FilmSpec Schema Details

This document supplements the machine‑readable JSON Schema (`schema/filmspec_schema.json`) by explaining the validation rules in plain English, enumerating common failure cases and outlining a strategy for migrating the schema as new requirements arise.

## Overview

The FilmSpec schema defines the **contract** between all parts of the testimony‑to‑film system. Every component that generates, reads or transforms FilmSpec objects MUST respect this contract. The schema uses the [JSON Schema draft 2020‑12](https://json-schema.org/draft/2020-12/release-notes.html) standard and declares `additionalProperties: false` at each level to prohibit unrecognised keys.

## Validation Rules (Plain English)

### Top‑Level Object

* **Required fields:**
  - `version` – Must match the pattern `vN` where *N* is a non‑negative integer (e.g. `v1`). The version increases each time the FilmSpec is regenerated.
  - `created_at` – An ISO 8601 date‑time when the FilmSpec was first generated.
  - `source_archive` – A non‑empty string identifying the archive (or URI) where the testimony originates.
  - `speaker_name` – The name of the person giving the testimony (1–100 characters).
  - `year_recorded` – An integer between 1900 and 2100 indicating when the testimony was recorded.
  - `language` – A BCP 47 language tag such as `en` or `de-DE`.
  - `consent` – A nested object describing usage rights. At minimum, it must specify whether rights are granted.
  - `qa_status` – The current quality‑assurance state; one of `draft`, `under_review`, `approved`, `revisions_required`, `rejected`.
  - `scenes` – A non‑empty array of scene objects (between 1 and 20 scenes).

* **Optional fields:**
  - `updated_at` – When the FilmSpec was last modified.
  - `archive_record_id` – A reference used by the source archive to locate the original testimony record.
  - `style_profile_id` – Identifier of the visual style profile used.
  - `ethical_flags` – An array of ethical issues discovered during analysis.
  - `regeneration_history` – An array tracking prior versions.

* **Disallowed:** Any additional keys not defined in the schema.

### Scenes Array

* Scenes must be provided in an array of length ≥ 1 and ≤ 20.
* Each scene’s `index` must be a non‑negative integer that matches its position in the array (i.e. the first scene has `index` 0, the second has 1, etc.).
* Each scene must define a deterministic 8‑character hexadecimal `id`. This can be generated as a hash of the scene’s contents or any other deterministic algorithm; it must not collide across scenes.
* **Required scene fields:**
  - `narration` – Non‑empty string (max 2000 characters) containing verbatim transcript text.
  - `visual_prompt` – Non‑empty string (max 2000 characters) describing the requested visual.
  - `tone` – One of the enumerated values: `somber`, `hopeful`, `reflective`, `urgent`, `resilient`, `neutral`.
  - `duration` – Integer seconds (1–300). This limits scene lengths and ensures a consistent pacing.
  - `confidence` – Float in the range [0, 1] representing the model’s self‑assessed fidelity to the transcript.
  - `image_uri` and `audio_uri` – Non‑empty strings pointing to the generated assets.
* **Optional scene field:** `qa_status` – `pending`, `passed` or `failed`.
* No other keys are allowed at the scene level.

### Consent Object

* Must specify a boolean `rights_granted`. If false, the pipeline should halt generation.
* May include a human‑readable `license` string (e.g. “CC BY‑NC”) and an `expiry` date.
* May include a free‑form `terms` string for additional usage conditions.
* Any unspecified keys are rejected.

### Ethical Flags

* An array of objects describing issues discovered during QA.
* Each flag identifies the scene index, a short code for the issue, a severity (`minor`, `major`, `critical`) and optional notes.

### Regeneration History

* An array of records documenting why and when previous versions were replaced.
* Each record lists the `version`, `reason` (max 200 characters), a `timestamp` and an optional `diff` object describing changes.

## Common Schema Failure Cases

The following scenarios will fail validation:

1. **Extra Keys:** Adding custom properties anywhere in the FilmSpec (e.g. adding `director` to the top level) will be rejected because `additionalProperties` is set to false.
2. **Tone Mismatch:** Using a tone not listed in the enumerated set (e.g. `angry` or `joyful`) will cause validation to fail.
3. **Scene Index Out of Order:** If the scene array is not strictly ordered starting at 0 (e.g. indices `[0,2,1]`), validation fails. The system must ensure scenes are sequential.
4. **Invalid Language Tag:** Providing a language string that doesn’t match the BCP 47 pattern will fail (e.g. `english` instead of `en` or `en-US`).
5. **Missing Consent Information:** Omitting the `consent` object or failing to include `rights_granted` will invalidate the spec. The pipeline should block generation until consent is provided.
6. **Overly Long Texts:** Narration or visual prompt strings longer than 2000 characters exceed the max length and will cause validation failure.
7. **Missing Required Scene Fields:** If any required scene property is missing (e.g. no `audio_uri`), the spec is invalid.
8. **Scene Count Exceeds Limits:** More than 20 scenes will fail validation.
9. **Mismatched Scene ID Pattern:** If a scene’s `id` is not exactly eight hexadecimal characters, validation fails.

## Migration Strategy

As the FilmSpec evolves, backward compatibility must be maintained or documented migrations must be performed:

1. **Version Field:** Always increment the `version` string whenever the schema or any controlled field definition changes. Tools reading FilmSpec should use the version to decide which parser to apply.
2. **New Required Fields:** When adding a required property, supply a sensible default for existing FilmSpecs via a migration script or update them manually. Record this in `regeneration_history` with a reason like `schema_upgrade`.
3. **Enumerations Expansion:** When adding new tones or states, update both the schema and all consumers. Old specifications remain valid because the `enum` now accepts more values. Deleting values is discouraged as it makes older specs invalid.
4. **Relaxing Constraints:** If limits (e.g. maximum scene count) are increased, older FilmSpecs remain valid. Decreasing limits requires manual review of existing specs.
5. **Deprecated Fields:** Mark fields as deprecated in the description but keep them accepted until a scheduled removal. Plan removal for a major version increment.
6. **Cross‑Version Validation:** Implement a schema registry that stores multiple versions of the schema. Validate each FilmSpec against the version specified in its `version` field. Tools should be able to read older versions and migrate them on the fly when needed.

## Summary

The redesigned FilmSpec schema formalises the structure of testimony film projects, enforces consistency across scenes and prevents unplanned extensions. Combined with the plain‑language rules above, this schema provides a strong foundation for automated validation, human oversight and long‑term archival preservation.