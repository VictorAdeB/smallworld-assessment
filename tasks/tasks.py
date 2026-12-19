import time
from celery import shared_task
from .models import TaskRecord


@shared_task(bind=True, max_retries=3, default_retry_delay=5)
def process_message_task(self, record_id: int) -> str:
    try:
        record = TaskRecord.objects.get(pk=record_id)
        record.status = TaskRecord.Status.PROCESSING
        record.save(update_fields=["status", "updated_at"])

        # Simulate work locally with synthetic data
        time.sleep(2)

        record.status = TaskRecord.Status.COMPLETED
        record.result = f"Processed synthetic message for {record.email}"
        record.save(update_fields=["status", "result", "updated_at"])
        return str(record.task_id)
    except TaskRecord.DoesNotExist:
        return "missing"
    except Exception as exc:
        TaskRecord.objects.filter(pk=record_id).update(status=TaskRecord.Status.FAILED)
        raise self.retry(exc=exc)
