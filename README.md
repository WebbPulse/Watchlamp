# Watchlamp

Multi-tenant uptime monitoring, synthetic checks and public status pages, built
serverless on AWS: Lambda, DynamoDB, EventBridge, S3 and CloudFront.

| Path | What it is |
|---|---|
| `backend/` | FastAPI on Lambda through the Lambda Web Adapter |
| `frontend/dashboard/` | The signed-in dashboard, React and Vite |
| `frontend/status-page/` | The public status page, React and Vite |
| `infra/` | Terraform for both environments |

See `CLAUDE.md` for commands, architecture and the delivery pipeline.
