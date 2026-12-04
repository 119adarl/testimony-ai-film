# Cost Optimisation Strategy

This document outlines strategies to reduce the operational cost of
producing testimony films while maintaining quality.  The cost
drivers are: large language model (LLM) calls, image generation,
text‑to‑speech (TTS), and storage.  By batching work, caching
results, reusing prompts and assets, and carefully choosing local vs
cloud compute, the system can scale to thousands of testimonies
economically.

## LLM Usage

- **Batch requests**: When invoking the LLM for planning or QA,
  send multiple prompts in one call where supported (e.g. OpenAI
  ChatCompletion with batch mode) to amortise overhead.
- **Cache results**: Store prompt→response pairs with a hash of
  the prompt and model version.  If the same segment of a transcript
  appears in another project, reuse the cached planning output.
- **Reuse templates**: Use structured prompt templates (as defined
  in `prompt_templates/planning.md`) and only substitute
  transcript‑specific content.  This increases cache hits.
- **Scene reuse**: If multiple testimonies share similar scenes
  (e.g. train transports, hiding in attics), reuse the planning and
  even the corresponding images/audio with careful ethical
  consideration.  The `FilmSpec` model records reused scenes and
  their provenance.
- **Local vs API**: For small models (e.g. open‑source LLMs like
  Llama 3 or Mistral) run them locally on the M3 Pro for iterative
  experimentation.  For the highest quality planning, use a cloud
  LLM (e.g. Claude, GPT‑4) but cache outputs to avoid repeated
  calls.

## Image Generation

- **Batch generation**: Generate multiple images in one request to
  the diffusion API when possible.  Some providers support
  generating a batch of images given different prompts in a single
  call.
- **Cache seeds**: Store the random seed and settings used for a
  given prompt so images can be reproduced later without paying for
  regeneration.
- **Local vs API**: Run a base Stable Diffusion model on your M3
  Pro for lower resolution or experimental renders.  Use cloud
  providers (e.g. Stability AI) for final high‑resolution assets
  when necessary and apply a style LoRA locally to approximate the
  desired aesthetic.
- **Prompt reuse**: As with the LLM, maintain a library of common
  scene prompts (e.g. “empty boxcar with dim light”, “child’s
  silhouette behind slats”).  Reuse these prompts across projects
  where appropriate.

## TTS Generation

- **Batch TTS**: Some TTS providers allow concatenating
  multiple sentences into one request.  Batch narration for all
  scenes in a single call to reduce per‑request overhead.
- **Cache audio**: Save generated audio for reused narration lines
  (e.g. repeated phrases like “we waited in silence”).  Use the
  `tone_mapping.yaml` to derive consistent parameters across
  projects.
- **Fallback voices**: If a premium voice API is expensive,
  generate a baseline with an open‑source TTS engine (e.g. Coqui
  TTS) and upgrade to premium voices only for final versions or
  public release.

## Storage

- **Versioned storage**: Store assets in S3 with lifecycle
  policies.  Transition older versions to infrequent access or
  archival storage (e.g. Glacier) after a retention period.  This
  reduces long‑term storage costs without sacrificing auditability.
- **Deduplication**: Identify duplicate images and audio across
  projects and store only one copy.  Use content hashes to detect
  duplicates.
- **Compression**: Compress intermediate images to a sensible
  quality (e.g. JPEG quality 85) and audio to AAC at 128–192 kbps.
  Keep lossless originals only when required for archival reasons.
- **Parameterisation**: Store only the parameters (prompts, seeds,
  style profile) needed to regenerate images instead of the
  rendered images themselves when appropriate.  For final public
  versions, store rendered assets.

By adopting these strategies the platform can lower compute and
storage costs while still producing high‑quality films.  Combined
with asynchronous processing and careful version management, the
system remains efficient at scale.
