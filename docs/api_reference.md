# API Reference

FastAPI application defined in `api/main.py`. Start with:

```bash
./scripts/start_api.sh
# or: uvicorn api.main:app --host 0.0.0.0 --port 8000 --reload
```

Interactive docs at `http://localhost:8000/docs`.

## Endpoints

### POST /api/projects

Create a project from JSON body.

**Request:**
```json
{
  "transcript_text": "I remember the day...",
  "speaker_name": "Eva Goldstein",
  "year_recorded": 1995
}
```

**Response (201):**
```json
{
  "project_id": "a1b2c3d4-...",
  "status": "INGESTED"
}
```

### POST /api/projects/upload

Create a project from file upload (multipart form).

| Field | Type | Required |
|-------|------|----------|
| `transcript` | file | Yes |
| `speaker_name` | string | No (default: "Unknown") |
| `year_recorded` | int | No |

**Response (201):** Same as above.

### GET /api/projects

List all projects.

**Response (200):**
```json
[
  {
    "project_id": "a1b2c3d4-...",
    "status": "RENDERED",
    "speaker_name": "Eva Goldstein",
    "created_at": "2026-03-02T02:44:10Z"
  }
]
```

### GET /api/projects/{project_id}

Full project metadata.

**Response (200):**
```json
{
  "project_id": "a1b2c3d4-...",
  "status": "RENDERED",
  "speaker_name": "Eva Goldstein",
  "created_at": "2026-03-02T02:44:10Z",
  "updated_at": "2026-03-02T02:45:29Z",
  "scene_count": 9,
  "trust_index": 0.825,
  "trust_tier": "SILVER",
  "warnings": []
}
```

### POST /api/projects/{project_id}/build

Queue a pipeline build.

**Request (optional body):**
```json
{
  "target_duration_seconds": 180,
  "consent": true,
  "use_llm": false
}
```

**Response (200):**
```json
{
  "project_id": "a1b2c3d4-...",
  "job_id": "build-a1b2c3d4-f9e8d7",
  "status": "queued",
  "message": "Build queued. Async execution requires a Celery/ARQ worker."
}
```

### GET /api/projects/{project_id}/filmspec

Return the filmspec JSON.

**Response (200):** Full filmspec object with scenes, tones, prompts.

### GET /api/projects/{project_id}/video

Stream the rendered video.

**Response (200):** `video/mp4` file download.

**Response (404):** Video not yet rendered.

### GET /api/projects/{project_id}/report

Return the build report.

**Response (200):**
```json
{
  "project_id": "a1b2c3d4-...",
  "status": "RENDERED",
  "trust_index": 0.825,
  "trust_tier": "SILVER",
  "meta_review": { ... },
  "build_report": { ... },
  "warnings": []
}
```

### DELETE /api/projects/{project_id}

Delete a project and all artifacts.

**Response (200):**
```json
{
  "project_id": "a1b2c3d4-...",
  "deleted": true
}
```

### GET /api/health

System health check.

**Response (200):**
```json
{
  "python_version": "3.13.5",
  "ffmpeg_available": true,
  "disk_free_gb": 42.5,
  "gpu_available": false,
  "registered_agents": [
    "dialogue_extractor",
    "emotional_classifier",
    "symbolic_restraint",
    "transcript_integrity"
  ]
}
```

## Error Responses

All errors return a JSON body:

```json
{ "detail": "Project abc-123 not found" }
```

| Code | Meaning |
|------|---------|
| 404 | Project, filmspec, or video not found |
| 422 | Request validation error (bad input) |
| 500 | Internal server error |
