# Abuse Prevention & Misuse Mitigation

Safeguarding survivor testimonies requires proactive measures to
prevent the platform from being used for malicious purposes such as
fabricating content, propagandising, deepfaking voices or images and
misrepresenting historical events.  This document defines
countermeasures to protect against these abuses.

## Preventing Fake Testimonies

1. **Source Verification** – Every transcript must include
   metadata linking it to an authenticated archive or a verified
   curator.  Unknown or crowd‑sourced transcripts cannot proceed
   without manual vetting.
2. **Digital Signatures** – Archives can supply transcripts
   signed with a cryptographic key.  The system verifies the
   signature before ingestion.  Unverified transcripts trigger
   human review.
3. **Cross‑checking** – Implement a cross‑archive lookup to
   determine whether a transcript matches existing testimonies.  If
   no match is found, flag it for additional verification.
4. **Anti‑hallucination QA** – The FidelityQAAgent already
   checks that narration strictly matches transcript language; this
   further mitigates the risk of fabricating new content.

## Preventing Propaganda Manipulation

* **Restricted inputs** – The PlannerAgent only accepts
  transcripts from trusted sources.  Free‑form user inputs are
  processed separately and flagged for human review.
* **Content analysis** – Run a sentiment and rhetorical device
  analysis on transcripts to detect propaganda techniques such as
  loaded language or scapegoating.  Flag suspicious content for
  ethical review.
* **Disallowed modifications** – Users cannot arbitrarily edit
  narration to change historical facts.  Human editors must
  certify that any modifications reflect the original testimony.

## Preventing Deepfake Misuse

1. **Voice Authentication** – When using original audio, verify
   that the speaker’s voice matches the provided transcript through
   voice‑to‑text alignment.  Reject mismatched audio.
2. **Image Provenance** – Maintain metadata for each generated
   image, including prompt, seed and model version.  Watermark
   images to indicate they are AI‑generated and link them back to
   the FilmSpec.  Watermark removal attempts are detectable via
   embedded invisible codes.
3. **Deepfake Detection** – Apply deepfake detection models on
   user‑supplied audio or images.  Reject uploads that exhibit
   signatures of synthetic manipulation.

## Archive Verification Checks

* **Checksum comparison** – When ingesting transcripts and
  original footage, compute checksums and verify them against
  records from the originating archive.
* **Rights validation** – Use the `consent_records` table to
  confirm that the archive grants rights for the intended use and
  that the license has not expired.
* **Periodic re‑validation** – For long‑running projects, run
  periodic checks (e.g. annually) to ensure that rights and
  signatures are still valid and have not been revoked.

## Watermarking Strategy

Every generated film includes a visible and invisible watermark:

1. **Visible watermark** – A semi‑transparent logo and project ID
   appear in the lower right corner (see `docs/archive_mode.md`).
2. **Invisible watermark** – Embed a robust digital watermark
   across the video frames and audio using an algorithm like
   Cinavia.  This watermark encodes the project ID and hash of the
   FilmSpec.  Attempted removal results in distortion detectable by
   forensic tools.
3. **Integrity checks** – Provide a public verifier that allows
   anyone to confirm that a film originates from the official
   platform and has not been tampered with.  The verifier uses the
   invisible watermark and the published checksum of the final film.

By enforcing strict verification, limiting user inputs to verified
sources, detecting deepfakes and watermarking all outputs, the
system defends against misuse while upholding the authenticity of
survivor narratives.
