# QA Report

This document records automated checks performed on the FilmSpec and the resulting film.  In a real pipeline, automated QA would flag potential issues such as:

- **Text fidelity**: ensuring narration does not introduce facts absent from the transcript.
- **Tone**: verifying that language remains respectful and not sensational.
- **Visual safety**: checking that prompts do not request disallowed imagery.
- **Duration consistency**: ensuring that the final film duration matches the sum of scene durations.

For this placeholder implementation the QA process is manual.  After generating your film, watch it to ensure:

- The narration matches the original transcript.
- The visuals are appropriate and free of graphic content.
- The audio and video are synchronised.

If issues are found, adjust the transcript, FilmSpec, or generation scripts accordingly.
