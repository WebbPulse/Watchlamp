# Watchlamp

Watchlamp is a hosted uptime monitor for teams that run websites and APIs. It checks HTTP endpoints on a schedule, opens an incident when one fails, sends alerts, and publishes a public status page.

- HTTP monitors with assertions, checked as often as every 30 seconds depending on the plan
- A failing check is run again from a second AWS region before an incident opens
- Alerts by email, signed webhook or Standupless, with Linear available through the API only
- Maintenance windows, and public status pages with incident updates

It runs serverless on AWS: Lambda, DynamoDB, EventBridge, S3 and CloudFront.

## Status

Watchlamp is in early development and **not open to the public**.

- The dashboard is deployed at [watchlamp.dev](https://watchlamp.dev) and the API at `https://api.watchlamp.dev`, but registration is closed, so only existing accounts can sign in.
- HTTP is the only monitor type. Browser and multi-step synthetic checks are not built.
- The dashboard's Incidents and Settings sections are placeholders. Incidents are available through the API.
- Billing is turned off in both environments.
- The staging environment is behind an access gate and is not public.

## Layout

| Path | What it is |
|---|---|
| `backend/` | FastAPI on Lambda through the Lambda Web Adapter, plus the check, alert and status workers. `e2e/` holds the end-to-end suite. |
| `frontend/dashboard/` | The signed-in dashboard, React and Vite |
| `frontend/status-page/` | The public status page, React and Vite |
| `frontend/brand/` | The Night Shift theme, fonts, icons and status shapes both frontends import |
| `infra/` | Terraform for the staging and production environments |

## Run locally

You need Python 3.13, uv, Node 22 or newer, npm and Docker. You also need read access to WebbPulse's private CodeArtifact packages (`webbpulse` and `@webbpulse/*`); `CLAUDE.md` has the sign-in steps.

Start the API on port 8000:

```sh
cd backend
docker compose up -d
uv sync --locked
export DYNAMODB_ENDPOINT_URL=http://localhost:8001 DYNAMODB_TABLE_PREFIX=watchlamp-local
export AWS_ACCESS_KEY_ID=local AWS_SECRET_ACCESS_KEY=local AWS_DEFAULT_REGION=us-west-2
uv run webbpulse-tables create-local --specs app.db:ALL_TABLES --no-identity --prefix watchlamp-local
uv run uvicorn app.main:app --reload
```

To work on the dashboard without a backend, run it on sample data on port 5173:

```sh
cd frontend/dashboard
npm ci
npm run dev:fixtures
```

`npm run dev` uses the local API instead. In `frontend/status-page/`, `npm run dev` starts the status page on port 5174; it has no sample data and shows "Status page not found" until something serves a `status.json`.

After changing a route, run `uv run python scripts/export_openapi.py` from `backend/` to update `openapi.json`.

## Test

```sh
cd backend && uv run pytest
cd frontend/dashboard && npm run test:run && npm run lint && npm run typecheck && npm run format:check
```

The status page has the same npm scripts. CI also runs Playwright tests for both frontends, tests the CloudFront Functions, lints the Terraform and runs an end-to-end suite against a local stack.

## Delivery

Pull requests target `staging` and must pass `all-checks-passed`. Merges to `staging` deploy to the staging account and run `e2e (staging)`; a `staging` to `main` release PR deploys production. The Terraform workspaces apply on merge.

## Verifying webhook signatures

A webhook sink POSTs a JSON body signed with the sink's secret. The
`Watchlamp-Signature` header looks like `t=1733728000,v1=<hex>`: `t` is the Unix
time of sending, and each `v1` is the hex HMAC-SHA256 of `<t>.<raw body>` under a
signing secret. During a secret rotation the header carries one `v1` per secret,
so accept the request when any of them matches. Verify against the raw body bytes
exactly as received, before parsing the JSON, and reject a timestamp more than five
minutes from your clock. Delivery is at least once: use `dedup_key` and
`event_action` from the body to ignore a repeat.

Python:

```python
import hashlib
import hmac
import time


def verify_watchlamp_signature(header: str, body: bytes, secret: str, tolerance: int = 300) -> bool:
    """Return True when a Watchlamp-Signature header matches the raw request body."""
    timestamp: int | None = None
    signatures: list[str] = []
    for element in header.split(","):
        key, _, value = element.strip().partition("=")
        if key == "t" and value.isdigit():
            timestamp = int(value)
        elif key == "v1":
            signatures.append(value)
    if timestamp is None or not signatures or abs(time.time() - timestamp) > tolerance:
        return False
    expected = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(expected, signature) for signature in signatures)
```

TypeScript (Node):

```ts
import { createHmac, timingSafeEqual } from "node:crypto";

/** Return true when a Watchlamp-Signature header matches the raw request body. */
export function verifyWatchlampSignature(header: string, body: Buffer, secret: string, toleranceSeconds = 300): boolean {
  let timestamp: number | undefined;
  const signatures: string[] = [];
  for (const element of header.split(",")) {
    const [key, value = ""] = element.trim().split("=", 2);
    if (key === "t" && /^\d+$/.test(value)) timestamp = Number(value);
    else if (key === "v1") signatures.push(value);
  }
  if (timestamp === undefined || signatures.length === 0) return false;
  if (Math.abs(Date.now() / 1000 - timestamp) > toleranceSeconds) return false;
  const expected = createHmac("sha256", secret).update(`${timestamp}.`).update(body).digest();
  return signatures.some((signature) => {
    const candidate = Buffer.from(signature, "hex");
    return candidate.length === expected.length && timingSafeEqual(candidate, expected);
  });
}
```
