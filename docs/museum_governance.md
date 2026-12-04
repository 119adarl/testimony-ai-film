# Institutional Governance Framework for Testimony‑to‑Film Systems

This document lays out the governance policies and procedures that museums and archives should adopt when implementing the testimony‑to‑film generation platform.  It is intended for board‑level approval and ensures that the system operates ethically, transparently and in alignment with the mission of preserving and sharing survivor narratives.

## 1. Ethical Charter

1. **Respect and Dignity:** All films must uphold the dignity of survivors and victims.  Content shall never sensationalise, trivialise or exploit trauma.
2. **Historical Fidelity:** The narrative and visuals must reflect the testimony as recorded.  Invented dialogue, speculative thoughts, fictional characters and scenes not in the transcript are strictly prohibited (see the Hard Constraint System document for details).
3. **Consent and Rights:** Films may only be created and displayed with valid consent from survivors or rights holders.  Consent must be fully informed, documented and revocable at any time.
4. **Transparency:** All processes, models and interventions must be documented.  Each film must be accompanied by a transparency report detailing how it was produced and who was involved.
5. **Non‑Commercial Purpose:** The platform shall be used solely for educational, memorial or research purposes.  Monetisation without explicit consent and oversight is forbidden.

## 2. Publication Policy

Films may be published only when all of the following conditions are met:

* The **Trust Index** (as defined in `trust_index.md`) is in Tier A or B (≥ 0.65).
* All **ethical flags** are resolved to the satisfaction of the Ethical Review Panel.
* **Human reviewers** (editorial and ethics board) have approved the final cut.
* **Transparency Report** and **Consent Summary** are complete and publicly accessible.
* The archive or rights holder has signed off on publication and any distribution channels.

Films that do not meet these criteria remain in restricted or rejected status until issues are addressed.

## 3. Editorial Control Policy

* **Curatorial Authority:** Museums hold final authority over edits to narration, visuals or pacing, within the bounds of fidelity and ethical constraints.  Survivor or archive feedback must be prioritised.
* **Revision Requests:** Survivors or rights holders may request revisions if they believe the film misrepresents their testimony or otherwise fails the ethical charter.  Such requests trigger a review and, if warranted, re‑editing or re‑generation.
* **Change Log:** All editorial changes are recorded in a change log that is included in the transparency report.  The rationale and reviewer names must accompany each change.

## 4. Human Oversight Guarantees

1. **Oversight Committees:** Establish a multidisciplinary committee (historians, ethicists, survivors’ representatives) to oversee the platform.  Committee members should be trained on platform capabilities and constraints.
2. **Intervention Points:** Humans must review and sign off on: planning outputs (scene selection), QA corrections, ethical reviews, final cuts and any regenerated content after publication.
3. **Frequency of Review:** Committees should meet at least quarterly to review process metrics, incident reports and policy compliance.
4. **Training and Diversity:** Ensure that human reviewers receive training in trauma‑informed practices and represent diverse perspectives to minimise bias.

## 5. Transparency Requirements

* **Public Transparency Reports:** Each published film must include a report detailing model versions, agent passes, ethical flags resolved, human reviewers, confidence scores, consent verification and watermark signatures.
* **Access to Logs:** Upon request by survivors, rights holders or partner institutions, provide access to relevant portions of the log (subject to privacy redaction) for independent verification.
* **Policy Disclosure:** Publish this governance framework and any future changes publicly.  Stakeholders should be informed of updates to the platform, models and procedures.

## 6. Non‑Commercial Enforcement Policy

* **Usage Restrictions:** Generated films may not be used for commercial advertising, merchandising or other monetisation without explicit, documented consent from survivors/rights holders and approval by the board.
* **Licensing:** Any approved revenue from educational or research distribution must be transparent and distributed according to agreements with rights holders.
* **Monitoring:** Regularly audit usage of published films across platforms to detect unauthorised commercial use.  Watermark tracking and legal notices must be employed.

## 7. Model Update Approval Process

1. **Proposal Submission:** Engineers propose model upgrades or changes (e.g. new LLM versions, new diffusion models) to the Oversight Committee, including performance improvements and risks.
2. **Evaluation:** Conduct controlled test runs on a representative set of testimonies.  Measure impacts on fidelity, ethics, tone coherence, hallucination rates and trust metrics.
3. **Ethics & Safety Review:** The committee reviews test results and consults with survivors’ representatives on potential impacts.  If concerns arise, require mitigation (e.g. updated prompts or additional QA).
4. **Board Approval:** Material model changes must be approved by the museum board before deployment.
5. **Post‑Deployment Monitoring:** After release, intensively monitor metrics for regression or new failure modes.  Be prepared to revert if issues emerge.

## 8. Revocation Process

* **Triggers:** A film may be revoked if consent is withdrawn, new ethical concerns are raised, provenance is questioned, or the film’s trust index drops below 0.5 due to updated metrics or new information.
* **Procedure:** Upon trigger, remove the film from public view, inform partners and update logs to reflect the revocation.  Run the Archive Revocation Protocol from the retention policy to purge data if required.
* **Notification:** Publish a notice explaining the revocation (without disclosing sensitive details).  Provide a path for survivors or stakeholders to appeal or request additional context.
* **Re‑evaluation:** After revocation, the oversight committee assesses whether the film can be corrected and republished or should remain permanently withdrawn.

## 9. Board Governance

* **Adoption:** The museum board must formally adopt this governance framework, acknowledging its commitment to ethical AI and survivor dignity.
* **Review & Updates:** The board should review this policy annually or upon major platform changes, incorporating feedback from survivors, archivists and the public.
* **Accountability:** The board is responsible for ensuring that resources (personnel, infrastructure) are allocated to uphold these policies.  Non‑compliance or neglect must be addressed promptly.

This governance framework, together with the previously documented technical and ethical safeguards, provides a comprehensive foundation for institutions seeking to responsibly use AI to preserve and share survivor testimonies.