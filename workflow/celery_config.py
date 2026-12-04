"""
Celery configuration for the testimony project.

This module defines broker settings, result backend, and queue
definitions.  It is loaded by `workflow.tasks` to configure the
Celery application.  Redis is used as both broker and result
backend.  Four dedicated queues are declared for planning, image
generation, audio, and rendering.  See `docs/async_job_processing.md`
for details.

Note: Modify `broker_url` and `result_backend` to point to your
production Redis instance.  For testing locally, Redis must be
running at the specified address.
"""

from kombu import Exchange, Queue

broker_url = 'redis://localhost:6379/0'
result_backend = 'redis://localhost:6379/1'

# Define dedicated exchanges and queues for each task type
task_queues = (
    Queue('planning', Exchange('planning'), routing_key='planning'),
    Queue('images', Exchange('images'), routing_key='images'),
    Queue('audio', Exchange('audio'), routing_key='audio'),
    Queue('render', Exchange('render'), routing_key='render'),
)

# Route tasks to the appropriate queue
task_routes = {
    'workflow.tasks.run_planning': {'queue': 'planning', 'routing_key': 'planning'},
    'workflow.tasks.generate_images': {'queue': 'images', 'routing_key': 'images'},
    'workflow.tasks.generate_audio': {'queue': 'audio', 'routing_key': 'audio'},
    'workflow.tasks.render_video': {'queue': 'render', 'routing_key': 'render'},
}

# Default retry settings: wait 5 minutes between retries and allow up to 5 attempts
task_default_retry_delay = 300  # seconds
task_max_retries = 5