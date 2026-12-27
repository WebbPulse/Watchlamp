# CLAUDE.md

Watchlamp: multi-tenant uptime monitoring, synthetic checks and public status
pages. A FastAPI Lambda, two React/TypeScript SPAs and Terraform, serverless
only (Lambda, DynamoDB, EventBridge, S3 and CloudFront; no EC2, VPC or NAT).

## Commands

### Frontends (`frontend/dashboard/`, `frontend/status-page/`)

```bash
npm ci                   # Installs from package-lock.json only
npm run dev              # Vite dev server: dashboard 5173, status page 5174
npm run build            # tsc -b + Vite build
npm run lint             # ESLint (prettier/prettier runs as a rule)
npm run format:check     # Prettier check
npm run test:run         # Vitest once; CI appends -- --coverage
```

`@webbpulse/*` packages resolve from CodeArtifact through each app's `.npmrc`:
run `aws codeartifact login --tool npm --domain webbpulse --domain-owner 432410731887 --repository npm --namespace webbpulse --region us-west-2 --profile WebbPulse-Artifacts/AgentToolkit >/dev/null 2>&1`
before installing. Never read `~/.npmrc`.

### Backend (`backend/`)

```bash
uv sync --locked
docker compose up -d
export DYNAMODB_ENDPOINT_URL=http://localhost:8001
uv run webbpulse-tables create-local --specs app.db:ALL_TABLES --no-identity --prefix watchlamp-local
uv run uvicorn app.main:app --reload       # every route
PORT=8013 uv run python -m app.lambda_api  # as deployed
```

`webbpulse` resolves from the CodeArtifact `codeartifact` uv index, whose URL
carries the `aws@` username. uv authenticates through the `keyrings.codeartifact`
keyring backend with `UV_KEYRING_PROVIDER=subprocess` and the machine's
keyringrc pointing at the `WebbPulse-Artifacts/AgentToolkit` profile. Never call
`aws codeartifact get-authorization-token` in a shell.
The profile is `WebbPulse-Artifacts/AgentToolkit` (not `Artifacts/...`) and the
domain lives in us-west-2; other regions answer "Domain not found".

### Infra (`infra/`)

```bash
terraform init -backend=false
terraform fmt -check -recursive
terraform validate
```

Regenerate `.terraform.lock.hcl` after a provider change with
`terraform providers lock -platform=linux_amd64 -platform=linux_arm64 -platform=darwin_arm64 -platform=darwin_amd64`.

## Standards

- **Targeted tests.** Backend (moto-backed, no AWS needed):
  `uv run pytest tests/test_x.py::test_name -o addopts=` (the `pytest.ini`
  addopts add coverage). Frontend: `npm run test:run -- src/App.test.tsx`.
- **Lint and format.** Backend: `uv run ruff check .`, `uv run ruff format --check .`,
  `uv run pyright`. Ruff selects `ALL`. Frontend: `npm run lint`,
  `npm run format:check`, typechecking in `npm run build`. ESLint is
  `recommendedTypeChecked` through `@webbpulse/eslint-config`.
- **Docstrings.** Python: Google style. TypeScript: TSDoc. Terraform: a
  `description` on every variable and output.
- **Typing.** Pyright `standard`. TypeScript `strict` and
  `noUncheckedIndexedAccess` through the `@webbpulse/tsconfig` preset.
- **Hash pinning.** `uv.lock`, both `package-lock.json` files and
  `infra/.terraform.lock.hcl` are committed and installs are frozen
  (`uv sync --locked`, `npm ci`). Images are pinned by `@sha256`, third-party
  actions by commit SHA; org workflows stay on `@v3`.

## Architecture

### Frontends

- **Dashboard** (`frontend/dashboard`): the tenant-facing app, in the Night
  Shift design system. Behind sign-in (`/sign-in`), it lists monitors at
  `/monitors` and shows each one at `/monitors/:monitorId`; `/` redirects to
  the list. Incidents, Maintenance, Status page and Settings are placeholders.
  The deployed e2e journey opens `/` signed out and checks that it lands on
  the sign-in page (`[data-testid=page-sign-in]`)
- **Status page** (`frontend/status-page`): the public status page. Today a
  shell rendering `[data-testid=page-status]`
- **Brand** (`frontend/brand`): the Night Shift assets both SPAs share:
  `theme.css` tokens, `fonts.css` and `fonts/`, `StatusGlyph.tsx`,
  `contrast.ts`, the shared `prettier.config.js`, and `public/`, which each
  app's Vite config serves as its `publicDir`
