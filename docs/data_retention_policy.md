# Data Retention and Deletion Policy

This policy sets out how the testimony‑to‑film platform stores, encrypts, retains and deletes all data involved in the generation of animated films from survivor testimonies.  It is designed to comply with **GDPR**, other privacy regulations and archival best practices.  Each project must adhere to this policy and any deviations require approval by the platform’s Data Protection Officer (DPO) and the partner institution.

## 1. Data Categories & Retention Periods

| Data Type               | Description | Encryption & Storage | Retention Period | Deletion Trigger |
|-------------------------|-------------|----------------------|------------------|-----------------|
| **Raw Transcripts**     | Original text or audio files received from archives or interviewers. | Encrypted at rest using AES‑256; stored in a segregated “vault” bucket with strict ACLs. | **Active use**: until the film is approved.  **Post‑publication**: retained for **5 years** for audit and potential re‑generation, unless a shorter period is mandated by the source archive. | When the retention period lapses or upon archive’s written request or subject’s right‑to‑be‑forgotten invocation. |
| **Generated Images**    | AI‑generated scene images. | AES‑256 encrypted at rest; stored in versioned S3 buckets. | Retained for **5 years** after publication. | Upon retention expiry or re‑planning. |
| **Audio**               | AI‑generated narration clips and cleaned original audio. | AES‑256 encrypted at rest; stored separately from transcripts. | **5 years** post‑publication. | Upon retention expiry or subject/curator request. |
| **Intermediate Assets** | Partial outputs such as planning drafts, scene specs, and QA reports. | Encrypted using AES‑256; stored in project subfolders. | **2 years** after film publication. | Automatically purged after retention period unless litigation hold applies. |
| **Logs**                | System logs capturing prompts, model versions, hashes, and decision flow (redacted to remove PII). | Stored in an append‑only log database; encrypted at rest; separated by sensitivity level【863042361322857†L197-L203】. | Retained for **6 years** for compliance and auditing. | Deleted after retention period. Highly sensitive logs may be purged earlier (1 year) in accordance with privacy obligations【863042361322857†L247-L258】. |
| **Human Edits**         | Changes made by editors, curators and reviewers during human‑in‑the‑loop steps. | Stored as structured diff files; encrypted at rest. | **6 years** post‑publication. | Deleted upon retention expiry. |
| **Consent Records**     | Documentation of consent from survivors or rights holders.  Includes signatures, dates and scope. | Digitally signed and encrypted; stored in a dedicated consent ledger; access restricted to authorised roles. | Retained indefinitely, or until the individual or archive exercises their right to withdraw consent. | Deleted immediately upon a valid withdrawal of consent request, after ensuring legal obligations permit deletion. |

## 2. Encryption Standards

* **At Rest:** All data stored on disk or in object storage must use AES‑256 or stronger encryption.  Keys are managed by a Key Management Service (KMS) with role‑based access control.  Consent records use an additional layer of asymmetric encryption for signature verification.
* **In Transit:** All communications (including between microservices, external APIs and client browsers) must be encrypted with TLS 1.2 or higher.
* **Hashing:** Sensitive log contents (e.g. prompts, personal identifiers) are hashed (SHA‑256) before storage.  Only salted hashes are stored to prevent reconstruction of original data.

## 3. Data Deletion Protocol

When data reaches the end of its retention period or a valid deletion request is received, the following steps apply:

1. **Locate Data Across Stores:** Identify all files, database entries and backups containing the subject data using the project’s index and log references.
2. **Secure Delete Active Copies:** Remove data from live databases and storage buckets using provider’s secure deletion APIs to ensure physical blocks are overwritten or cryptographically shredded.
3. **Purge Replicas:** Remove the data from replicated storage zones and content distribution networks.
4. **Update Logs:** Append a deletion entry to the audit log, including timestamp, reason and the identity of the authorised operator.
5. **Verify Removal:** Conduct a cross‑check by the Data Protection Officer to confirm that all known instances of the data have been purged.
6. **Update Versioning:** Mark FilmSpec versions referencing deleted content as expired; future regenerations must not reference purged assets.

## 4. Archive Revocation Protocol

Archives that provide original materials may revoke consent or require removal of testimonies:

1. **Revocation Request:** The archive sends a signed request specifying the material to be removed and evidence of rights.
2. **Verification:** The DPO verifies the authenticity of the request and checks contractual obligations (e.g. minimum retention).  If valid, the project enters a **revoked** state.
3. **Immediate Takedown:** All published films and transparency reports associated with the revoked testimony are removed from public access.  Watermarks are used to trace and remove copies.
4. **Data Purge:** All associated transcripts, generated assets and logs are deleted following the Data Deletion Protocol.
5. **Audit Update:** A public notice is added to the transparency portal indicating the removal due to archive revocation.

## 5. Backup Purge Strategy

Backups are necessary for reliability but pose a risk for privacy.  The platform implements:

* **Immutable Backups:** Backups are encrypted and stored in a separate fault domain.  They cannot be modified except via deletion policies.
* **Short Retention:** Backups containing raw transcripts and consent data are retained no longer than **90 days**.  Other backup tiers can persist for **1 year**.
* **Scheduled Purge Jobs:** Automatic jobs purge expired backups monthly, verified by checksum reports.
* **Confidentiality:** Access to backups is restricted to operations personnel with multi‑factor authentication.

## 6. Right‑to‑Be‑Forgotten Handling

Individuals (survivors or their authorised representatives) have the right to request deletion of personal data.  The platform respects this right unless legal obligations require retention.

1. **Receive Request:** The requester submits a signed deletion request specifying which testimonies or personal data to remove.
2. **Confirm Identity & Scope:** The DPO verifies identity and ensures the request pertains to the requester.  The scope of data (transcripts, images, audio, logs) is determined.
3. **Assess Legal Obligations:** Check if the data is required for ongoing legal proceedings or regulatory compliance.  If so, inform the requester of the retention need.
4. **Execute Deletion:** If no restrictions apply, follow the Data Deletion Protocol to remove all personal data.  Anonymised or aggregated data may be retained for statistical purposes.
5. **Notify Archive:** Inform any partnered archives and downstream publishers of the deletion to ensure removal from derivative works.
6. **Document:** Record the request and actions taken in the consent ledger and deletion log.

## 7. Compliance and Review

* **Policy Review:** The Data Protection Officer and Legal team review this policy annually and whenever relevant laws change.
* **Employee Training:** All team members working on the system receive training on data protection, retention, and deletion procedures.
* **Incident Response:** Any data breach or accidental retention beyond specified periods triggers an incident response, notification to affected individuals, and remedial actions.
* **Audit Trail:** All retention and deletion actions are logged with time, operator ID and signature.  Logs are available for regulatory inspection.

This policy ensures that the testimony‑to‑film platform meets GDPR obligations while respecting survivors’ rights and preserving historical integrity.