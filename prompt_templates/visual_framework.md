# Visual Prompt Engineering Framework

This framework helps you construct consistent, artistic visuals for
testimony films while enforcing ethical and stylistic constraints.
It supplements the high‑level guidelines in `style.md`.

## Prompt Template

Each visual prompt should follow a structured pattern to encourage
consistency:

```
<style tag> depiction of <subject>, <tone adjectives>,
<symbolic elements>, stylised, <palette instructions>,
<continuity instructions>.
```

Where:

* **`<style tag>`** – A tag corresponding to the selected style profile,
  e.g. `<style::charcoal_memoir>`. This token ensures the model
  loads the appropriate aesthetic or LoRA.
* **`<subject>`** – A concise description of what is depicted. It
  should align with the narration (e.g. “a lone candle in a dark
  room”). Avoid specifying real people or photorealistic details.
* **`<tone adjectives>`** – One or two adjectives that match the
  scene’s emotional tone (e.g. “somber”, “hopeful”). Maintain
  emotional fidelity without exaggeration.
* **`<symbolic elements>`** – A symbolic motif that conveys deeper
  meaning (e.g. “flickering light of hope”). Use symbolism instead
  of graphic imagery.
* **`stylised`** – Explicitly state that the image is stylised,
  impressionistic or hand‑drawn to avoid photorealism.
* **`<palette instructions>`** – Reference the colour palette from the
  style profile, such as “muted blues and greys”, to lock the
  palette.
* **`<continuity instructions>`** – Remind the model to reuse
  character silhouettes and composition from previous scenes (e.g.
  “the same slender silhouette facing left”).

Combine these phrases into one or two sentences. Example:

> `<style::charcoal_memoir> depiction of a lone candle in a dark room,
> somber and subdued, flickering light of hope, hand‑drawn and
> impressionistic, muted blues and greys, the same slender
> silhouette from earlier scenes sits nearby.`

## Negative Prompt Strategy

When calling a text‑to‑image model, pass a **negative prompt** to
steer the generation away from undesirable elements. The negative
prompt should always include:

* `photorealistic`, `realistic`, `photorealism`, `3D render` – to
  prevent lifelike imagery.
* `graphic`, `gore`, `blood`, `violence`, `weapons`, `explicit` – to
  avoid graphic content and sensationalism.
* `modern clothing`, `modern buildings`, `logos`, `text` – to keep
  visuals period‑appropriate and free of branding.
* `neon colours`, `bright colours`, `high contrast` – to maintain the
  muted palette.
* `deformed`, `distorted`, `extra limbs`, `missing limbs` – to avoid
  model artefacts.

Append these terms as a comma‑separated string when sending requests
to the image generator.

## Style Embedding Strategy

1. **Style profile injection** – Look up the selected style profile by
   its ID. Prepend a token like `<style::charcoal_memoir>` at the
   beginning of every prompt. This token can map to a LoRA or a set
   of learned embeddings loaded in the generation pipeline.
2. **Colour palette locking** – Always include the palette description
   from the style profile (e.g. “muted blues and greys”). Avoid
   inventing new colours.
3. **Emotion mapping** – Define a mapping between emotional tones and
   descriptive adjectives that can be inserted into prompts. For
   example:
   
   | Tone    | Adjectives            |
   |---------|-----------------------|
   | somber  | somber, subdued       |
   | hopeful | hopeful, warm         |
   | tense   | tense, uncertain      |
   | reflective | reflective, calm   |
   
   Use these adjectives in the `<tone adjectives>` slot.
4. **Symbol library** – Maintain a list of symbolic elements relevant
   to themes of memory, resilience and survival (e.g. candles,
   cracked earth, empty chairs). Select symbols that complement the
   narration without visualising violence.

## Consistency Strategy Across Scenes

To ensure that scenes feel part of the same film:

* **Deterministic seeding** – Use a consistent random seed across
  scenes or derive the seed from the project ID. This keeps noise
  patterns and brush strokes similar.
* **Recurring descriptors** – Reuse phrases describing
  character silhouettes and settings. For instance, if a “tall
  slender silhouette” appears in scene 1, repeat that description in
  later prompts.
* **Stable camera** – Unless the narrative calls for a dramatic shift,
  keep the camera angle and composition similar across scenes. Specify
  the direction the character faces or the position in the frame.
* **Unified medium** – Always mention the medium (e.g. “hand‑drawn
  impressionistic”) to avoid the model switching to a different
  aesthetic.
* **Palette adherence** – Reiterate the palette instructions in every
  prompt to maintain colour consistency.

If a prompt produces an image that violates these strategies, regenerate
the image with adjusted prompts and negative terms.