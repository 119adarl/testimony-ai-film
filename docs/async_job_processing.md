# Asynchronous Job Processing with Celery and Redis

This document describes how the testimony‑to‑film platform uses **Celery**
and **Redis** to orchestrate long‑running operations such as LLM planning,
image generation, TTS narration and video rendering.  By pushing work to
background queues the API can respond immediately to clients instead of
blocking on heavy tasks.  The design follows industry best practices for
Celery deployments【31859057383587†L21-L50】【31859057383587†L56-L90】.

## Why Celery + Redis?

Celery is a battle‑tested distributed task queue for Python.  It supports
multiple message brokers; however, the Celery community strongly
recommends using a **real message broker** (e.g. RabbitMQ or Redis) rather
than a relational database【31859057383587†L21-L50】.  Relational databases are
not designed to handle the high frequency of polling and message
delivery required by a task queue.  Using them as brokers can lead to
disk I/O overload and degrade your primary application’s performance【31859057383587†L21-L50】.

Redis is an in‑memory data store that serves as an excellent broker and
result backend.  It pushes new tasks to workers without the polling
overhead of a database and scales to large numbers of workers without
slowing down the web application.

## Queue Design

To prevent less important tasks from blocking high‑priority operations,
each type of job has its own **dedicated queue**【31859057383587†L56-L90】.  We define
four queues:

| Queue               | Purpose                             |
|---------------------|--------------------------------------|
| `planning`          | Executes the PlannerAgent’s call to the LLM. |
| `images`            | Generates visual assets for each scene. |
| `audio`             | Generates TTS narration and mixes background music. |
| `render`            | Assembles the final video with FFmpeg. |

By routing tasks to specific queues and running separate worker
processes for each, we ensure that a flood of image‑generation jobs
cannot starve the planning or audio tasks.  Example worker commands:

```bash
celery -A workflow.tasks worker --loglevel=info --queues=planning --concurrency=2
celery -A workflow.tasks worker --loglevel=info --queues=images --concurrency=4
celery -A workflow.tasks worker --loglevel=info --queues=audio --concurrency=2
celery -A workflow.tasks worker --loglevel=info --queues=render --concurrency=1
```

## Celery Configuration

In `workflow/celery_config.py` we configure Celery to use Redis as the
broker and result backend:

```python
from kombu import Exchange, Queue

broker_url = 'redis://localhost:6379/0'
result_backend = 'redis://localhost:6379/1'

task_queues = (
    Queue('planning', Exchange('planning'), routing_key='planning'),
    Queue('images', Exchange('images'), routing_key='images'),
    Queue('audio', Exchange('audio'), routing_key='audio'),
    Queue('render', Exchange('render'), routing_key='render'),
)

task_routes = {
    'workflow.tasks.run_planning': {'queue': 'planning', 'routing_key': 'planning'},
    'workflow.tasks.generate_images': {'queue': 'images', 'routing_key': 'images'},
    'workflow.tasks.generate_audio': {'queue': 'audio', 'routing_key': 'audio'},
    'workflow.tasks.render_video': {'queue': 'render', 'routing_key': 'render'},
}

task_default_retry_delay = 300  # seconds
task_max_retries = 5
```

This configuration defines four exchanges and queues.  Each Celery task
declares which queue it belongs to via `task_routes`.  We set
reasonable defaults for retry delays and maximum retries.  Individual
tasks can override these values as needed.

## Task Definitions

Tasks live in `workflow/tasks.py`.  Each task is decorated with
`@celery_app.task` and uses the `bind=True` option to access the
`self` context for retries.  Here is an overview:

```python
from celery import Celery
from workflow.celery_config import *

celery_app = Celery(__name__)
celery_app.config_from_object('workflow.celery_config')

@celery_app.task(bind=True)
def run_planning(self, project_id, transcript_id, style_id):
    """Call the PlannerAgent and store FilmSpec."""
    try:
        # Call the LLM (via PlannerAgent) and write FilmSpec to DB
        ...
    except Exception as exc:
        raise self.retry(exc=exc)

@celery_app.task(bind=True)
def generate_images(self, filmspec_id):
    """Generate images for each scene and upload to storage."""
    ...

@celery_app.task(bind=True)
def generate_audio(self, filmspec_id):
    """Generate narration audio and background music."""
    ...

@celery_app.task(bind=True)
def render_video(self, filmspec_id):
    """Assemble images and audio into the final film."""
    ...
```

Each task returns immediately to the caller after it has been queued.
The API layer calls these tasks using `apply_async()` and thus
remains non‑blocking.  For example:

```python
# In api/main.py
from workflow.tasks import run_planning

@router.post('/projects/{project_id}/plan')
async def plan_project(project_id: str):
    run_planning.apply_async(args=[project_id, transcript_id, style_id])
    return {"status": "planning_started"}
```

The API returns immediately, while the planning task executes in the
background.  Results and status updates can be polled or delivered
through WebSockets.

## Avoiding Blocking API Calls

The core principle is to keep the web framework thread as free as
possible.  Long‑running operations such as LLM invocations and
FFmpeg processing should **never** run synchronously inside a request
handler.  Instead:

1. **Validate inputs** in the API layer and store metadata to the
   database.
2. **Enqueue a Celery task** with `apply_async()` specifying the
   appropriate queue.
3. **Return a 202 Accepted** response to the client with a task ID
   or project ID.
4. **Monitor task progress** through Celery’s result backend or send
   push notifications (e.g. via WebSocket or polling endpoint).

This approach decouples the API from heavy processing and leverages
Celery’s retry and error handling features【31859057383587†L122-L133】.

## Error Handling and Retries

Each task uses Celery’s built‑in retry mechanism with exponential
backoff【31859057383587†L122-L133】.  Transient errors (network glitches,
rate‑limits) are retried automatically.  Persistent errors cause the
task to fail and set the project status to an error state, which
triggers human intervention according to the lifecycle document.
