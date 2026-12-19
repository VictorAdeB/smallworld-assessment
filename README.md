# Django REST + Celery Assessment

Token-authenticated Django REST API that queues background work with Celery (Redis broker), stores task ownership in PostgreSQL, and ships with Docker Compose, CI, and Terraform.

## Setup & run
```bash
cp .env.example .env          # edit DJANGO_SECRET_KEY
docker compose up --build     # starts db, redis, web, celery (migrations run automatically)
docker compose exec web python manage.py createsuperuser
```
Get a token and use the API:
```bash
curl -X POST localhost:8000/api/auth/token/ -d "username=alice&password=PASSWORD"
curl -X POST localhost:8000/api/process/ -H "Authorization: Token <TOKEN>" \
  -H "Content-Type: application/json" -d '{"email":"a@example.com","message":"hello"}'
curl localhost:8000/api/status/<task_id>/ -H "Authorization: Token <TOKEN>"
```

## Tests
```bash
docker compose run --rm web python manage.py test
# or without Docker/Postgres:
USE_SQLITE=true python manage.py test
```

## Architecture decisions
- **ECS Fargate** for web + Celery worker (no servers to patch), behind an **ALB** terminating HTTPS.
- **ElastiCache Redis** as broker (private, reachable only from the app security group).
- **RDS PostgreSQL** (private) for task ownership records.
- **Secrets Manager** for secrets; ECS execution role limited to `GetSecretValue` on one secret.
- A **DB model (`TaskRecord`)** links each task to its owner. Celery's result backend has no concept of users and expires results, so ownership checks need our own table.

## Security
- Token auth + `IsAuthenticated` by default on every endpoint.
- Ownership enforced in `TaskStatusView` (403 if `record.owner != request.user`). UUID task IDs are unguessable.
- Redis/RDS have no public access; only the app SG can reach them.
- No secrets committed; `.env` is git-ignored.

## CI/CD
GitHub Actions: checkout, install, test, build image tagged with the commit SHA.
- **Approval gate:** the `deploy-production` job uses a GitHub Environment with required reviewers.
- **Rollback:** images are tagged by SHA; roll back by pointing the ECS task definition at the previous known-good tag.

## Incident response (API errors spike + AWS flags unexpected credential activity)
- **Check first:** CloudTrail for the flagged key (actions, source IP, time) and CloudWatch error metrics; see whether they correlate.
- **Contain:** deactivate the IAM access key / revoke sessions.
- **Preserve evidence:** keep logs, snapshot affected resources, copy CloudTrail/VPC Flow/app logs to a locked, versioned S3 bucket.
- **Freeze and roll back:** pause the pipeline; roll back to the last known-good image if the release is suspect.
- **Rotate:** rotate secrets the credential could reach (Django SECRET_KEY, DB password, tokens); move CI to OIDC short-lived credentials.
- **Verify:** smoke tests, error rate back to baseline, no unauthorized calls in CloudTrail.
- **Communicate:** notify engineering and security lead (impact, status, next update time); blameless post-mortem afterwards.

## Observation from using SmallWorld
TODO: write 2-3 genuine sentences from your own use of the product.

## AI tool disclosure
TODO: state which AI tools you used and how you verified the code and tests yourself.
