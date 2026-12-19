from rest_framework import serializers


class ProcessTaskSerializer(serializers.Serializer):
    email = serializers.EmailField()
    message = serializers.CharField(min_length=1, max_length=2000, trim_whitespace=True)


class TaskRecordSerializer(serializers.Serializer):
    task_id = serializers.UUIDField(read_only=True)
    status = serializers.CharField(read_only=True)
    email = serializers.EmailField(read_only=True)
    result = serializers.CharField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)
