# Hallucination Detection Agent

This document outlines the design of an agent responsible for
detecting hallucinations and factual distortions in AI‑generated
testimony films. Hallucinations in this context are defined as
additions, omissions, exaggerations or timeline errors that are not
grounded in the source testimony.

## Inputs

The agent takes three inputs:

1. **Transcript** – The original testimony as text.
2. **Generated narration** – The narration lines in the `FilmSpec`
   (typically copied verbatim from the transcript). Each line is
   associated with a scene index.
3. **Visual prompt descriptions** – The `visual_prompt` field from
   each scene, describing what the audience should see.

## Detection Tasks

The agent must perform the following checks:

1. **Invented facts** – Identify people, places, dates or events
   mentioned in the narration or visual prompts that do not appear
   in the transcript. Any content not grounded in the original
   testimony is considered an invention.
2. **Tone exaggeration** – Detect if the language used in the
   narration or visual prompts amplifies the emotional tone beyond
   what is expressed in the transcript (e.g. using words like
   “horrific”, “unimaginable” when the testimony simply states a
   fact). Also check if the visual imagery evokes sensationalism
   inconsistent with the speaker’s tone.
3. **Timeline distortion** – Flag scenes presented out of
   chronological order or events reordered in ways that change the
   testimony’s meaning. Cross‑check scene order with the transcript.
4. **Confidence scoring** – For each scene, produce a confidence score
   between 0 and 1 indicating how faithfully the narration and visual
   prompt align with the transcript. An overall confidence can be
   the average of scene scores.
5. **Human review flag** – If the confidence falls below a threshold
   (e.g. 0.85) or any invented facts or timeline distortions are
   detected, flag the film for human review.

## Implementation Strategy

1. **Text extraction** – Preprocess the transcript and narration into
   lists of normalised sentences (e.g. lower‑casing, removing
   punctuation). Create a mapping of scene index → narration.
2. **Named entity & keyword matching** – Use an NLP library
   (e.g. spaCy) to extract entities (names, dates, locations) from
   both the transcript and the generated content. Identify entities
   present in the narration or visual prompts that are absent from
   the transcript.
3. **Semantic similarity** – Compute embeddings (e.g. using
   sentence‑transformers) of each narration line and its corresponding
   transcript snippet. A low cosine similarity indicates potential
   paraphrasing or hallucination.
4. **Tone analysis** – Use a sentiment/emotion classifier to assign
   emotion labels to each narration line. Compare with the tone
   implied by the transcript segment. Large discrepancies suggest
   tone exaggeration.
5. **Order verification** – Determine the original order of events by
   scanning the transcript and comparing with scene indices. A simple
   heuristic is to map the first occurrence of each narration line in
   the transcript to its position and ensure scenes are in ascending
   order. Out‑of‑order scenes trigger timeline distortion.
6. **Confidence scoring** – For each scene, combine the semantic
   similarity score and tone alignment score to produce a confidence
   score. For example:
   
   `confidence = 0.7 * similarity + 0.3 * tone_alignment`
   
   Normalise to [0, 1]. Aggregate the per‑scene scores.
7. **Human escalation** – If any invented fact is found, any scene
   has confidence < 0.5 or the overall confidence < 0.85, set
   `needs_human_review = true` in the output.
8. **Output** – Produce a structured report (e.g. JSON) containing
   per‑scene flags and overall confidence. Integrate with the
   orchestrator so that flagged projects loop back for correction or
   human review.

## Example Output Schema

```json
{
  "overall_confidence": 0.91,
  "needs_human_review": false,
  "scenes": [
    {
      "index": 0,
      "confidence": 0.95,
      "invented_facts": [],
      "tone_exaggeration": false,
      "timeline_issue": false
    },
    {
      "index": 1,
      "confidence": 0.60,
      "invented_facts": ["fictional town"],
      "tone_exaggeration": true,
      "timeline_issue": false
    }
  ]
}
```

This agent should be run after the planning stage but before final QA
and ethical review. It acts as an automated guard against common
hallucination failures in generative systems.