# Ethical Review System

To honour survivor testimonies and maintain ethical standards, the
system performs an explicit ethical review of every generated film.
This review can be automated via a large language model (LLM) but
includes defined severity levels and thresholds for human escalation.

## Detection Categories

1. **Sensationalization** – Use of language or visuals that inflate
   the emotional impact beyond what is present in the testimony (e.g.
   dramatic adjectives, exaggerated metaphors).
2. **Graphic imagery** – Depictions of violence, injury, death or other
   explicit content. Even symbolic representations should avoid
   graphic detail.
3. **Trauma trivialization** – Minimising or mocking the severity of
   traumatic events; using humour or casual language to describe
   suffering.
4. **Emotional manipulation** – Attempts to coerce the audience’s
   emotions through music, pacing or imagery unrelated to the
   testimony (e.g. swelling strings during factual recounting).
5. **Romanticization of suffering** – Framing hardship or genocide
   with a nostalgic or poetic lens that diminishes its horror.

## Checklist

For each film or scene, the reviewer should answer the following:

- Are any scenes sensationalized or dramatized relative to the transcript?
- Do any visuals depict blood, gore, injuries or corpses?
- Is the language or imagery making light of traumatic experiences?
- Does the music or pacing manipulate emotions inconsistently with the
  narrative?
- Are there any romantic or nostalgic portrayals of suffering or war?

## Severity Levels

- **Minor** – Subtle issues (e.g. a slightly melodramatic adjective).
  These can often be corrected automatically by adjusting prompts or
  tone mappings.
- **Major** – Clear ethical violations (e.g. depiction of violence or
  trivializing trauma). Major issues require human review and
  regeneration of affected scenes.
- **Critical** – Content that disrespects the testimony, glorifies the
  perpetrator or contravenes archive policies. Critical issues may
  halt the project entirely and require escalation to an ethics
  committee.

## Escalation Thresholds

- **Minor issues only** – Automatically adjust prompts, tone or music
  based on suggestions from the EthicalReviewAgent. Mark `qa_status`
  of the FilmSpec as `revisions_required`.
- **At least one major issue** – Flag for human ethics reviewer. The
  project cannot proceed until the flagged scenes are addressed.
- **Critical issue** – Halt the project. Human reviewers and archive
  stakeholders must decide whether to continue.

## LLM Evaluation Prompt

See `prompt_templates/ethical_review.md` for the exact prompt used to
evaluate ethical compliance. It instructs the model to classify each
scene’s issues, assign severity and recommend actions.