# Configuration

Configuration is loaded by `app/utils/config_loader.py` via the `PipelineConfig` class. Settings merge from multiple sources with a defined priority.

## Priority Order (highest wins)

1. **CLI arguments** — passed to `PipelineConfig.load(cli_overrides={...})`
2. **Environment variables** — `TESTIMONY_*` prefix
3. **Pydantic Settings** — `app/config.py` (reads `.env`)
4. **YAML config** — `config/default_config.yaml`
5. **Hardcoded defaults** — built into the code

## Quick Start

```bash
# Minimal .env file
cp .env.example .env   # if available, or create:
```

```env
# .env template
TESTIMONY_PROFILE=development

# LLM (optional — mock mode works without)
OPENAI_API_KEY=sk-...

# TTS (optional — mock mode works without)
ELEVENLABS_API_KEY=...

# Celery (optional — synchronous mode works without)
CELERY_BROKER_URL=redis://localhost:6379/0
CELERY_RESULT_BACKEND=redis://localhost:6379/1
```

## Environment Variables

| Variable | Default | Purpose |
|----------|---------|---------|
| `TESTIMONY_PROFILE` | `development` | Active config profile |
| `OPENAI_API_KEY` | *(none)* | OpenAI API key for LLM planning |
| `ELEVENLABS_API_KEY` | *(none)* | ElevenLabs API key for TTS |
| `CELERY_BROKER_URL` | `redis://localhost:6379/0` | Celery message broker |
| `CELERY_RESULT_BACKEND` | `redis://localhost:6379/1` | Celery result store |
| `DETERMINISTIC_MODE` | `0` | Lock all randomness for reproducible builds |
| `PYTHONHASHSEED` | *(system)* | Set to `0` in deterministic mode |

## Profiles

Defined in `config/default_config.yaml` under the `profiles` key. Selected via `TESTIMONY_PROFILE` env var.

### development (default)

- LLM temperature: 0.7
- Rendering FPS: 24, resolution: 1024x1024
- Max scenes: 15, max duration: 300s
- Log level: DEBUG

### production

- LLM temperature: 0.3
- Rendering FPS: 30, resolution: 1024x1024
- Max scenes: 20, max duration: 600s
- Log level: WARNING

### testing

- LLM temperature: 0.0
- Rendering FPS: 1, resolution: 512x512
- Max scenes: 5, max duration: 60s
- Log level: DEBUG

## YAML Config Structure

```yaml
# config/default_config.yaml
style_profile:
  visual_style: "muted watercolour with archival texture"
  aspect_ratio: "16:9"

tone_mapping:
  default_tone: "neutral"

paths:
  projects_dir: "app/data/projects"
  transcripts_dir: "app/data/transcripts"

llm:
  provider: "openai"
  model: "gpt-4o"
  temperature: 0.7

rendering:
  fps: 24
  resolution: "1024x1024"

guards:
  max_scenes: 15
  max_duration_seconds: 300

profiles:
  development: { ... }
  production: { ... }
  testing: { ... }
```

## Usage

```python
from app.utils.config_loader import PipelineConfig

cfg = PipelineConfig.load()
cfg.active_profile           # "development"
cfg.llm_settings             # {"provider": "openai", "model": "gpt-4o", ...}
cfg.rendering_settings       # {"fps": 24, "resolution": "1024x1024"}
cfg.get("llm.temperature")   # 0.7
cfg.paths                    # {"projects_dir": "...", "transcripts_dir": "..."}

# With CLI overrides
cfg = PipelineConfig.load(cli_overrides={"llm": {"temperature": 0.0}})

# Validate configuration
warnings = cfg.validate()
# ["No OPENAI_API_KEY set — LLM calls will fail", ...]
```

## Validation

`cfg.validate()` checks for:

- Missing API keys (warning, not error)
- Invalid rendering FPS (< 1)
- Excessive guard limits (> 30 scenes)
- Inconsistent settings