- **Status page hosting** (`infra/status_pages.tf`): one distribution serves
  every page. The `status-host-router` CloudFront Function looks the Host up in
  the `watchlamp-<env>-status-hosts` KeyValueStore and rewrites `/status.json`
  to `/pages/<page_id>/status.json`; unknown hosts and direct `/pages/` requests
  are 404. The API writes the routes (`app/domains/statuspages/hosts.py`) after
  every page write, from `STATUS_DOMAIN` and `STATUS_HOSTS_KVS_ARN`. Pages are
  served at `<slug>.<status_page_domain>` (production only until staging has a
  zone) and at custom domains, which are alternate domain names on one free ACM
  certificate: a domain sits in `status_page_pending_custom_domains` until the
  tenant publishes the CNAME from `status_page_pending_certificate_validation`,
  then moves to `status_page_custom_domains`
- Both build with `VITE_API_BASE_URL` from the Environment's `API_BASE_URL`

### Backend

- **Runtime**: one FastAPI app served by the zip function `watchlamp-<env>-api`
  through its `live` alias (Python 3.13, arm64, `module.api_lambda` from the
  platform `lambda-api` module). The Lambda Web Adapter layer execs `run.sh`,
  which runs `app.lambda_api`. Domains register in `app/wiring.py`
  (`webbpulse.composition`): monitors, incidents, statuspages, alerts and
  identity
- **Routes**: `GET /`, `GET /health` (liveness and `commit`, no dependency call)
  and `GET /ready` (describes the main table, 503 on failure; not routed at the
  gateway) come from the shared health router and stay out of the OpenAPI
  document, plus the `/v1` domains. `GET /ping` (out of the schema, no
  dependency call) is the Lambda Web Adapter readiness probe. The deployed app
  (`app.lambda_api`) builds each domain on its first request
  (`app/lazy_domains.py`), routed by `app/route_manifest.py`; after a route
  change run `REGENERATE_ROUTE_MANIFEST=1 uv run pytest tests/test_lazy_domains.py -o addopts=`. API Gateway uses explicit route keys
  and no `$default`; tenant routes set `require_identity_jwt`
- **Auth**: the native JWT authorizer (`identity_jwt` on `module "api"`) turns
  on when the workspace sets `identity_issuer`; audience is
  `watchlamp-<env>-api`. Until then the app's `current_org` dependency 401s
  every tenant request, since no authorizer verified a token
- **OpenAPI**: `backend/openapi.json` is committed. After any route or schema
  change run `uv run python scripts/export_openapi.py`;
  `tests/test_openapi_export.py` fails on drift and on any gateway route key
  the document does not declare
- **CORS is owned by API Gateway**: `module "api"` allows the two CloudFront
  origins; the app reads the same list from `CORS_ALLOW_ORIGINS`
- **Database**: one single-table DynamoDB table, `watchlamp-<env>-main`
  (string `PK`/`SK`, on-demand, TTL `expires_at`). Definition in `app/db.py`
- **Events**: one EventBridge bus, `watchlamp-<env>`, named to the app in
  `EVENT_BUS_NAME`
- **Config**: `ENVIRONMENT`, `DYNAMODB_TABLE_PREFIX`, `DYNAMODB_ENDPOINT_URL`,
  `EVENT_BUS_NAME`, `CORS_ALLOW_ORIGINS`, `LOG_LEVEL`, `ENVELOPE_MASTER_SECRET_ID`
  (`ENVELOPE_MASTER_KEY` locally and in tests)
- **Secrets at rest**: monitor header values and alert sink tokens are sealed with
  `PurposeEnvelope` (`app/crypto.py`), one purpose per kind, held as `SecretEnvelope`.
  The master key is the Secrets Manager secret `watchlamp/<env>/envelope-master`,
  generated by Terraform in `infra/secrets.tf` as a write-only value (`generate = true`,
  `version = 1`); nobody reads or seeds it by hand. Changing its version, generate
  settings or resource address rotates the key and makes every sealed value unreadable;
  `backend/tests/test_infra_envelope_master_guard.py` fails CI on any such change, and a
  real rotation needs a planned re-seal migration (module-level guard: PLAT-897)

## Deployment

Follows the global delivery pipeline. Repo-specific facts:

