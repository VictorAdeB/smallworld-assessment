# Django REST + Celery Task API

A token-authenticated Django REST API that accepts an email and a message, queues the work with Celery and Redis, and lets each user check the status of **only their own** tasks. It ships with Docker Compose, a CI pipeline, and a Terraform example for AWS.

All data used locally is synthetic. Processing is simulated with a 2-second sleep.

## Contents

1. [What it does](#1-what-it-does)
2. [Run it locally](#2-run-it-locally)
3. [Test it](#3-test-it)
4. [CI/CD: approve, deploy, verify, roll back](#4-cicd-approve-deploy-verify-roll-back)
5. [AWS architecture and Terraform](#5-aws-architecture-and-terraform)
6. [Security](#6-security)
7. [Incident response](#7-incident-response)
8. [Observation from using SmallWorld](#8-observation-from-using-smallworld)
9. [AI tool disclosure](#9-ai-tool-disclosure)

---

## 1. What it does

| Endpoint | Method | Purpose |
|---|---|---|
| `/api/auth/token/` | POST | Exchange a username and password for an API token |
| `/api/process/` | POST | Validate `{email, message}`, queue a Celery task, return `202` with a `task_id` |
| `/api/status/<task_id>/` | GET | Return the task's status; `403` if it belongs to another user |

**Flow:** the API saves a `TaskRecord` row (owner, email, message, status) in PostgreSQL, then queues a Celery task through Redis. The worker moves the record from `PENDING` to `PROCESSING` to `COMPLETED`.

**Why a database model tracks ownership:** Celery's result backend knows nothing about users and expires results after a time. A `TaskRecord` table linked to the user gives a permanent, queryable owner for every task, so the ownership check is a simple comparison.

**Stack:** Django 5.1, Django REST Framework, Celery 5.5, Redis 7, PostgreSQL 17, Docker Compose.

## 2. Run it locally

**Requirements:** Docker Desktop (with Docker Compose) and Git.

```bash
# 1. Create your environment file from the example
cp .env.example .env            # Windows PowerShell: Copy-Item .env.example .env
# Edit .env and set DJANGO_SECRET_KEY to a long random value

# 2. Build and start db, redis, web and celery
docker compose up --build
```

Wait until the logs show `celery@... ready` and `Starting development server at http://0.0.0.0:8000/`. Migrations run automatically when the `web` container starts.

**Create a user and call the API** (in a second terminal):

```bash
docker compose exec web python manage.py createsuperuser
```

Get a token, either with `curl` or in the admin page at `http://localhost:8000/admin/` under **Tokens**:

```bash
curl -X POST http://localhost:8000/api/auth/token/ -d "username=YOURUSER&password=YOURPASS"
```

Submit a task and check it (Linux/macOS):

```bash
curl -X POST http://localhost:8000/api/process/ \
  -H "Authorization: Token YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"email":"a@example.com","message":"hello world"}'

curl http://localhost:8000/api/status/TASK_ID/ -H "Authorization: Token YOUR_TOKEN"
```

Windows PowerShell (avoids quote-escaping problems):

```powershell
$TOKEN = "YOUR_TOKEN"
$body = @{ email = "a@example.com"; message = "hello world" } | ConvertTo-Json
$resp = Invoke-RestMethod -Method Post -Uri "http://localhost:8000/api/process/" -Headers @{ Authorization = "Token $TOKEN" } -ContentType "application/json" -Body $body
Invoke-RestMethod -Uri "http://localhost:8000/api/status/$($resp.task_id)/" -Headers @{ Authorization = "Token $TOKEN" }
```

Run the status call twice, a few seconds apart, to see `PROCESSING` and then `COMPLETED`.

**Stop everything:** `docker compose down` (add `-v` to also delete the database volume).

**Environment variables** are listed with placeholder values in `.env.example`. The real `.env` is git-ignored and is never committed.

## 3. Test it

```bash
docker compose run --rm web python manage.py test
```

To run without Docker or Postgres, using a throwaway SQLite database:

```bash
# macOS/Linux
USE_SQLITE=true python manage.py test
# Windows PowerShell
$env:USE_SQLITE = "true"; python manage.py test
```

The tests (in `tasks/tests.py`) all pass:

| Test | What it proves |
|---|---|
| `test_unauthenticated_request_rejected` | A request without a token gets `401` |
| `test_invalid_input_returns_400` | A bad email or empty message gets `400` |
| `test_successful_task_submission_and_owner_status` | A valid submission returns `202` with a `task_id`, and the owner can read the task's status |
| `test_second_user_cannot_access_first_users_task` | A second user requesting the first user's task gets `403` |

The Celery call is mocked in the submission test, so the tests need no running Redis.

## 4. CI/CD: approve, deploy, verify, roll back

**Pipeline** (`.github/workflows/ci.yml`, GitHub Actions). On every push and pull request it:

1. Checks out the code.
2. Starts a PostgreSQL service container.
3. Installs dependencies and runs `python manage.py test`.
4. Builds the Docker image, tagged with the **Git commit SHA**.

**Approval gate.** The deploy job runs in a GitHub **Environment** named `production` that has required reviewers. The pipeline pauses there until a named person approves. Tests and the image build run automatically; nothing reaches production without a human decision. (Jenkins would use an `input` step for the same purpose.)

**Deploying.** After approval, the pipeline authenticates to AWS with OIDC, which gives short-lived credentials and avoids stored access keys. It then pushes the SHA-tagged image to Amazon ECR and updates the ECS task definition so the web and Celery services use the new image.

**Verifying a release.**
- Wait for ECS to report the new tasks healthy behind the load balancer's health check.
- Run a smoke test: get a token, `POST /api/process/`, then poll `GET /api/status/<id>/` until it reports `COMPLETED`.
- Watch the CloudWatch 5xx rate, latency, and the Celery queue length for 10 to 15 minutes, and compare them with the pre-release baseline.

**Rolling back.** Every image is tagged with its commit SHA and old task definition revisions are kept. To roll back, point the ECS services at the previous known-good revision (or re-run the pipeline on the previous SHA). ECS replaces the tasks with a rolling update. Database migrations should be backward-compatible (add before you remove) so the previous version can still run against the current schema.

## 5. AWS architecture and Terraform

I did not deploy this to a live AWS account. I wrote the infrastructure in `infra/main.tf` and ran `terraform init` and `terraform validate` against it to confirm the configuration is syntactically valid and internally consistent.

### Architecture I chose and why

```
Internet --HTTPS 443--> ALB --8000--> ECS Fargate (web + Celery worker)
                                          |-- 6379 --> ElastiCache Redis (private)
                                          |-- 5432 --> RDS PostgreSQL (private)
                                          '-- reads secrets from Secrets Manager
```

| Service | Why |
|---|---|
| **ECS Fargate** | Runs the web container and the Celery worker as separate services with no servers to patch. They scale independently: more workers when the queue grows, more web tasks when traffic grows. |
| **Application Load Balancer** | Terminates HTTPS and is the only public entry point. It health-checks the API and supports rolling deployments. |
| **ElastiCache (Redis)** | Managed Redis as the Celery broker and result backend. |
| **RDS PostgreSQL** | Durable storage for users, tokens and `TaskRecord` ownership data, with automated backups. |
| **Secrets Manager** | Holds `SECRET_KEY`, the database password and `REDIS_URL`, so none are baked into images or committed to Git. |
| **IAM task execution role** | Least-privilege role for ECS tasks. |
| **CloudWatch + CloudTrail** | Application metrics and logs, and an audit trail of every AWS API call. |

### What `main.tf` contains

- **Security groups** chained so each tier only trusts the one in front of it: the ALB group allows `443` from the internet; the app group allows `8000` **only from the ALB group**; the Redis group allows `6379` **only from the app group**; the RDS group allows `5432` **only from the app group**.
- **ElastiCache Redis** and **RDS PostgreSQL** (`publicly_accessible = false`, managed master password).
- **A Secrets Manager secret** and an **IAM role** whose policy allows only `secretsmanager:GetSecretValue` on that one secret's ARN.
- Outputs for the Redis and RDS endpoints.

### Known limitations and what I would improve

- The example uses the account's **default VPC** and its subnets for simplicity. A production version should create a dedicated VPC with **public subnets for the ALB** and **private subnets for ECS, Redis and RDS**, with NAT or VPC endpoints for outbound access.
- The ECS cluster, task definitions, ALB, ACM certificate and CloudWatch alarms are described above but are not written in Terraform in this submission.
- Add Redis encryption in transit and at rest, RDS encryption and backups, and an S3 bucket with versioning for log retention.

### Keeping Redis private

- Redis has **no public endpoint** and sits in private subnets.
- Its security group accepts connections **only from the app security group**, so nothing else, including the internet, can reach port 6379.
- In Docker Compose, the `redis` service has **no `ports:` mapping**, so it is reachable only inside the Compose network, not from the host.

### Credentials and permissions

- Secrets live in Secrets Manager and are injected into the containers at start-up; nothing sensitive is committed (`.env` is git-ignored).
- The ECS execution role has one permission on one resource.
- CI/CD uses OIDC with short-lived credentials instead of long-lived access keys, and the deploy role is limited to ECR push and ECS update.

## 6. Security

- **Authentication.** Every endpoint requires a DRF `TokenAuthentication` token, and `IsAuthenticated` is the default permission class, so a new endpoint is protected unless someone deliberately opens it. A missing or invalid token returns `401`.
- **Ownership enforcement.** Each `TaskRecord` stores its `owner`. `GET /api/status/<task_id>/` compares `record.owner_id` to `request.user.id` and returns `403` if they differ. Task IDs are random UUIDs, so they cannot be guessed or enumerated. The test `test_second_user_cannot_access_first_users_task` shows that a second user cannot read the first user's task.
- **Input validation.** The serializer checks for a valid email and a non-empty message of bounded length, and rejects anything else with `400` before any work is queued.
- **Redis privacy.** Private subnets, a security group that only accepts the app tier, and no published port in Compose (see section 5).
- **Secrets and permissions.** Secrets Manager, a least-privilege execution role, and OIDC for CI (see section 5).
- **Trade-off I would revisit.** `403` tells a caller that a task ID exists. Returning `404` for other users' tasks would avoid that, at the cost of less informative errors. With random UUIDs the risk is low, so I kept `403`.

## 7. Incident response

**Scenario:** shortly after a release, API errors rise and AWS reports unexpected activity involving a deployment credential.

**Investigating and containing the credential (short version)**

- **Investigate:** search CloudTrail for that access key or role: which API calls, from which IP addresses, at what times, and whether it touched Secrets Manager, ECR, ECS or IAM.
- **Contain:** deactivate the access key (or revoke the role's sessions with a deny policy) and pause the deployment pipeline so it cannot be reused.
- **Preserve:** CloudTrail, VPC Flow Logs, ALB access logs, CloudWatch application logs and ECS task logs.

**Full response plan**

1. **Check first.** Compare the CloudTrail activity for the flagged credential with the timeline of the release and the CloudWatch error graphs, to see whether the two problems are linked. Look for unexpected image pushes, task definition changes or secret reads.
2. **Contain immediately.** Deactivate the compromised key or revoke its sessions, and freeze the CI/CD pipeline. Containing comes before investigating further, because each extra minute is a chance for more damage.
3. **Preserve evidence.** Copy CloudTrail, VPC Flow Logs, ALB logs and application logs to a locked, versioned S3 bucket. Snapshot affected resources and keep suspect containers for analysis instead of deleting them.
4. **Decide: pause or roll back.** Pause deployments in every case. Roll back to the previous known-good image if the errors started with the release, if the deployed image or task definition was changed by the flagged credential, or if I cannot quickly show the release is clean. If the errors look unrelated to the release (for example, a Redis outage), I would fix that directly instead of rolling back.
5. **Rotate and remediate.** Rotate every secret the credential could read (Django `SECRET_KEY`, the database password, API tokens), invalidate user tokens if needed, and replace static keys with short-lived OIDC credentials.
6. **Verify recovery.** Run the smoke test (token, submit, status), check that the 5xx rate and latency are back to baseline, and confirm in CloudTrail that no unauthorized calls continue.
7. **Communicate.** Tell the engineering team and security lead early in the incident channel: what is affected, what is contained, what I am doing next, and when the next update will come. After recovery, write a blameless post-mortem with the timeline, root cause and follow-up actions.

## 8. Observation from using SmallWorld

**Feature explored: the home feed.**

While using the feed, content took noticeably longer to load than on other social platforms I use, and the delay was worst on a slow, unstable mobile connection. Posts and media appeared slowly, and the feed sometimes felt stuck instead of loading gradually.

**Reliability concern I would prioritise: feed load time and resilience on poor networks.** The feed is the first thing people see. If it is slow or fails on weak connections, users leave, and many of them will be on exactly those connections.

**What I would monitor or check**

- **Feed API:** p50/p95/p99 latency, error and timeout rates, and response payload size.
- **Client experience:** time to first content, time to first image, and the share of sessions where the feed fails to load, broken down by network type (3G, 4G, Wi-Fi) and by region.
- **Media delivery:** CDN cache hit ratio, origin load, and image and video load times.
- **Backend:** database query time for feed assembly, cache hit rate, and Redis and worker queue length.
- **Alerts:** on rising p95 latency, rising timeout rates, and falling CDN cache hit ratio.

**How I would make the feed load faster, especially on slow or unstable networks**

1. **Paginate with cursors.** Return a small first page (for example 10 to 15 posts) and load more as the user scrolls, instead of sending a large payload.
2. **Show content immediately.** Display skeleton placeholders and cached posts first, then update the screen, so the app never feels frozen.
3. **Optimise images.** Serve resized variants for the device (thumbnails in the feed, full size only on tap), use modern formats such as WebP or AVIF, and show a blurred low-quality preview while the real image loads.
4. **Use a CDN.** Cache media and static responses at edge locations close to users, and set proper cache headers (`Cache-Control`, `ETag`) so repeat views are served from cache.
5. **Cache the feed on the server.** Keep the assembled feed or hot queries in Redis so the database is not hit on every request.
6. **Make the client resilient.** Cache the last feed on the device, use stale-while-revalidate, retry failed requests with exponential backoff, and support resuming interrupted loads.
7. **Reduce what is sent.** Compress responses (gzip or Brotli), return only the fields the feed needs, and use HTTP/2 or HTTP/3 to cut connection overhead on weak networks.
8. **Adapt to the connection.** Lazy-load below-the-fold media, lower image quality or defer video autoplay on slow connections, and use adaptive-bitrate streaming (HLS) for video.
9. **Prefetch.** Preload the next page of the feed while the user reads the current one.
10. **Measure the result.** Set a target (for example, first content in under 2 seconds on a 3G connection) and track it as a service-level objective.

## 9. AI tool disclosure

**Tool used:** Claude (Anthropic's AI assistant).

**What it helped with:**
- Producing the initial project scaffold and reference implementation (Django app, Celery setup, Docker Compose, CI workflow, Terraform example, and a README draft).
- Helping debug problems I ran into on my machine: a missing Postgres driver in the Docker image, an incomplete Celery configuration, PowerShell quoting problems with `curl`, and a test that failed because I put an assertion in the wrong place.
- Suggesting exercises to practise small changes.

**How I verified and made it my own:**
- I ran the full stack with `docker compose up --build` and confirmed the web container applied migrations and the Celery worker connected to Redis and registered the task.
- I called all three endpoints myself with a real token: I submitted a task and watched its status move from `PENDING` to `PROCESSING` to `COMPLETED`, and I checked the `400` and `401` cases.
- I ran the automated test suite inside Docker and confirmed all tests pass, including the test that a second user gets `403` for another user's task.
- I made small changes myself (a validation rule and an extra field in the status response), writing the test first, watching it fail, making the change, and confirming it passes.
- I ran `terraform init` and `terraform validate` on the infrastructure code.
- I used SmallWorld myself and wrote the observation in section 8 from my own experience. I reviewed the technical explanations in this README and edited them so they reflect how I understand the system.
