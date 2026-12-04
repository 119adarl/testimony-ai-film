# Human Review Pipeline

Even with robust automated agents, human oversight remains critical
for preserving the integrity and dignity of survivor testimonies.  The
human review pipeline defines when humans must intervene, how they
edit content, and how their decisions trigger partial or full
regeneration.  It also provides an ethical override mechanism to
address edge cases and moral judgment that AI cannot resolve.

## When Humans Must Review

Humans are involved at predefined points in the lifecycle:

1. **Consent and Metadata Verification** – At project creation, a
   curator confirms archive source, speaker identity, year recorded
   and consent records.  Projects cannot proceed without human
   sign‑off.
2. **Planner/QA Revision Exhaustion** – If the PlannerAgent and
   FidelityQAAgent loop more than twice without satisfying
   fidelity checks, the system requires a human to review the
   proposed FilmSpec, edit narration or prompts and approve the
   structure before proceeding.
3. **Style or Asset Failures** – If the StyleEnforcerAgent or
   StoryboardAgent repeatedly fails to produce acceptable visuals, a
   human designer is notified to adjust style profiles or rewrite
   prompts.
4. **Ethical Flags** – Any “major” issue flagged by
   EthicalReviewAgent (e.g. potential sensationalism or graphic
   content) is escalated to a human ethics panel.  Minor issues may
   auto‑correct; major issues always require human judgement.
5. **Final Approval** – After the final film passes automated QA
   and ethical review, a human reviewer must watch the entire film
   and either approve it for publication or request changes.
6. **Meta‑Agent Rejection** – If the MetaAgent (see
   `docs/meta_agent.md`) recommends against publication due to low
   confidence or narrative/ethical concerns, human review is
   mandatory.

## Interface for Edits

The front‑end scene editor (see `docs/frontend_architecture.md`)
provides an editing interface for reviewers:

* **Scene list** – Displays each scene index, narration, visual
  prompt, tone and duration.  Scenes with QA failures are
  highlighted.
* **Narration field** – Editable text box for revising narration.
  Only content from the transcript may be used; editors can cut
  segments or rearrange but not invent new words.
* **Prompt field** – Editable text for refining visual prompts.  A
  style hint and negative prompt guidelines are shown for reference.
* **Tone slider** – Adjusts the emotional tone; underlying values
  map to TTS parameters via `tone_mapping.yaml`.
* **Regenerate button** – Allows regenerating the image or audio
  for that single scene without reprocessing the entire film.
* **Ethical override toggle** – Visible only to members of the
  ethics panel.  It allows overriding automated ethical flags and
  adding a justification.

All edits are version‑controlled.  When an editor saves changes,
the system writes a new FilmSpec version and triggers partial
regeneration of only the affected scenes.

## Regeneration Triggers

Human actions can trigger different regeneration scopes:

* **Scene regeneration** – Editing a single scene’s narration,
  prompt or tone queues only the relevant image and/or audio tasks.
* **Re‑planning** – If structural changes are made (adding,
  removing or reordering scenes), the PlannerAgent is called to
  generate a new FilmSpec version.  All downstream assets are
  invalidated and regenerated.
* **Full regeneration** – If an ethical override requires
  substantial changes (e.g. removing sensitive content throughout
  the film), a full regeneration is triggered.  Previous versions
  remain accessible via the versioning system.

Editors can preview regenerated scenes immediately in the UI and
approve them before reassembling the final film.

## Partial Regeneration

Partial regeneration reduces cost and turnaround time by updating
only the parts of a film that have changed.  The orchestrator
performs the following:

1. **Identify changed scenes** – Compare the edited FilmSpec to
   the previous version using the diff mechanism described in
   `docs/versioning_system.md`.
2. **Invalidate assets** – Mark image and audio URIs for changed
   scenes as stale.
3. **Queue tasks** – Enqueue `generate_images` and/or
   `generate_audio` tasks for the affected scenes.
4. **Reassemble film** – Once new assets are ready, call
   `render_video` to rebuild the final MP4.  Unchanged scenes are
   reused.

This workflow minimises regeneration and preserves earlier work.

## Ethical Override System

The ethical override system allows authorised humans to overrule
automated decisions:

* **Override flag** – The ethics panel can mark a FilmSpec or
  scene as “overridden”.  This bypasses minor or moderate ethical
  flags, allowing publication with a justification recorded in
  `ethical_flags.justification`.
* **Override reason** – A free‑text field where the panel
  explains why publication is warranted despite the flag (e.g.
  educational value outweighs discomfort).
* **Locked content** – Content tagged by an override cannot be
  automatically regenerated without panel approval.  This prevents
  the system from inadvertently removing or altering sensitive
  content.
* **Audit trail** – Overrides are logged in the audit table with
  user ID, timestamp and reason, ensuring accountability.

By combining structured human involvement with fine‑grained
regeneration controls and an ethical override mechanism, the system
maintains respect for survivors while efficiently incorporating
editorial judgement.
