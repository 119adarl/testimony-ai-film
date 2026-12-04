# Continuity Validation Agent

This agent verifies that the narrative and visual elements of an AI‑generated
film remain consistent across scenes. Consistency enhances viewer
comprehension and preserves the integrity of the testimony.

## Validation Tasks

1. **Character continuity** – Ensure that the main character(s)
   maintain consistent silhouettes, positions and attributes across
   scenes. For example, if a tall slender silhouette appears in scene
   0, later scenes should refer to the same silhouette rather than
   depicting a different body type.
2. **Symbol continuity** – Verify that symbolic imagery (e.g.
   candles, trees, windows) remains coherent. If a symbol is
   introduced to represent a concept (e.g. hope), it should either
   persist or evolve logically rather than appearing and disappearing
   arbitrarily.
3. **Tone shifts** – Check that the emotional tone transitions
   smoothly. Abrupt changes from “somber” to “joyful” without
   narrative justification are flagged.
4. **Duration pacing** – Compare scene durations with the overall
   narrative arc. Excessively long or short scenes may disrupt
   pacing. Scenes should flow naturally with gradual changes.
5. **Emotional arc coherence** – Evaluate the sequence of tones
   (e.g. despair → hope → resilience) against common storytelling
   patterns. Disjointed arcs are flagged for review.

## Structured Output

The agent produces a JSON report with per‑scene and overall
assessments:

```json
{
  "overall": {
    "status": "pass" | "fail",
    "issues": [ "character_continuity", "symbol_continuity", "tone_shifts", "pacing", "arc_coherence" ]
  },
  "scenes": [
    {
      "index": 0,
      "character_continuity": true,
      "symbol_continuity": true,
      "tone_consistent": true,
      "duration_ok": true,
      "notes": ""
    },
    ...
  ]
}
```

`status` is `pass` if all checks succeed; otherwise `fail`. If any
scene’s flags are `false`, the agent lists the issues and provides
notes.

## Regeneration Strategy

1. **Identify affected scenes** – For each failed category, record the
   index of the first scene where the inconsistency arises.
2. **Determine cause** – Use the notes to decide whether the issue is
   due to planning (narration), style enforcement (visual prompts) or
   asset generation. For example, mismatched character silhouettes
   suggest re‑generating images with the same prompt template and
   seed.
3. **Regenerate selectively** – Reinvoke the StoryboardAgent or
   PlannerAgent only for the affected scenes. Pass along the
   expected descriptors (e.g. consistent silhouette description) in
   the prompt.
4. **Revalidate** – Run the continuity agent again on the updated
   film specification. Loop until either the report passes or a
   maximum number of iterations is reached (e.g. 2). If still
   failing, trigger human review.

This agent should run after visual and audio assets are available but
before rendering, ensuring that the final cut maintains a cohesive
experience for viewers.