# Emotional Arc Coherence Framework

This document defines an **algorithmic framework** to evaluate the emotional journey of a generated film.  A coherent emotional arc respects the tone conveyed by the testimony, avoids abrupt tonal shifts and maintains narrative integrity.  The Meta‑Agent uses this framework to compute confidence scores and to flag problematic sequences for review.

## 1. Emotional State Model

The platform employs a discrete numeric scale to represent emotional states.  Each scene’s tone is mapped to a score in the range **–3** to **+3**, where negative values represent sombre moods and positive values represent uplift.  The mapping is:

| Tone Category | Score | Description |
|---------------|------:|------------|
| Somber        | –3    | Deep sadness, mourning, heavy grief. |
| Reflective    | –1    | Contemplative, melancholic but calm. |
| Neutral       |  0    | Balanced, factual narration without obvious emotional colouring. |
| Urgent        | +1    | Tension, alertness or fear conveyed without sensationalism. |
| Resilient     | +2    | Quiet strength, determination, subtle hope amid adversity. |
| Hopeful       | +3    | Explicit expressions of optimism or relief. |

### Tone Mapping

Each scene in the FilmSpec is annotated with a `tone` field (as enumerated above).  The Meta‑Agent converts these into numeric scores using the table.  If a tone is missing or invalid, a default score of `0` is assigned and the issue is logged for correction.

## 2. Arc Evaluation Algorithm

The emotional arc coherence score is computed through the following steps:

1. **Scene Scoring:** Convert each scene’s tone into its numeric score, producing a sequence `S = [s₁, s₂, …, sₙ]` where `n` is the number of scenes.
2. **Transition Analysis:** For each adjacent pair `(sᵢ, sᵢ₊₁)`, compute the **transition delta** `Δᵢ = sᵢ₊₁ – sᵢ`.
3. **Jarring Transition Detection:** A transition is considered **jarring** if `|Δᵢ| > J`, where `J` is the jarring threshold (default **3**).  Jarring transitions signify emotional whiplash (e.g. sudden jump from somber to hopeful) and are penalised.
4. **Tonal Drift Detection:** Compute the **cumulative drift** over the film: `D = sₙ – s₁`.  Large drifts (|D| > **4**) may indicate an unintended emotional journey, such as shifting from hope to despair without narrative justification.
5. **Emotional Trivialization:** If the variance of `S` is below a minimum variance threshold (default **0.5**), the arc is considered **flat**.  A flat arc may trivialize the emotional experience by avoiding dynamic range; the system flags this for possible rewriting or tone annotation correction.
6. **Coherence Score:** The coherence score `C` is calculated as

   `C = 1 – (j/ n) – (min(|D|, T_drift) / T_drift) – (I_flat * P_flat)`

   where:
   * `j` is the number of jarring transitions,
   * `n` is the number of transitions (`n = number of scenes – 1`),
   * `T_drift` is the maximum allowed drift (default **4**),
   * `I_flat` is an indicator (1 if flat, 0 otherwise), and
   * `P_flat` is the penalty for flat arcs (default **0.2**).

   The score ranges from 0 (incoherent) to 1 (highly coherent).  A score below 0.5 triggers a warning in the Meta‑Agent.

7. **Edge Cases:**
   * Films with a single scene have no transitions.  Such films receive a default coherence of **1**, but this is noted in the report because emotional progression is not measurable.
   * If more than 50 % of tones are missing or invalid, the coherence evaluation aborts and the film is flagged for manual review.

## 3. Examples

### Example A – Coherent Arc

*Tones:* Somber → Reflective → Resilient → Hopeful → Hopeful

*Scores:* –3 → –1 → +2 → +3 → +3

*Transitions:* [+2, +3, +1, 0]

*Analysis:* No transition exceeds the jarring threshold (`3`).  Cumulative drift = +6; this exceeds `T_drift` (4) and incurs a small penalty.  Variance is high (dynamic range).  Coherence score = ~0.74.  The Meta‑Agent would accept this arc but note the strong upward drift for curator review.

### Example B – Jarring Transition

*Tones:* Reflective → Somber → Hopeful

*Scores:* –1 → –3 → +3

*Transitions:* [–2, +6]

*Analysis:* The jump from `–3` to `+3` yields |Δ| = 6, which exceeds the jarring threshold (3).  One jarring transition in two gives a coherence score near **0.0**, triggering Meta‑Agent rejection.  The scenes should be reordered or the tone reevaluated.

### Example C – Flat Arc

*Tones:* Neutral → Neutral → Neutral → Neutral

*Scores:* 0 → 0 → 0 → 0

*Analysis:* Variance is zero, indicating emotional trivialization.  The film receives a flat penalty (–0.2) but may still be acceptable if intentionally factual; human reviewers should confirm.

## 4. Threshold Recommendations

The following parameter values are recommended for production but should be configurable in the system configuration:

| Parameter           | Suggested Value | Rationale |
|---------------------|----------------:|-----------|
| Jarring threshold `J` | 3 | Allows moderate shifts (e.g. somber → urgent) but flags extremes. |
| Drift threshold `T_drift` | 4 | Recognises that a complete emotional turnaround can occur but penalises strong swings. |
| Minimum variance     | 0.5 | Ensures dynamic range; lower values risk flattening emotional impact. |
| Flat penalty `P_flat` | 0.2 | Significant enough to lower overall score but not automatically fatal. |

These values should be periodically evaluated by curators and researchers based on domain knowledge and user feedback.

## 5. Integration with Meta‑Agent

The Meta‑Agent uses the coherence score as part of the overall **confidence score**.  Films with low coherence may require re‑planning or manual tone annotation.  The Meta‑Agent should log the computed `S`, `Δ`, `D`, variance and final score, and store them alongside other QA metrics in the transparency report.