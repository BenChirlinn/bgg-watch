# bgg-watch

A small polling service that checks a BoardGameGeek user collection flag (default: `wishlist`) against a GeekList and alerts when new overlaps appear.

## What it does

- Reads your BGG collection using the XML API2 collection endpoint.
- Reads the target GeekList using the legacy XML geeklist endpoint.
- Compares by BGG object ID first, then normalized title as a fallback.
- Stores seen matches in a local JSON state file so you only get alerted on newly discovered overlaps.

## Why the implementation looks like this

BGG's current docs say:
- collection data is available from the XML API2 `/xmlapi2/collection` endpoint, and queued requests may return `202` until ready. The docs also expose filters including `wishlist=1` and `wanttoplay=1`. citeturn974868view0turn974868view2
- GeekList retrieval is still on the older XML endpoint `/xmlapi/geeklist/<listid>`, and that endpoint returns the whole GeekList in one call. citeturn974868view1turn974868view3
- BGG advises about throttling and says around a 5 second wait between requests is typically enough. citeturn354443view0turn354443view1
- BGG now requires registered applications and bearer tokens for nearly all XML API usage, with a limited exception for downloading your own collection while logged in. citeturn354443view2turn513080view0turn513080view2

## Configure

Copy `.env.example` to `.env` and fill in values.

Required:
- `BGG_USERNAME`
- `BGG_GEEKLIST_ID`

Usually set:
- `BGG_COLLECTION_FILTER=wishlist`
  - change to `wanttoplay` if you want to watch your Want to Play list instead

Optional but recommended:
- `BGG_BEARER_TOKEN`
  - create one in your BGG applications page after your app is approved

Alerting options:
- `ALERT_WEBHOOK_URL` for a generic webhook destination
- `NTFY_TOPIC` for ntfy push notifications

## Run locally

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export $(grep -v '^#' .env | xargs)
python bgg_watch.py
```

## Run with Docker

```bash
docker build -t bgg-watch .
docker run --rm --env-file .env -v "$PWD/.state:/app/.state" bgg-watch
```

## Run on a schedule with cron

This runs every 30 minutes and persists state locally:

```cron
*/30 * * * * cd /path/to/bgg-watch && /path/to/bgg-watch/.venv/bin/python /path/to/bgg-watch/bgg_watch.py >> /path/to/bgg-watch/bgg-watch.log 2>&1
```

## Notes you should care about

- This is a polling script, not a webhook-based integration. BGG does not expose a push subscription mechanism in the docs I found. That means the latency is whatever polling interval you choose.
- If you deploy it server-side, keep the token server-side. BGG explicitly recommends server-side requests when possible. citeturn513080view0turn513080view1
- The generic webhook payload is intentionally simple and works with many endpoints, but not every webhook provider uses the same JSON schema. Discord usually accepts `content`; Slack incoming webhooks usually want `text`. This script sends both.
- For GitHub Actions, duplicate suppression is awkward because state persistence is not durable by default. Local cron, a VPS, or a tiny container host is the cleaner option.
