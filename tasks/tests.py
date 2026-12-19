from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from .models import TaskRecord

User = get_user_model()


class TaskAPITests(APITestCase):
    def setUp(self):
        self.user_a = User.objects.create_user(username="alice", password="password123")
        self.user_b = User.objects.create_user(username="bob", password="password123")
        self.token_a = Token.objects.create(user=self.user_a)
        self.token_b = Token.objects.create(user=self.user_b)

    def _auth_client(self, token: Token):
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")

    def test_unauthenticated_request_rejected(self):
        url = reverse("process-task")
        response = self.client.post(url, {"email": "test@example.com", "message": "hi"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_invalid_input_returns_400(self):
        self._auth_client(self.token_a)
        url = reverse("process-task")
        response = self.client.post(url, {"email": "not-an-email", "message": ""}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    @patch("tasks.views.process_message_task.apply_async")
    def test_successful_task_submission_and_owner_status(self, mock_apply_async):
        self._auth_client(self.token_a)
        process_url = reverse("process-task")
        response = self.client.post(
            process_url,
            {"email": "user@example.com", "message": "Hello worker"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        task_id = response.data["task_id"]
        mock_apply_async.assert_called_once()

        status_url = reverse("task-status", kwargs={"task_id": task_id})
        status_response = self.client.get(status_url)
        self.assertEqual(status_response.status_code, status.HTTP_200_OK)
        self.assertEqual(status_response.data["task_id"], task_id)
        self.assertEqual(status_response.data["message"], "Hello worker")

    def test_second_user_cannot_access_first_users_task(self):
        record = TaskRecord.objects.create(
            owner=self.user_a,
            email="secret@example.com",
            message="Private payload",
        )
        self._auth_client(self.token_b)
        status_url = reverse("task-status", kwargs={"task_id": record.task_id})
        response = self.client.get(status_url)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
