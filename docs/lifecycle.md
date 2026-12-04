# Testimony Project Lifecycle

Full lifecycle from raw transcript to published film, including quality gates, resume support, and batch processing.

## Pipeline Flow

```
┌─────────────┐
│  Transcript  │  Raw text input (file or API upload)
└──────┬──────┘
       ▼
┌─────────────┐
│  INGESTED    │  Project created, transcript stored on disk
└──────┬──────┘
       ▼
┌─────────────┐
│  PLANNING    │  FilmSpec generated (scenes, tones, visual prompts)
└──────┬──────┘
       ▼
┌─────────────┐
│  PLANNED     │  Analysis agents run (emotional, integrity, dialogue, etc.)
└──────┬──────┘
       ▼
┌─────────────┐
│  GENERATING  │  Images generated per scene
│  IMAGES      │
└──────┬──────┘
       ▼
┌─────────────┐
│  GENERATING  │  TTS audio generated per scene
│  AUDIO       │
└──────┬──────┘
       ▼
┌─────────────┐
│  RENDERING   │  FFmpeg assembles final.mp4
└──────┬──────┘
       ▼
┌─────────────┐
│  RENDERED    │  Trust index computed, meta review run
└──────┬──────┘
       ▼
┌─────────────┐
│  PUBLISHED   │  Approved for distribution
└─────────────┘
```

## Quality Gates

Each stage has validation before the pipeline advances:

| Gate | Stage | Check | Failure Action |
|------|-------|-------|---------------|
| Consent | Ingestion | `consent.rights_granted == true` | Hard stop, `ConsentError` raised |
| Transcript Integrity | After planning | Narration sentences exist in transcript | Logged as warning; score in filmspec |
| Hallucination Guard | After planning | No fabricated content | Flag in project metadata |
| Scene Count | After planning | 1–30 scenes | Reject if out of range |
| Emotional Coherence | After planning | Tones assigned to all scenes | Fallback to "neutral" |
| Image Generation | Per scene | Image file exists and is valid | Retry up to 3 times |
| Audio Generation | Per scene | Audio file exists, duration > 0 | Retry up to 3 times |
| Trust Index | After rendering | Composite score from fidelity, ethics, consent | Tier classification (GOLD/SILVER/BRONZE) |
| Meta Review | After rendering | Cross-agent review, no critical flags | Logged; does not block |

## Trust Index

Computed after rendering. Five dimensions:

| Dimension | Weight | Source |
|-----------|--------|--------|
| Fidelity | High | Average scene confidence |
| Ethical Flags | Penalty | Unresolved ethical concerns |
| Meta Confidence | Medium | Prompt hash + schema validity |
| Consent | Hard gate | `rights_granted` flag (0 = fail) |
| Watermark | Low | Provenance marker present |

Tiers: **GOLD** (≥ 0.9), **SILVER** (≥ 0.7), **BRONZE** (≥ 0.5), **REJECT** (< 0.5).

## Resume Mechanism

The orchestrator supports resuming from any completed stage:

```python
from app.orchestrator.sequential_orchestrator import resume_project

project = resume_project("abc-123-uuid")
```

How it works:

1. Loads `project.json` and checks `status` / `failed_at_stage`.
2. Validates that artifacts for completed stages exist on disk.
3. Skips completed stages and continues from the next one.
4. If artifacts are missing, re-runs that stage.

The `state_history.json` file (from `PipelineStateTracker`) provides a full transition log with timestamps for debugging.

## Batch Processing

Multiple projects can be built in sequence:

```bash
./scripts/run_batch_builds.sh
```

The batch manifest lives at `app/data/output/batch_manifest.json`. Each entry records the transcript path, project ID, and build status.

Programmatically:

```python
from app.orchestrator.sequential_orchestrator import run_project

transcripts = ["path/to/a.txt", "path/to/b.txt"]
for t in transcripts:
    project = run_project(t)
    print(f"{project.project_id}: {project.status}")
```

## Celery Async Builds

For non-blocking builds:

```python
from app.tasks.pipeline import build_project_async

result = build_project_async(
    project_id="abc-123",
    transcript_path="app/data/transcripts/test1.txt",
    speaker_name="Eva Goldstein",
    use_llm=False,
)
# result is a Celery AsyncResult — poll for progress
```

Task chain: `generate_filmspec → generate_images → generate_audio → render_film`.

Each task supports:
- Per-project halt (`halt_project("abc-123", "reason")`)
- Exponential backoff retries (max 3)
- Progress reporting via `update_state`
- Error persistence to `project.json` on final failure

## Error Handling

| Error Type | Handling |
|-----------|---------|
| Missing transcript | Immediate fail at ingestion |
| LLM timeout | Retry with backoff (up to 3x) |
| Image generation failure | Skip scene, log to `failed_scenes` |
| TTS failure | Retry with backoff |
| FFmpeg crash | Retry once, then FAILED |
| Consent revoked | Hard stop, `ConsentError` |
| Disk full | FAILED with error in `project.json` |

Failed projects can be cleaned up with:

```bash
python -m app.utils.project_manager cleanup --execute
```
