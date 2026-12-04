# Multilingual Expansion Strategy

To reach wider audiences and honour survivors who spoke diverse
languages, the platform must support generating films in Hebrew,
German, French and Spanish.  This document outlines how to
incorporate multilingual capability while preserving cultural tone.

## Translation Agent

Introduce a **TranslationAgent** that takes the original transcript
and produces a target‑language transcript.  The agent must:

1. Use context‑aware machine translation (e.g. DeepL API or
   open‑source models fine‑tuned on Holocaust testimonies) to
   capture nuance and historical terminology.
2. Maintain a glossary of proper nouns, place names and events so
   that they are transliterated or translated correctly.
3. Provide a confidence score and highlight sections requiring
   human review.  Human translators can edit the target transcript
   before planning proceeds.

## Cultural Tone Preservation

Translation alone is insufficient; emotional tone must be adapted
to cultural norms.  The TranslationAgent includes a post‑processing
step:

* Map original tone descriptors (e.g. “somber”, “fearful”) to
  culturally appropriate adjectives in the target language.
* Adjust idioms or metaphors that may not carry over literally.
* Preserve respectful phrasing; avoid sensationalism or reduction of
  suffering.

## Subtitle Pipeline

Subtitles are generated alongside narration.  For each language:

1. After translation and editing, the system uses the planning
   output to produce scene‑level narrations in the target
   language.
2. TTS voices appropriate to the language (see below) read the
   narration; the corresponding text becomes the subtitle content.
3. The subtitle generator writes `.srt` files with proper timing and
   UTF‑8 encoding.  For right‑to‑left languages (e.g. Hebrew), use
   the `bidi` and `rtl` flags supported by the subtitle renderer.

## Voice Selection

Choose voice models that match the language and emotional tone:

| Language | Voice Options | Notes |
|----------|---------------|-------|
| Hebrew   | Google TTS (he‑IL), ElevenLabs custom voices | Ensure clear enunciation of Hebrew names; select a solemn tone. |
| German   | Amazon Polly (Marlene), Google TTS (de‑DE) | Choose neutral accent; adjust pitch for gravitas. |
| French   | Google TTS (fr‑FR), Microsoft Azure voices | Use a formal register; avoid overly cheerful voices. |
| Spanish  | Amazon Polly (Penélope), Google TTS (es‑ES/es‑US) | Select dialect based on target audience. |

Fallback to open‑source TTS models (e.g. Coqui TTS) if premium
services are unavailable, though quality may vary.

## QA Adjustments

Expand the QA agents to handle multilingual content:

* **FidelityQAAgent** – Compare translated narration back to the
  original language using cross‑lingual semantic similarity.  Flag
  mistranslations or missing facts.
* **EthicalReviewAgent** – Include language‑specific guidelines; for
  example, ensure translations avoid euphemisms that downplay
  atrocities.
* **ContinuityAgent** – Validate that tone shifts and emotional arcs
  remain consistent across languages.

Additionally, ensure that style prompts are localised.  For
instance, when generating images for French audiences, adjust
symbolism (e.g. choose cultural motifs) according to local
semiotics.

By implementing a translation agent, culturally aware tone
adjustments, language‑specific voices and QA enhancements, the
platform can deliver respectful testimony films in Hebrew, German,
French and Spanish.
