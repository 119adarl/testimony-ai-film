# AI Transparency Report

Each film produced by the testimony‑to‑film platform must be accompanied by a **Transparency Report**.  This report provides an audit trail for museum curators, survivors’ families and the public, documenting exactly how the film was generated, which models were involved and what ethical considerations were addressed.  The report exists in two forms: a machine‑readable JSON document and a human‑readable PDF.

## Report Schema

The machine‑readable report is a JSON object that adheres to the following schema.  Fields are strictly typed and must not include additional keys.

| Field                     | Type      | Description |
|---------------------------|-----------|-------------|
| `film_id`                 | `string`  | Unique identifier for the final film (matches the FilmSpec version ID). |
| `generation_timestamp`    | `string`  | ISO‑8601 timestamp when rendering completed. |
| `models`                  | `object`  | Map of model categories to names and versions used.  Keys include `planner`, `qa`, `image`, `tts`, `meta`.  Values are `{ "name": string, "version": string }`. |
| `agent_passes`            | `array`   | Ordered list of agent names that processed the project (e.g. `PlannerAgent`, `FidelityQAAgent`, …). |
| `ethical_flags`           | `array`   | List of ethical issues identified and resolved.  Each entry is `{ "issue": string, "severity": string, "resolution": string }`. |
| `human_reviewers`         | `array`   | Names or IDs of humans who intervened in the process (editors, curators, ethics panel).  Includes timestamps of their reviews. |
| `confidence_score`        | `number`  | Overall confidence (0–1) from the Meta‑Agent on fidelity, coherence and ethics. |
| `consent_summary`         | `object`  | `{ "verified": boolean, "source": string, "timestamp": string }` indicating consent verification status and origin. |
| `watermark_signature`     | `string`  | Base64‑encoded cryptographic signature embedded in the film and report.  Generated using a private key held by the platform. |
| `report_signature`        | `string`  | Cryptographic signature of the report JSON for public verification. |
| `version`                 | `string`  | Schema version of the transparency report (e.g. `1.0`). |

### Validation Rules

* All fields in the table above are **required**.
* Timestamps must be in ISO‑8601 UTC format.
* `confidence_score` must be a floating‑point number between `0.0` and `1.0`.
* `models` must include each category exactly once; categories not used must have value `null` and must still appear as keys.
* `ethical_flags` should be empty if no issues were found; otherwise each entry must specify the `issue`, `severity` (`minor`, `major`, `critical`) and a brief `resolution`.
* Additional properties at any level are disallowed (`additionalProperties: false` in JSON Schema).

### Common Failure Cases

* **Missing required fields:** any omission (e.g. leaving out `watermark_signature`) invalidates the report.
* **Incorrect types:** values such as strings where numbers are expected cause validation errors.
* **Unknown keys:** inserting new fields outside of schema evolution will be rejected.
* **Invalid confidence range:** scores outside 0–1 are treated as corruption.
* **Model categories missing:** each defined category must appear in `models` even if unused (set to `null`).

### Migration Strategy

The report schema is versioned using the `version` field.  When adding new fields or changing structures:

1. Increment the version number and document changes.
2. Maintain backward compatibility by keeping previous fields until all consumers are updated.
3. Provide an explicit migration script to transform older reports to the new schema.
4. Avoid removing or renaming fields without a deprecation cycle.

## Human‑Readable PDF Template

The PDF version of the transparency report should mirror the information in the JSON but be formatted for easy reading by curators and visitors.  A recommended layout:

1. **Cover Page:** Title (e.g. “Transparency Report – *Testimony of [Speaker Name]*”), film ID and generation date.
2. **Generation Summary:** Short paragraph describing when and how the film was produced.  Include the generation timestamp and a table summarising model versions and agent passes.
3. **Ethics Overview:** List any ethical issues encountered and how they were resolved, referencing specific scenes if applicable.
4. **Human Involvement:** Table of human reviewers (names/roles) and the stages at which they intervened.
5. **Confidence & Consent:** Present the final confidence score with a brief explanation of its meaning.  Summarise consent verification, including source archive and date of verification.
6. **Signatures:** Display the watermark signature and report signature along with QR codes or links for verification.
7. **Appendix:** Definitions of terms (e.g. what constitutes an agent pass) and contact information for further inquiries.

## Public Verification Protocol

To enable the public and partner institutions to verify the authenticity of a film and its report:

1. **Watermark signature:** Each film contains an invisible digital watermark embedding `film_id`, `watermark_signature` and a checksum.  A public viewer can use the platform’s verification tool to extract the watermark and compare it against the report.
2. **Report signature:** The JSON report is signed using the platform’s private key.  The corresponding public key is published.  Anyone can compute a SHA‑256 hash of the report and verify the signature matches.  Altered reports will fail verification.
3. **Open publication:** The platform should publish the report and film metadata to an immutable store (e.g. distributed ledger or institutional repository) so that outside observers can confirm no retrospective alterations have been made.
4. **Audit trail:** Alongside the report, log excerpts referenced in the report (e.g. agent passes, ethical flags, human overrides) should be available for authorised institutional reviewers.
5. **Periodic audits:** The platform will periodically re‑verify old reports using current tools and publish audit results, noting any discrepancies or deprecations.

This transparency reporting system aligns with the broader logging and ethics frameworks documented elsewhere and is intended to withstand scrutiny from partner archives and museum boards.