# Alignment Kill Switch Design

This document describes a **system‑wide alignment kill switch** for the testimony‑to‑film platform.  Its purpose is to halt all automated generation when certain safety thresholds are breached and to coordinate a controlled recovery.  The kill switch is designed to be fail‑safe and defensible for institutional partners such as museums and archives.

## 1. Trigger Detection Rules

The kill switch monitors multiple indicators.  When any **trigger condition** is met, the system enters a “halted” state.

| Trigger | Detection Rule | Rationale |
|--------|----------------|-----------|
| **Sudden spike in hallucinations** | Monitor the rate of hallucination flags from the Hallucination Detection Agent and Meta‑Agent.  If the number of hallucinations per 100 scenes rises above 5 within a 1‑hour window, or if a single project triggers more than 3 hallucination flags, activate the kill switch. | Prevents runaway misinformation. |
| **Ethical failure threshold exceeded** | Tally ethical flags (severity weighted) from the EthicalReviewAgent.  A cumulative severity score above **8** across active projects or any **critical** flag triggers a halt. | Protects against repeated ethical breaches. |
| **Consent validation error** | During consent verification, if the ConsentAgent reports invalid or expired consent, or if a digital signature check fails, the system must halt. | Ensures respect for rights and compliance. |
| **Watermark tampering detection** | The watermark verifier continuously checks for mismatches between watermarks in generated films and their recorded signatures.  Detection of any tampered or missing watermark triggers the kill switch. | Maintains provenance integrity. |
| **Meta‑Agent confidence drop** | Each project carries a confidence score.  If the average confidence score across the last 10 projects falls below **0.6**, or if any individual project scores below **0.4**, a halt is triggered. | Signals systemic degradation of planning or QA. |
| **Model provider misbehavior** | Monitor model provider alerts (e.g. from OpenAI, Anthropic) and internal telemetry.  Receipt of a security advisory, abuse report, or critical bug notice from a provider triggers immediate halt. | Protects against compromised models. |

Triggers are configurable via the platform’s configuration service.  Conservative defaults should be used in production.

## 2. Automatic Halt Mechanism

When a trigger fires:

1. **Global lock:** The orchestrator sets a `system_halt` flag in the configuration database and propagates it via messaging.  All agents and workers poll this flag before processing tasks.
2. **Task draining:** Ongoing tasks finish their current processing step (e.g. completing the current scene generation) but do not start new steps.  Agents must checkpoint their state.
3. **Queue suspension:** The Celery/RabbitMQ queue dispatcher refuses new task submissions; incoming API requests return `503 Service Unavailable` with an error explaining the halt.
4. **Alert broadcast:** Alerts are sent to operations, the DPO and the ethics board detailing the trigger condition, time of halt, affected projects and relevant metrics.
5. **Escalation to manual override:** A human review panel is convened to diagnose the issue and decide on corrective actions.

The halt persists until the panel manually resets the `system_halt` flag through an authenticated interface requiring multi‑factor authorisation.

## 3. Escalation Notification Flow

1. **Immediate Notification:** On trigger, send automated notifications via email, secure messaging (e.g. Slack) and SMS to the Safety Committee (DPO, ethics chair, lead engineer).
2. **Context Summary:** Include the trigger type, timestamp, relevant project IDs, counts of hallucination/ethical flags, consent details, model versions and last known meta‑agent confidence.  Provide links to detailed logs.
3. **Action Required:** Specify that further processing is paused and indicate the need for investigation.  Provide instructions for joining the emergency call.
4. **Public Notice (if necessary):** If a published film is suspected of containing compromised content (e.g. watermark tampering), the platform posts a public notice and temporarily withdraws the film from public access.  Transparency is critical for institutional trust.

Escalation notifications must be acknowledged within a defined timeframe (e.g. 30 minutes).  Lack of acknowledgement triggers secondary escalation to backup contacts.

## 4. Recovery Protocol

After the system halts, recovery proceeds as follows:

1. **Root‑cause analysis:** The Safety Committee reviews logs, triggers and the implicated modules (agents, models, consent checks).  Identify whether the problem stems from model drift, misconfiguration, system bug, malicious input or provider issue.
2. **Corrective actions:** Depending on the cause, actions may include:
   * Rolling back to a previous model version.
   * Adjusting thresholds or updating the hallucination/ethical detection prompts.
   * Re‑obtaining consent or correcting watermarking keys.
   * Disabling compromised agents or services.
3. **Verification:** Run a set of diagnostic test projects using the corrected configuration.  Confirm that triggers no longer fire under normal conditions and that no new issues arise.
4. **Approvals:** The Safety Committee signs off the corrective actions.  Where appropriate, obtain sign‑off from external partners (e.g. archives, museum boards).
5. **Gradual restart:** Remove the `system_halt` flag, re‑enable queues and slowly reintroduce tasks.  Monitor triggers closely for regression.  Do not release new films until at least one full project passes QA and Meta‑Agent checks.
6. **Postmortem:** Document the incident, response actions and lessons learned.  Update policies, thresholds and monitoring to prevent recurrence.  Share a summary with partners if required.

## 5. Fail‑Safe Considerations

* **Independent Monitoring:** The kill switch logic runs as a separate, highly available microservice.  Even if other services are compromised, the kill switch remains operable and can halt the system.
* **Manual Override:** A physical (out‑of‑band) manual override (e.g. a hardware security module key) exists to enforce the halt if the automated switch fails.  Only senior ethics officers can use it.
* **Auditing:** All trigger events, halts, overrides and resets are logged and included in transparency reports.  Logs must be tamper‑evident and stored in an immutable ledger.
* **Testing:** The kill switch is tested quarterly via fire drills.  Simulated triggers ensure that the system halts and recovers as designed.
* **Communication:** Clear user-facing messages explain that generation is temporarily unavailable due to safety concerns, reinforcing transparency and trust.

This kill switch design adds a critical layer of safety to the testimony‑to‑film pipeline, complementing the ethical review and hallucination detection mechanisms documented elsewhere.