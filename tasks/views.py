from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import TaskRecord
from .serializers import ProcessTaskSerializer, TaskRecordSerializer
from .tasks import process_message_task


class ProcessTaskView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = ProcessTaskSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        record = TaskRecord.objects.create(
            owner=request.user,
            email=serializer.validated_data["email"],
            message=serializer.validated_data["message"],
            status=TaskRecord.Status.PENDING,
        )

        process_message_task.apply_async(
            args=[record.id],
            task_id=str(record.task_id),
        )

        return Response(
            {
                "task_id": str(record.task_id),
                "status": record.status,
            },
            status=status.HTTP_202_ACCEPTED,
        )


class TaskStatusView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, task_id):
        record = get_object_or_404(TaskRecord, task_id=task_id)
        if record.owner_id != request.user.id:
            return Response(
                {"detail": "You do not have permission to access this task."},
                status=status.HTTP_403_FORBIDDEN,
            )

        data = TaskRecordSerializer(record).data
        return Response(data, status=status.HTTP_200_OK)
