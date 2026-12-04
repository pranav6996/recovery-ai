"""Fixed-destination adapter. A relay acknowledgment means accepted for delivery."""

import json
from http.client import HTTPException
from urllib.request import HTTPRedirectHandler, Request, build_opener

from django.conf import settings


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def deliver(case, decision):
    if settings.GATEWAY_MODE == "sandbox":
        return
    body = {
        "case_id": str(case.id),
        "decision_id": str(decision.id),
        "action": decision.action,
        "payment_ref": case.payment_ref,
        "amount_minor": case.amount_minor,
        "currency": case.currency,
    }
    request = Request(
        settings.GATEWAY_URL,
        data=json.dumps(body).encode(),
        headers={
            "Content-Type": "application/json",
            "Idempotency-Key": str(decision.id),
            "Authorization": f"Bearer {settings.GATEWAY_TOKEN}",
        },
    )
    try:
        with build_opener(NoRedirect()).open(request, timeout=12) as response:
            if response.status not in (200, 201, 202, 204):
                raise OSError("Unexpected delivery acknowledgment")
    except HTTPException as error:
        raise OSError("Incomplete delivery acknowledgment") from error
