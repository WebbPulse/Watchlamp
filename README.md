# Watchlamp

Multi-tenant uptime monitoring, synthetic checks and public status pages, built
serverless on AWS: Lambda, DynamoDB, EventBridge, S3 and CloudFront.

| Path | What it is |
|---|---|
| `backend/` | FastAPI on Lambda through the Lambda Web Adapter |
| `frontend/dashboard/` | The signed-in dashboard, React and Vite |
| `frontend/status-page/` | The public status page, React and Vite |
| `frontend/brand/` | The Night Shift theme, fonts, icons and status shapes both frontends import |
| `infra/` | Terraform for both environments |

See `CLAUDE.md` for commands, architecture and the delivery pipeline.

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