- Accounts: staging `774098480052`, production `860922940110`. The stack is
  in `us-west-2`, the estate default, next to CodeArtifact and the Lambda
  artifact buckets. The `aws.use1` provider alias reaches `us-east-1` for the
  future cross-region confirmer and for any CloudFront ACM certificate.
- State lives on the WebbPulse Terraform control plane, workspaces
  `Watchlamp-staging` and `Watchlamp`, working directory `infra/`,
  declared in WebbPulse-Platform. There is no `cloud` or `backend` block: the
  workspaces are VCS-driven. Each workspace passes `env/<environment>.tfvars`
  (environment, account, region, domain); the plan fails if the run role
  resolves to a different account than `aws_account_id`.
- DNS: production owns the `watchlamp.dev` apex zone (`Z01462541UQK6J7SFITT6`,
  created by the Route 53 Registrar), adopted by a production-only `import`
  block in `route53.tf`. Staging owns `staging.watchlamp.dev`, delegated from
  the apex through `parent_route53_zone_id`. Each environment serves the
  dashboard on its apex (`watchlamp.dev`, `staging.watchlamp.dev`), with
  `app.<env domain>` a 301 to the apex that keeps the path, the API at
  `api.<env domain>` and status pages at `<slug>.status.<env domain>`, with
  certificates and alias records in its own zone.
- Terraform never ships application code, and a fresh account needs no
  manual upload. Every function, the `lambda-api` ones (api, alert-worker)
  and the `lambda-function` ones (check-worker, status-renderer,
  email-feedback, check-confirmer), is created from the module's own
  placeholder package (`bootstrap_package = "placeholder"`, platform modules
  2.70.0+), sent with the CreateFunction call, so nothing is uploaded to S3
  first. CI publishes the real code; the placeholders refuse every invocation
  until the first deploy.
- `deploy-backend.yml` builds the zip through `python-lambda-zip.yml@v3` when
  the Environment sets `LAMBDA_ARTIFACT_BUCKET`, waits for the workspace apply
  through `plane-apply-wait.yml@v3`, then deploys the five us-west-2 functions
  and the us-east-1 `check-confirmer` through `lambda-api-deploy.yml@v3`, which
  publishes, moves `live` and smokes `GET /health` on the api. A last job
  smokes the check worker and the confirmer. Rollback is `update-alias live`
  to the previous version.
- `deploy-frontend.yml` deploys both SPAs through `spa-deploy.yml@v3`.
- Until `CI_AWS_ROLE_ARN` is set, `ci.yml` skips every job that needs AWS
  or CodeArtifact (backend, both frontends, e2e local) and `all-checks-passed`
  counts the skips as success.
- `e2e.yml` runs on completion of either deploy through `workflow_run`, so the
  workflows keep the names `Deploy Backend` and `Deploy Frontend`. A
  `workflow_run` job runs on `main`, which the `staging` environment refuses
  (PLAT-291), so for staging deploys it re-dispatches itself on `staging` with
  the deployed `sha`, and that run publishes `e2e (staging)`.

### Environment variables (`staging`, `production`)

| Variable | From |
|---|---|
| `AWS_DEPLOY_ROLE_ARN` | output `github_actions_role_arn` |
| `CI_AWS_ROLE_ARN` | output `github_actions_ci_role_arn` (also needed at repo scope for PR CI) |
| `CODEARTIFACT_DOMAIN_OWNER` | `432410731887` |
| `LAMBDA_ARTIFACT_BUCKET` | `webbpulse-lambda-artifacts-<account>-us-west-2` |
| `DASHBOARD_S3_BUCKET`, `DASHBOARD_CLOUDFRONT_DISTRIBUTION_ID` | outputs `dashboard_*` |
| `STATUS_PAGE_S3_BUCKET`, `STATUS_PAGE_CLOUDFRONT_DISTRIBUTION_ID` | outputs `status_page_*` |
| `API_BASE_URL` | output `api_url` |
| `STAGING_DEPLOY_ENABLED` | `true` on staging |

## Gotchas

- Keep the primary stack in `us-west-2`: Lambda zips must sit in a
  same-region bucket, Platform's artifact buckets are `us-west-2` only, and
  the shared zip and SPA workflows use one `aws-region` for CodeArtifact and
  S3. Only the confirmer and CloudFront certificates use `aws.use1`.
- `fastapi` includes routers lazily, so tests read routes from
  `app.openapi()["paths"]`, not `app.routes`.
