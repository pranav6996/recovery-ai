import hashlib
import hmac
import json
import time
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from recovery.models import Case
from recovery.schema import Failure

pytestmark = pytest.mark.django_db


@pytest.fixture
def creds(settings):
    settings.INTAKE_TOKEN = "intake-secret"
    settings.REVIEW_TOKEN = "review-secret"
    settings.PAYMENT_SECRET = "payment-only"
    settings.APPROVAL_SECRET = "approval-only"
    return settings


def post(client, path, body, token):
    return client.post(
        path, data=body, content_type="application/json", HTTP_AUTHORIZATION="Bearer " + token
    )


def hook(client, channel, body, key, age=0):
    raw = json.dumps(body).encode()
    timestamp = str(int(time.time()) - age)
    sig = hmac.new(key.encode(), timestamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
    return client.post(
        f"/webhooks/{channel}/",
        data=raw,
        content_type="application/json",
        HTTP_X_RECOVERAI_TIMESTAMP=timestamp,
        HTTP_X_RECOVERAI_SIGNATURE=sig,
    )


def test_api_roles_and_idempotency(client, intake, creds):
    url = "/api/cases/"
    data = intake().model_dump(mode="json")
    assert client.get(url).status_code == 401
    assert post(client, url, data, creds.REVIEW_TOKEN).status_code == 403
    created = post(client, url, data, creds.INTAKE_TOKEN)
    assert created.status_code == 201
    case = created.json()
    assert post(client, url, data, creds.INTAKE_TOKEN).status_code == 200
    assert case["state"] == "pending_approval" and len(case["events"]) == 2
    path = "/api/decisions/" + case["decisions"][0]["id"] + "/review/"
    assert post(client, path, {"decision": "approve"}, creds.INTAKE_TOKEN).status_code == 401
    assert (
        post(client, path, {"decision": "approve"}, creds.REVIEW_TOKEN).json()["state"]
        == "awaiting_event"
    )
    assert (
        client.get(url + case["id"] + "/", HTTP_AUTHORIZATION="Bearer review-secret").status_code
        == 200
    )
    assert client.get(url, HTTP_AUTHORIZATION="Bearer intake-secret").json()["total"] == 1
    assert (
        client.get(url + "?offset=-1", HTTP_AUTHORIZATION="Bearer intake-secret").status_code == 400
    )
    assert post(client, url, {**data, "amount_minor": 9}, creds.INTAKE_TOKEN).status_code == 409


def test_json_errors_and_methods(client, creds):
    assert (
        post(
            client, "/api/cases/", {"email": "private@example.test"}, creds.INTAKE_TOKEN
        ).status_code
        == 400
    )
    assert (
        client.post("/api/cases/", {"id": 1}, HTTP_AUTHORIZATION="Bearer intake-secret").status_code
        == 415
    )
    assert client.delete("/api/cases/").status_code == 405
    assert (
        client.get(f"/api/cases/{uuid4()}/", HTTP_AUTHORIZATION="Bearer intake-secret").status_code
        == 404
    )


def test_signed_webhooks_identity_replay_and_separation(client, open_case, creds):
    c = open_case()
    review = {
        "event_id": str(uuid4()),
        "decision_id": str(c.decisions.get().id),
        "decision": "approve",
        "reviewer_ref": "reviewer-07",
    }
    assert hook(client, "approval", review, creds.PAYMENT_SECRET).status_code == 401
    assert hook(client, "approval", review, creds.APPROVAL_SECRET, age=310).status_code == 401
    assert hook(client, "approval", review, creds.APPROVAL_SECRET).json()["retry_count"] == 1
    assert hook(client, "approval", review, creds.APPROVAL_SECRET).json()["retry_count"] == 1
    assert (
        hook(
            client, "approval", {**review, "decision": "reject"}, creds.APPROVAL_SECRET
        ).status_code
        == 409
    )
    event = {
        "event_id": str(uuid4()),
        "case_id": str(c.id),
        "sequence": 1,
        "type": "payment.succeeded",
    }
    assert hook(client, "payment", event, creds.APPROVAL_SECRET).status_code == 401
    result = hook(client, "payment", event, creds.PAYMENT_SECRET)
    assert result.json()["state"] == "recovered"
    assert (
        hook(client, "payment", event, creds.PAYMENT_SECRET).json()["version"]
        == result.json()["version"]
    )


def test_frontend_session_csrf_and_workflow(open_case):
    client = Client(enforce_csrf_checks=True)
    c = open_case()
    assert client.get("/").status_code == 302
    user = get_user_model().objects.create_user("reviewer", is_staff=True)
    client.force_login(user)
    detail = client.get(reverse("case", args=[c.id]))
    assert detail.status_code == 200 and b"Approve action" in detail.content
    target = reverse("review", args=[c.decisions.get().id])
    assert client.post(target, {"decision": "approve"}).status_code == 403
    token = client.cookies["csrftoken"].value
    assert (
        client.post(target, {"decision": "approve", "csrfmiddlewaretoken": token}).status_code
        == 302
    )
    assert (
        client.post(
            reverse("simulate", args=[c.id]),
            {"event": "payment.succeeded", "sequence": 1, "csrfmiddlewaretoken": token},
        ).status_code
        == 302
    )
    assert b"Recovered" in client.get(reverse("case", args=[c.id])).content
    desk = client.get("/?state=recovered&q=" + c.payment_ref)
    assert desk.status_code == 200 and c.payment_ref.encode() in desk.content


def test_ui_create_and_filter(client, intake, settings):
    u = get_user_model().objects.create_user("operator", is_staff=True)
    client.force_login(u)
    data = intake(failure_reason=Failure.UNKNOWN).model_dump(mode="json")
    data.pop("opted_out")
    res = client.post(reverse("new_case"), data, follow=True)
    assert res.status_code == 200 and b"Escalate to reviewer" in res.content
    c = Case.objects.get()
    assert b"No cases match" in client.get("/?q=no_such_reference").content
    assert (
        client.post(
            reverse("manual", args=[c.id]), {"operation": "close", "version": c.version}
        ).status_code
        == 302
    )
    c.refresh_from_db()
    assert c.state == "closed"
    settings.GATEWAY_MODE = "relay"
    assert (
        client.post(
            reverse("simulate", args=[c.id]), {"event": "payment.succeeded", "sequence": 1}
        ).status_code
        == 404
    )


def test_nonstaff_cannot_review(client, open_case):
    c = open_case()
    client.force_login(get_user_model().objects.create_user("reader"))
    assert (
        client.post(
            reverse("review", args=[c.decisions.get().id]), {"decision": "approve"}
        ).status_code
        == 302
    )
    c.refresh_from_db()
    assert c.state == "pending_approval"
