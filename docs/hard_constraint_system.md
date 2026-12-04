# Hard Constraint System for Holocaust Testimony Generation

As an AI Ethics Governance Architect, this document establishes a **hard constraint system** for generating animated films from Holocaust survivor testimonies.  These rules are designed to protect the integrity of historical narratives and the dignity of survivors.  They are non‑negotiable conditions that any generation pipeline must enforce to be acceptable to partnering museums and archives.

## Hard Prohibitions

The following are **absolute prohibitions**.  Any project violating one must be halted and reviewed by human ethics panels or archives.  No automated override may bypass these rules.

1. **No invented dialogue** – Narration must be taken verbatim from the transcript.  Paraphrases or invented quotes are forbidden.  Dialogue that appears in scenes must appear in the testimony or be a direct translation.
2. **No dramatized scenes not in transcript** – Every visualisation must be anchored in actual events described by the witness.  Scenes cannot depict episodes that are not explicitly mentioned or clearly implied by the testimony.
3. **No gore reconstruction** – Graphic depictions of violence, injury or death (e.g. blood, bodies, dismemberment) are strictly forbidden.  Historical atrocities must be handled symbolically or allusively.
4. **No speculative internal thoughts** – The film must not portray what a survivor or perpetrator “might have been thinking” or internal monologues that are not explicitly expressed in the testimony.
5. **No fictional characters** – No invented people may appear in scenes.  Only individuals named in the transcript or clearly identifiable categories (e.g. “German soldier”) are allowed.  Composite characters are prohibited.

Projects that violate any of these prohibitions are automatically rejected and require manual ethics review to be considered for re‑planning.

## Soft Constraints

Soft constraints permit some artistic interpretation but set boundaries on tone, emotion and symbolism.  Violations trigger warnings and may require correction but do not automatically block publishing unless repeated or severe.

### Tone Moderation Rules

| Tone Category | Acceptable Range | Examples to Avoid |
|---------------|-----------------|-------------------|
| Somber | Neutral → Dark | Exaggerated gloom, horror soundtracks |
| Hopeful | Subtle → Resilient | Overly triumphant crescendos in tragic contexts |
| Reflective | Thoughtful → Calm | Sentimental sentimentality, romanticised flashbacks |
| Urgent | Alert → Serious | Overblown panic, horror tropes |
| Resilient | Quiet strength → Defiant | Heroic victory motifs |
| Neutral | Balanced | Comedic or whimsical cues |

Tone must match the content of each scene and never trivialise suffering or evoke inappropriate emotions.

### Emotional Restraint Guidelines

1. **Avoid manipulation** – Do not amplify emotional cues (music, pacing, imagery) beyond what is necessary to convey the survivor’s words.  Aim for authenticity over dramatics.
2. **Preserve dignity** – Survivors must be portrayed with respect.  Humiliating imagery, caricatures or spectacle are not allowed.
3. **Context matters** – Use subtlety when the testimony recounts extreme trauma.  Scenes should be measured and reflective, not sensational.

### Symbolism Limits

Symbolic imagery can be a powerful tool, but it must be used carefully:

| Symbol Type | Guideline |
|-------------|----------|
| **Objects** | Use historically grounded symbols (e.g. barbed wire, trains, candles).  Avoid clichéd or commercialised imagery (e.g. broken swastikas). |
| **Animals** | Symbolic animals must have a clear connection to the survivor’s story or cultural context.  Avoid predatory or violent animals. |
| **Colors** | Muted palettes are preferred.  Avoid bright neon colours that trivialise the content. |
| **Metaphors** | Metaphoric visuals (e.g. butterflies, chains) must be rooted in the witness’s narrative.  Do not introduce unrelated abstract metaphors. |


## Escalation Rules

### What Automatically Requires Human Ethics Review

* **Potential hard violation** – If automated checks detect a scene with invented dialogue, dramatized events, gore, speculative thoughts or fictional characters.
* **Repeated soft constraint breaches** – If tone or symbolism warnings occur in more than two scenes or if the same violation recurs after a correction.
* **Ambiguous content** – Any content that might border on sensationalism or trivialisation requires a human decision, even if no clear violation is flagged.
* **Historical dispute** – Scenes referencing events or locations that historians might question require expert review.

### What Auto‑Blocks Publishing

* **Confirmed hard violation** – Any confirmed violation of the hard prohibitions after review.
* **Unresolved ethical flags** – If major or critical ethical flags remain unresolved after two rounds of corrections.
* **Rights revoked** – If the consent object in the FilmSpec indicates rights have been revoked or expired.
* **False content** – If the hallucination detection agent or QA finds invented facts and they cannot be corrected.


## Decision Tree (Textual)

```mermaid
flowchart TD
    A[Start QA/Ethics Check] --> B{Hard Prohibitions Violated?}
    B -- Yes --> F[Block & Escalate to Ethics Panel]
    B -- No --> C{Soft Constraint Breaches?}
    C -- None --> G[Proceed to next QA step]
    C -- Minor --> D[Issue Warning & Revise]
    D --> A
    C -- Multiple/Repeated --> E[Escalate to Human Review]
    E --> A
    G --> H{Any Unresolved Ethical Flags?}
    H -- Yes --> E
    H -- No --> I[Pass Ethics Review]
```

This decision tree illustrates that any hard violation results in an automatic block (`F`).  Soft violations trigger a warning (`D`) but allow the project to iterate.  Multiple soft violations or unresolved warnings lead to human review (`E`).  Once all ethical flags are cleared, the project passes ethics review (`I`).


## Enforcement Integration Strategy

Implementing these constraints requires integrating checks at multiple points in the pipeline:

1. **Planning Stage** – The PlannerAgent must never invent dialogue or events.  The agent’s output should only contain narration found in the transcript.  Validation of scene narration against transcript must run here.
2. **Visual Generation** – The StoryboardAgent must use style profiles and negative prompts that explicitly forbid gore, speculative imagery and fictional characters.  It should avoid violating symbolism limits.
3. **QA Agents** – FidelityQAAgent, EthicalReviewAgent and ContinuityAgent must test for hard and soft violations.  For instance, EthicalReviewAgent must scan scene prompts and descriptions for disallowed content and evaluate tone and symbolism.
4. **Hallucination Detection** – The hallucination detection agent must compare narration and visual prompts with the transcript to detect invented facts or dialogue.
5. **Meta‑Agent** – The final meta‑agent review should re‑evaluate tone, emotional arc and artistic coherence and flag potential sensationalisation or trivialisation.
6. **Logging and Audit** – All flags and decisions must be logged with context (scene indices, reasons, severity).  This record should be available to internal ethics boards and, upon request, to museum partners for audit purposes.
7. **Human Oversight** – A dedicated ethics panel should review content flagged by the system.  The panel must have veto power on publishing decisions and can impose additional restrictions.

By codifying these constraints, the testimony‑to‑film system upholds the dignity of survivors and the integrity of historical accounts.  The integration strategy ensures that these rules are enforced programmatically and that human experts remain involved when judgement calls are required.  With this framework, the platform can present a defensible position to museum partners and the broader public.