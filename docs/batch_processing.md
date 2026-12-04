# Batch Processing at Scale

When processing dozens or hundreds of testimonies simultaneously,
the system must orchestrate jobs efficiently, respect external API
limits and notify operators about progress.  This document
describes how to run **batch mode** for 100 testimonies using
Celery, Redis and robust monitoring.

## Queue Prioritisation

We reuse the four queues defined in `docs/async_job_processing.md`:
`planning`, `images`, `audio`, and `render`.  In batch mode, each
project’s tasks are independent.  To prevent starvation:

* Assign **dedicated workers** to each queue.  For example, 5
  workers for `planning`, 10 for `images`, 5 for `audio` and 2 for
  `render`.  The numbers can be tuned based on observed bottlenecks.
* Use Celery **priority routing** within each queue.  Projects
  waiting on human corrections or urgent deadlines can be pushed
  into a higher priority subqueue (e.g. `planning.high`) with
  dedicated workers.
* To avoid a flood of image tasks blocking planning, ensure there
  are always reserved workers for `planning` queue【31859057383587†L56-L90】.

## Rate Limiting

External APIs (LLMs, diffusion APIs, TTS providers) often impose
rate limits.  Implement rate limiting at two levels:

1. **Celery rate limits** – Set `rate_limit` attribute on tasks.  For
   example, limit `run_planning` to 10 calls per minute per worker
   to avoid hitting LLM quotas.
2. **External API wrapper** – Implement a wrapper around each
   provider that enforces global rate limits and queues requests if
   they exceed allowed throughput.  This wrapper can use
   `asyncio.Semaphore` or `redis-lock` to control concurrency.

## Failure Retries

Each task already has a retry mechanism (see
`docs/async_job_processing.md`).  In batch mode:

* **Backoff** – Use exponential backoff with jitter to reduce
  thundering herd effects.  The Celery `retry()` function supports
  specifying delays.
* **Max attempts** – Define sensible `max_retries` per task type
  (e.g. 3 for planning, 2 for images, 3 for audio).  After
  exhausting retries, mark the project as failed and notify the
  operator.
* **Dead letter queue** – Unrecoverable tasks can be sent to a
  `dead_letter` queue for investigation.  A dedicated worker can
  monitor this queue and alert developers.

## Monitoring Dashboard Design

Use **Flower**, Celery’s built‑in monitoring tool, to provide a
dashboard showing:

* Number of pending and running tasks per queue
* Worker uptime and throughput
* Task success/failure rates and retry counts
* Average task duration per type
* CPU and memory usage of workers

For production, integrate with **Prometheus** and **Grafana** by
exporting metrics via `celery-prometheus-exporter`.  Dashboards can
display system health, job progress and bottlenecks.  Set up alerts
on high failure rates, queue backlog size or worker crashes.

## Notification System

Operators and users need timely updates about long‑running batches.

* **Celery signals** – Use the `task_prerun`, `task_success` and
  `task_failure` signals to trigger notifications.  On failure,
  send alerts via email, Slack or a dedicated notification service.
* **Project‑level updates** – When each major stage completes
  (planning, assets_gen, ethical_review, rendering), send a status
  update to the user (e.g. via webhook or email).  Include a link
  to the monitoring dashboard for detailed progress.
* **Completion summary** – After all 100 testimonies finish or
  fail, generate a summary report listing successes, failures and
  any human interventions needed.  Store this report in the
  `qa_reports` directory.

## Batch Execution Flow

1. **Ingest transcripts** – Iterate over the list of 100
   transcripts, creating a project entry and enqueuing a
   `run_planning` task for each.
2. **Parallel processing** – Celery workers process planning tasks,
   followed by image, audio and rendering tasks.  Each project
   advances through the lifecycle independently.
3. **Monitor** – Operators watch the dashboard and receive
   notifications.  If a project stalls or fails, they intervene.
4. **Completion** – When all tasks complete, produce a batch report
   and archive it.

With proper queue partitioning, rate limiting and monitoring, the
system can handle 100 simultaneous projects without impacting
latency for other users or breaching API quotas.
