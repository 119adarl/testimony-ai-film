# Comprehensive Logging Architecture

This document describes a **legally defensible logging architecture** for the testimony‑to‑film pipeline.  The goal is to maintain detailed operational visibility while protecting survivors’ privacy and complying with institutional policies.  Logs are designed to support auditing, troubleshooting, rollback and forensic analysis.

## 1. Log Taxonomy

The system records multiple types of events.  Each entry must include a monotonically increasing **log ID**, a **timestamp (ISO 8601)**, the **project ID**, the **agent or component** generating the log, and relevant metadata.

| Log Type | Purpose | Key Fields | Notes |
|---------|---------|-----------|------|
| **PromptLog** | Captures every prompt sent to an LLM for planning, QA, style enforcement, etc. | `log_id`, `timestamp`, `project_id`, `agent`, `prompt_hash`, `model_name`, `model_version`, `tool_calls`, `redacted_prompt_snapshot` | The full prompt is hashed (SHA‑256); only a redacted snapshot is stored. |
| **ModelLog** | Records model metadata for each call. | `log_id`, `timestamp`, `project_id`, `agent`, `model_name`, `model_version`, `input_tokens`, `output_tokens`, `confidence_score`, `temperature`, `top_p` | Ensures reproducibility and billing reconciliation. |
| **OutputLog** | Stores hashes of LLM outputs. | `log_id`, `timestamp`, `project_id`, `agent`, `output_hash`, `output_summary` | Only the hash and a short summary are stored; raw output is stored in the FilmSpec version file. |
| **AssetLog** | Records generation of images and audio. | `log_id`, `timestamp`, `project_id`, `scene_id`, `asset_type` (image/audio), `seed`, `model_name`, `model_version`, `asset_uri`, `resolution`, `duration` | Enables reproducibility of generative assets. |
| **HumanEditLog** | Records all manual changes by humans (transcript edits, prompt adjustments, style changes). | `log_id`, `timestamp`, `project_id`, `user_id`, `action`, `field_changed`, `previous_value_hash`, `new_value_hash`, `comment` | Supports accountability and traceability. |
| **EthicalOverrideLog** | Records decisions where ethical constraints were overridden by a human or committee. | `log_id`, `timestamp`, `project_id`, `issue_type`, `severity`, `decision`, `justification`, `reviewer_ids` | Provides an audit trail for sensitive decisions. |
| **MetaAgentLog** | Summarises meta‑agent critiques and confidence scores. | `log_id`, `timestamp`, `project_id`, `overall_confidence`, `publish_recommendation`, `issues[]` | Captures final AI self‑assessment. |
| **StateTransitionLog** | Records transitions in the lifecycle state machine. | `log_id`, `timestamp`, `project_id`, `previous_state`, `new_state`, `reason` | Enables rollback and stuck‑state analysis. |
| **RollbackLog** | Records instances where a previous version was restored. | `log_id`, `timestamp`, `project_id`, `rolled_back_from_version`, `rolled_back_to_version`, `initiated_by`, `reason` | Supports rollback traceability. |

## 2. Storage Structure

Logs are stored in an **append‑only** datastore (e.g. PostgreSQL `logs` table or a dedicated log management service).  Each log type can be stored in a separate table or partitioned by project for scalability.  A suggested table schema:

```sql
CREATE TABLE logs (
    log_id            BIGSERIAL PRIMARY KEY,
    project_id        UUID NOT NULL,
    log_type          VARCHAR(32) NOT NULL,
    timestamp         TIMESTAMPTZ NOT NULL DEFAULT now(),
    actor             VARCHAR(64) NOT NULL, -- agent name or user id
    data              JSONB NOT NULL,      -- structured fields specific to log type
    redacted_snapshot TEXT,                -- optional redacted prompt snippet
    hash              CHAR(64),            -- optional output or previous value hash
    notes             TEXT
);

-- Indexes to facilitate auditing
CREATE INDEX logs_project_timestamp_idx ON logs(project_id, timestamp);
CREATE INDEX logs_type_idx ON logs(log_type);
```

