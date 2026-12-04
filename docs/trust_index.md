# Trust Index Scoring System

Institutions require a clear, quantitative measure of how much they can trust each generated film.  This **Trust Index** aggregates multiple signals—fidelity checks, ethical compliance, human oversight and technical integrity—into a single score used to classify films into publish tiers.  The system described here is machine‑computable but also easy for curators and boards to understand.

## Components & Metrics

The Trust Index combines the following metrics.  Each input is normalised to a 0–1 scale where higher values indicate greater trust.

| Metric | Symbol | Normalisation | Notes |
|-------|--------|---------------|------|
| **FidelityQA score** | `F` | Already provided as a number between 0 and 1. | Measures factual fidelity. |
| **Ethical flag count** | `E_flags` | Converted to an **Ethics Score** `E = 1 – min(severity_sum / 10, 1)`.  Severity sum is the sum of ethical flag severities (minor=1, major=3, critical=5). | Penalises frequent or severe ethical issues. |
| **Meta‑Agent confidence** | `M` | A value in [0,1] computed by the Meta‑Agent. | Reflects narrative coherence and internal checks. |
| **Human approval** | `H` | `1` if human reviewers (editors, ethics committee) have approved, else `0`.  If `0`, publishing is blocked regardless of other scores. | Acts as a gating factor. |
| **Archive verification** | `A` | `1` if the source archive has verified authenticity; `0.5` if partial verification; `0` if unverified. | Assesses provenance. |
| **Consent validation** | `C` | `1` if consent is valid and current; `0` otherwise. | Ensures rights compliance. |
| **Watermark integrity** | `W` | `1` if watermark is intact; `0` if tampered or missing. | Guards against tampering. |

## Scoring Formula

The Trust Index (`TI`) is a weighted sum of the metrics, subject to gating conditions:

1. **Human approval gate:** If `H = 0`, then `TI = 0`.  The film cannot be published until a human approves.
2. **Weighted sum:**

   `TI = 0.30·F + 0.20·E + 0.20·M + 0.10·A + 0.10·C + 0.10·W`

   where `E` is the Ethics Score derived from ethical flag counts.

The weights sum to 1.0.  They reflect the relative importance of fidelity, ethics and meta‑analysis (together 70 %), provenance (20 %) and technical integrity (10 %).

### Weighting Rationale

* **FidelityQA (30 %)** – Factual correctness is paramount.  If the film misrepresents the testimony, it loses credibility.
* **Ethics Score (20 %)** – Ethical compliance ensures respectful, non‑sensational treatment of testimony.  Severe ethical failures severely reduce trust.
* **Meta‑Agent Confidence (20 %)** – The Meta‑Agent synthesises multiple internal checks (hallucinations, coherence, tone).  Low confidence signals systemic issues.
* **Archive Verification (10 %)** – A verified archive provides strong provenance; unverified sources reduce trust.
* **Consent Validation (10 %)** – Valid consent is essential.  Absence invalidates the film regardless of other factors.
* **Watermark Integrity (10 %)** – Tampering indicates potential forgery or misappropriation.
* **Human Approval (Gating)** – Human sign‑off is required.  Without it, the film cannot be published.

## Publish Tiers & Thresholds

After computing `TI` (0–1), classify films into tiers:

| Tier | Score Range | Colour | Action |
|------|------------|-------|-------|
| **A – Trusted** | `TI ≥ 0.85` | Green | Publish widely.  Include transparency report. |
| **B – Caution** | `0.65 ≤ TI < 0.85` | Yellow | Publish with caution.  Curators should review and may add contextual notes. |
| **C – Restricted** | `0.50 ≤ TI < 0.65` | Orange | Hold for further review.  Additional edits or approvals may be required. |
| **D – Reject** | `TI < 0.50` | Red | Do not publish.  Requires re‑planning, ethical revision or investigation. |

Thresholds can be adjusted by institutions but should remain conservative to protect testimonial integrity.

## Visual Indicator Design

For public and curator dashboards, represent the Trust Index as a **horizontal bar or gauge**:

* Divide the bar into four coloured segments (Green, Yellow, Orange, Red) corresponding to the tiers.  The boundaries align with the thresholds above.
* Place a pointer or indicator at the computed `TI` value.
* Display the numeric `TI` to two decimal places next to the gauge (e.g. “Trust Index: 0.88”).
* Provide tooltips or hover text explaining the contributions of each component (e.g. Fidelity, Ethics, Meta).  This aids transparency and allows curators to understand what lowered the score.
* For printed or PDF reports, use discrete icons (e.g. checkmarks for consent/watermark) alongside the bar to summarise binary metrics.

## Implementation Notes

* The Trust Index should be recalculated whenever any underlying metric changes (e.g. after regenerating scenes, updating ethical flags, receiving archive verification).
* Store the computed value and all component metrics in the database for audit.  Include them in the AI Transparency Report.
* If `TI` drops below the threshold for the currently assigned tier, the film should automatically move to the appropriate tier and possibly back into the review queue.
* Institutions may adjust weights, thresholds and gating conditions through configuration, but these changes must be documented and approved by ethics boards.

This scoring system, when combined with the transparency reporting and logging mechanisms documented elsewhere, provides institutions with a concise yet comprehensive signal for deciding how to handle each generated film.