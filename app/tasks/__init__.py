"""Celery async tasks for the testimony-to-film pipeline."""

from app.tasks.celery_app import celery_app

__all__ = ["celery_app"]
