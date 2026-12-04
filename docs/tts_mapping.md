# Tone‑to‑TTS Mapping

This document describes how the system maps emotional tones identified in
the `FilmSpec` to text‑to‑speech (TTS) parameters for the narration.
By centralising these mappings in a configuration file, the audio
pipeline can adjust the narration dynamically while maintaining
consistency across films.

## Configuration

The file `config/tone_mapping.yaml` defines a `tone_map` of known
emotional tones (e.g. *somber*, *hopeful*, *tense*, *reflective*,
*neutral*) and their associated TTS parameters:

- **speed** – Multiplier applied to the default speaking rate. Values less
  than 1.0 slow down the speech; values greater than 1.0 speed it up.
- **pitch** – Relative semitone offset from the default voice pitch. A
  negative number lowers the pitch; a positive number raises it.
- **pause_length** – Duration in seconds of the pause inserted between
  sentences or paragraphs to convey reflection or gravity.
- **music** – A recommended background music cue. This can map to a
  library of royalty‑free tracks or be used as metadata for later
  composition.

A `fallback` section specifies default values if a tone is not
recognised. By keeping this configuration separate from code,
developers can tune the audio experience without redeploying the
workflow.

## Logic Module

The module `workflow/audio_mapping.py` loads the YAML file and exposes
`map_tone_to_audio_params(tone: str) -> dict`. It performs a
case‑insensitive lookup, returns the parameters for a known tone or the
fallback values, and guarantees that every parameter is present:

```python
from workflow.audio_mapping import map_tone_to_audio_params

params = map_tone_to_audio_params("somber")
# => {'speed': 0.85, 'pitch': -2, 'pause_length': 1.5, 'music': 'soft piano'}

params = map_tone_to_audio_params("unknown")
# => {'speed': 1.0, 'pitch': 0, 'pause_length': 1.2, 'music': 'ambient'}
```

## Integration

1. When planning scenes, assign an emotional tone to each scene (e.g.
   via the `tone` field in `FilmSpec.scenes`).
2. The AudioAgent reads this tone and calls `map_tone_to_audio_params`
   to retrieve the appropriate parameters.
3. The TTS service uses these parameters to adjust its voice model:
   * Apply the `speed` multiplier to the default rate.
   * Shift the pitch by the specified semitones (supported by many
     TTS engines).
   * Insert pauses of `pause_length` seconds between sentences.
   * Queue the recommended background music track behind the narration.
4. If the tone is missing or unrecognised, fallback values ensure a
   graceful default narration.

By leveraging this mapping and logic, the system can faithfully
translate emotional nuances into auditory expression.