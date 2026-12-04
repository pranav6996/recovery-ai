# Connecting RecoverAI

Run the regular service for integrations. Set environment variables in the same shell as the server and worker. The demo command always selects the isolated local sandbox.

```sh
export RECOVERAI_AGENT=gemini
export GEMINI_API_KEY='your-api-key'
export GEMINI_MODEL='gemini-flash-latest'
.venv/bin/python manage.py migrate
.venv/bin/python manage.py createsuperuser
.venv/bin/python manage.py runserver --insecure 127.0.0.1:8000
```

This runs Gemini with simulated payment delivery. For a key-free integration test, use `RECOVERAI_AGENT=local`. Local planner confidence values are fixed demonstration values. Gemini confidence is model-reported.

| Environment variable | Purpose |
|---|---|
| `RECOVERAI_INTAKE_TOKEN` | Bearer credential for case intake and reading |
| `RECOVERAI_REVIEW_TOKEN` | Separate bearer credential for an authorized reviewer client |
| `RECOVERAI_PAYMENT_SECRET` | HMAC secret for the payment event producer |
| `RECOVERAI_APPROVAL_SECRET` | Separate HMAC secret for the trusted human-approval service |
| `RECOVERAI_GATEWAY` | `sandbox` by default. Set to `relay` to enable HTTPS delivery |
| `RECOVERAI_GATEWAY_URL`, `RECOVERAI_GATEWAY_TOKEN` | Merchant-operated HTTPS relay and its bearer credential |
| `RECOVERAI_DATA_DIR` | Private storage location. Defaults to `var/sandbox/` or `var/relay/` |
| `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS`, `RECOVERAI_HTTPS` | Deployment signing key, comma-separated hostnames, and secure cookies when set to `1` |

Generate each integration secret independently with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Unconfigured integration credentials disable the corresponding endpoints. Keep the review credential with the human approval client and record individual reviewers through the signed approval endpoint or staff UI.

### Relay contract

The app sends one HTTPS POST to your configured relay with `Authorization: Bearer <gateway-token>` and `Idempotency-Key: <decision-uuid>`. The body contains `case_id`, `decision_id`, `action`, `payment_ref`, `amount_minor`, and `currency`. The relay maps the opaque payment reference to your processor or messaging system, verifies current authorization for the payment, and deduplicates by decision UUID. It accepts the action with HTTP 200, 201, 202, or 204. A later signed payment webhook supplies the financial outcome. You supply this vendor-specific relay and the external credentials for live use.

Each dispatch is claimed in SQLite before network I/O. A timeout or an interrupted transmission reserves the attempted retry and records an uncertain outcome. Reconcile a retry with a signed success or failure event referencing that decision. For uncertain messages, a staff reviewer can record a provider-confirmed accepted or undelivered result on the case screen. Human opt-out received after a request has been handed to the relay blocks later actions.

Requests normally progress synchronously. For restart recovery, run the following in a second process with the same settings. It resumes committed work and flags dispatches interrupted for over two minutes. Omit `--watch` for a single pass.

```sh
.venv/bin/python manage.py process_cases --watch
```

For a hosted deployment, serve `config.wsgi:application` behind HTTPS, run `manage.py collectstatic`, serve the collected static files, and keep both processes on the same persistent SQLite volume. The development server and its `--insecure` static-file option are for local use. The app is a single-team service. Anyone with staff access can review all cases.

## REST API

| Method | Path | Result |
|---|---|---|
| POST | `/api/cases/` | Validate, persist, and evaluate a failed payment |
| GET | `/api/cases/?offset=0` | List up to 50 cases, newest changes first |
| GET | `/api/cases/<case_uuid>/` | Retrieve current state, decisions, evidence, and timeline |
| POST | `/api/decisions/<decision_uuid>/review/` | Apply a human decision with the review token |
| POST | `/webhooks/approval/` | Resume a pending proposal from a signed human approval |
| POST | `/webhooks/payment/` | Apply a signed payment or customer event |

Send JSON for POST requests. Repeating identical intake for the same payment reference returns its current case with HTTP 200. New cases return 201. Conflicting intake, stale reviews, and sequence conflicts return 409. Invalid fields return 400.

```sh
curl -sS http://127.0.0.1:8000/api/cases/ \
  -H "Authorization: Bearer $RECOVERAI_INTAKE_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"payment_ref":"INV-1042","amount_minor":4900,"currency":"USD","failure_reason":"temporary_decline","retry_authorized":true,"contact_allowed":false,"previous_successes":4,"previous_retries":0,"customer_response":"none"}'
```

Use a unique opaque payment reference and a positive integer amount in currency minor units. Accepted failures are `temporary_decline`, `insufficient_funds`, `expired_method`, `permanent_decline`, and `unknown`. Customer response can be `none`, `engaged`, or `promised_payment`. The optional boolean `opted_out` defaults to false. Retry authorization and contact permission both default to false.

The optional `transaction_history` array accepts up to 20 prior payments. Each entry includes `days_before_case`, `amount_minor`, `currency`, and an `outcome` of `succeeded` or `failed`. These structured records are available to Gemini and the reviewer.

The review API accepts `{"decision":"approve"}` or `{"decision":"reject"}`. The response includes the case state after resumption.

### Webhook delivery

Sign the exact UTF-8 body bytes with HMAC-SHA256 over `unix_timestamp + "." + raw_body`. Send the lowercase hex digest in `X-RecoverAI-Signature` and the timestamp in `X-RecoverAI-Timestamp`. Each channel uses its own secret and accepts signatures within five minutes of server time. Retry a delivery with the same event UUID and semantic payload and a fresh signature. Reusing an event UUID with changed data returns a conflict.

A payment producer assigns a **per-case sequence starting at 1**. Send events in sequence. On a gap, deliver the missing event before retrying the later one. A failed retry requires its decision UUID and failure reason. An independently confirmed successful payment may omit the decision UUID. Other accepted types are `method.updated`, `funds.available`, `customer.engaged`, `customer.promised_payment`, and `customer.opted_out`.

```json
{"event_id":"d3d03977-375c-4d5d-b09a-e41143eebef9","case_id":"50aba53a-db8a-4f15-b638-0a825070c608","sequence":1,"type":"payment.succeeded"}
```

An approval producer authenticates the reviewer and sends their stable reference together with the proposal being decided. Substitute IDs returned by the API.

```json
{"event_id":"249ae11f-ebe7-4989-8a3f-f2e2c5d2a5bb","decision_id":"b507defa-3552-4dfc-815d-202cab8d5882","decision":"approve","reviewer_ref":"operator-07"}
```

An example sender using only Python's standard library:

```python
import hashlib
import hmac
import json
import os
import time
import urllib.request
from uuid import uuid4

payload = {"event_id": str(uuid4()), "case_id": os.environ["CASE_ID"],
           "sequence": 1, "type": "payment.succeeded"}
raw = json.dumps(payload).encode()
stamp = str(int(time.time()))
signature = hmac.new(os.environ["RECOVERAI_PAYMENT_SECRET"].encode(),
                     stamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
request = urllib.request.Request("http://127.0.0.1:8000/webhooks/payment/", data=raw,
                                 headers={"Content-Type": "application/json",
                                          "X-RecoverAI-Timestamp": stamp,
                                          "X-RecoverAI-Signature": signature})
with urllib.request.urlopen(request, timeout=30) as response:
    print(json.load(response)["state"])
```
