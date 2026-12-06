import os

from celery import Celery

celery_app = Celery(
    "worker",
    broker=os.getenv("CELERY_BROKER_URL", "redis://redis:6379/0"),
    backend=os.getenv("CELERY_RESULT_BACKEND", "redis://redis:6379/0"),
    include=["app.tasks"],
)

celery_app.conf.update(
    task_acks_late=True,  # a worker crash mid-task returns the job to the queue
    worker_prefetch_multiplier=1,
    result_expires=3600,
)
