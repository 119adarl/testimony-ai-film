# Storage Structure

All project data lives on the local filesystem under `app/data/projects/`. Each project is a self-contained directory identified by a UUID.

## Project Directory Layout

```
app/data/projects/{uuid}/
├── project.json           Project metadata (status, paths, trust score, etc.)
├── filmspec.json          Generated film specification (scenes, tones, prompts)
├── transcript.txt         Raw transcript (when uploaded via API)
├── images/
│   ├── scene_00.png       Generated image per scene
│   ├── scene_01.png
│   └── ...
├── audio/
│   ├── scene_00.wav       TTS narration per scene
│   ├── scene_01.wav
│   └── ...
├── final.mp4              Rendered video
├── final.watermark.json   Provenance watermark
├── title_card.png         Title card image
├── title_card.wav         Title card audio
├── subtitles.srt          SRT subtitle file (if generated)
├── subtitles.vtt          WebVTT subtitle file (if generated)
├── build.log              Build log
├── build_report.json      Structured build report
├── build_report.txt       Human-readable build report
├── meta_review.json       MetaAgent review results
├── legal_review.json      Legal review results
├── state_history.json     State machine transition log
└── preview_test/          Preview renderer output (if generated)
```

## Key Files

| File | Format | Purpose |
|------|--------|---------|
| `project.json` | JSON | Central metadata: status, paths, trust index, warnings, all agent outputs |
| `filmspec.json` | JSON | Scene definitions: narration, tone, visual prompts, duration |
| `state_history.json` | JSON | State tracker: current state, transition history with timestamps |
| `build_report.json` | JSON | Build metrics: timing, scene count, trust breakdown |
| `meta_review.json` | JSON | MetaAgent's cross-agent review and recommendations |

## Data Management

### Listing Projects

```bash
python -m app.utils.project_manager list
python -m app.utils.project_manager list --status rendered
```

### Searching

```bash
python -m app.utils.project_manager search "sample"
```

### Disk Usage

```bash
python -m app.utils.project_manager disk-usage
```

### Export

Export a project as a portable zip archive:

```bash
python -m app.utils.project_manager export <project-id> output.zip
python -m app.utils.project_manager export <project-id> output.zip --no-video
```

The zip uses relative paths (`{project-id}/file`) for portability.

### Cleanup

```bash
# Dry run — list what would be removed
python -m app.utils.project_manager cleanup --dry-run

# Actually remove FAILED projects
python -m app.utils.project_manager cleanup --execute
```

### Programmatic Access

```python
from app.utils.project_manager import ProjectManager

pm = ProjectManager()
pm.list_projects(status="RENDERED")
pm.get_project("abc-123")
pm.delete_project("abc-123", confirm=True)
pm.disk_usage()
pm.compare_projects("id-a", "id-b")
pm.cleanup_failed(dry_run=True)
pm.cleanup_old(days=30, dry_run=True)
```

## Transcripts

Raw transcripts are stored in `app/data/transcripts/`. The `transcript_path` field in `project.json` references the source file. When created via the API, a copy is placed in the project directory as `transcript.txt`.