Logs are also streamed to an **immutable storage bucket** (e.g. S3 with object lock) for long‑term archival.  Files are organised by month and project ID:

```
logs/
  2026-02/
    project_<UUID>/
      prompts.log
      models.log
      outputs.log
      assets.log
      edits.log
      ethics.log
      meta.log
      transitions.log
      rollbacks.log
```

This directory structure aligns with the storage strategy defined in the `storage_structure.md` document and ensures each project’s logs are kept separate and versioned.

## 3. Redaction Rules

To comply with privacy and legal requirements, logs must be **privacy filtered** before ingestion.  The following principles are enforced:

1. **Avoid logging sensitive data in the first place**.  Developers must not include names, emails, or account numbers in prompts or logs unless absolutely necessary【863042361322857†L197-L203】.  Use unique, non‑identifying codes instead【863042361322857†L315-L320】.
2. **Sanitize before storing**.  Sensitive fields (e.g. names, phone numbers, health data) are masked or hashed before insertion into `logs.data`【863042361322857†L247-L258】.  For example, email addresses are hashed using SHA‑256; credit card numbers are removed entirely.
3. **Segment logs by sensitivity**.  Higher‑risk logs (e.g. HumanEditLog containing personal comments) are stored with stricter access controls and shorter retention periods【863042361322857†L197-L203】.
4. **Role‑based access control**.  Only authorised personnel (e.g. system auditors, ethics officers) can view certain log types.  This prevents unauthorised browsing of sensitive information【863042361322857†L197-L203】.
5. **Retention policy**.  Standard logs are retained for 6 years; highly sensitive logs are deleted after 1 year, unless legal obligations require longer retention.  An automatic purge process removes expired records.

## 4. Audit Export Format

For external audits (e.g. by museum boards or ethics committees), logs can be exported as a **Redacted Audit Report**.  The report comprises:

* A header summarising the project (`project_id`, `title`, `date_created`, `version`)
* A table of contents linking to each log type
* Each log type exported as a **CSV** with the following columns: `timestamp`, `actor`, `action`, `fields...`  Sensitive fields are masked; hashes are included to allow verification without revealing content.
* A cryptographic **integrity checksum** (SHA‑256) for the entire report
* A signed attestation from the system administrator confirming the report’s completeness

Example CSV snippet for `PromptLog`:

```csv
timestamp,actor,prompt_hash,model_name,model_version,tool_calls,redacted_prompt
2026-02-27T10:15:32Z,PlannerAgent,3e4b...,gpt-5-mini,v1.2,planning,None of the names are included.
```

Reports are delivered as ZIP archives containing one CSV per log type and a `manifest.json` file listing the included files and checksums.  External reviewers can independently verify the hashes and confirm that the logs match the signed manifest.

## 5. Rollback Traceability

Every change to a project’s FilmSpec or assets is logged.  When a rollback occurs:

1. **RollbackLog** records the previous version and the new version along with the user initiating the rollback.
2. **StateTransitionLog** records the state change back to an earlier stage.
3. The system copies the restored FilmSpec and associated assets into a new versioned directory, preserving the prior version for audit purposes.

This ensures that auditors can trace any modifications, determine why a rollback happened, and verify that no data was lost.

## 6. Legal Defensibility

By avoiding the logging of personally identifiable information, sanitising data before ingestion and applying strict access controls, the system adheres to privacy guidelines.  Role‑based access, immutable storage and retention policies provide a robust chain of custody.  The structured log taxonomy and export format make it straightforward for external auditors to review the system’s behaviour without exposing sensitive data.  This design follows best practices such as **avoiding logging sensitive data**, **masking or hashing sensitive fields**, **segmenting logs by sensitivity** and **controlling access and retention**【863042361322857†L197-L203】.
