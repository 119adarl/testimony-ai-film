# Meta‑Agent: Self‑Critiquing Final Films

Before a testimony film is published, a **MetaAgent** performs a
holistic evaluation of the output.  This agent is independent of
earlier QA agents and provides an additional layer of assurance by
replaying the entire narrative and artistic journey.  It acts as a
critical reviewer and recommends whether the film is ready for
release.

## Inputs

* **Transcript** – The full transcript of the testimony (raw text).
* **FilmSpec** – The structured film specification including scenes,
  narration, prompts, tones, durations and style profile.
* **Generated Film** – An optional view of the final MP4 for
  aesthetic evaluation.  If not available, the MetaAgent relies on
  FilmSpec and scene assets.

## Evaluation Tasks

1. **Re‑read Transcript** – The agent reprocesses the original
   transcript to recall the narrative arc, key events and emotional
   peaks.  It builds a semantic map of important details.
2. **Re‑read FilmSpec** – It traverses the FilmSpec scene by
   scene, comparing narration to transcript to ensure that no
   invented facts have slipped through and that scenes occur in
   chronological or thematic order.
3. **Re‑evaluate Tone** – Using the recorded tone of each scene
   and the underlying transcript, the agent determines whether the
   emotional tone (e.g. somber, hopeful) matches the content.  A
   mismatch might indicate an inappropriate uplifting soundtrack
   during a tragic moment.
4. **Evaluate Emotional Arc** – The agent assesses whether the
   sequence of tones creates a coherent emotional journey.
   Sudden, unexplained shifts from despair to joy could jar
   audiences and trivialise suffering.  The agent flags such
   transitions.
5. **Evaluate Artistic Coherence** – It checks for consistency in
   style, colour palette, composition and symbolism across scenes.
   Disjointed imagery can break immersion.  The agent leverages
   guidance from `docs/visual_framework.md`.

## Output Structure

The MetaAgent returns a JSON report:

```json
{
  "confidence": 0.92,
  "publish": true,
  "issues": [
    {"scene_index": 3, "type": "tone_mismatch", "description": "Uplifting tone during a tragic event"},
    {"scene_index": 5, "type": "style_drift", "description": "Palette shifts to bright pastels"}
  ],
  "recommendation": "Proceed with minor edits" 
}
```

* **confidence** – A score between 0.0 and 1.0 indicating the
  agent’s overall faith in the film’s fidelity, tone and artistic
  coherence.  Values below 0.8 generally require human review.
* **publish** – A boolean recommendation based on confidence and
  severity of issues.
* **issues** – A list of detected problems, each with scene index,
  category and description.  Categories include: `fact_invention`,
  `tone_mismatch`, `arc_inconsistency`, `style_drift`, `chronology`
  etc.
* **recommendation** – Free‑text guidance: e.g. “Proceed with
  minor edits”, “Replan final scenes”, “Do not publish”.

## Implementation Strategy

1. **Consolidated Prompt** – Provide the agent with the transcript,
   FilmSpec and a summary of the planning and QA steps.  Instruct
   it to critique without rewriting content and to output a JSON
   structure.
2. **Language Model** – Use a high‑quality LLM (e.g. Claude
   Opus, GPT‑4) with the role of “cultural critic”.  Provide a
   system message emphasising respect, historical accuracy and
   non‑sensational tone.  Enforce structured output.
3. **Calibration** – Validate the MetaAgent on a set of
   representative films and adjust thresholds for confidence and
   publishing recommendations.
4. **Integration** – Run the MetaAgent after `render_video` and
   before final human approval.  If the agent recommends against
   publishing or has low confidence, route the film to a human
   reviewer regardless of earlier QA results.

The MetaAgent thus acts as a high‑level critic ensuring that the
finished testimony film preserves the survivor’s story with
emotional truth and artistic cohesion.
