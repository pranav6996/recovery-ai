from .schema import Action, Failure

MIN_CONFIDENCE = 0.80
MAX_RETRIES = 3
SENSITIVE = {Action.RETRY, Action.UPDATE, Action.CLOSE}
CONTACT = {Action.UPDATE, Action.REMIND}
EXTERNAL = CONTACT | {Action.RETRY}

ACTION_LABELS = {
    Action.RETRY: "Retry payment",
    Action.REMIND: "Send reminder",
    Action.UPDATE: "Request payment update",
    Action.WAIT: "Wait for event",
    Action.ESCALATE: "Escalate to reviewer",
    Action.CLOSE: "Close case",
}
STATE_LABELS = {
    "ready": "Ready to evaluate",
    "pending_approval": "Needs approval",
    "queued": "Queued",
    "awaiting_event": "Awaiting event",
    "manual_review": "Manual review",
    "recovered": "Recovered",
    "closed": "Closed",
}


def block_reason(facts, proposal):
    action = proposal.action
    if facts["opted_out"] and action in EXTERNAL:
        return "Customer opted out of recovery."
    if proposal.confidence < MIN_CONFIDENCE:
        return "Confidence is below the 80% threshold."
    if action == Action.RETRY:
        if not facts["retry_authorized"]:
            return "No payment retry authorization."
        if facts["retry_count"] >= MAX_RETRIES:
            return "The three-retry limit has been reached."
        if facts["failure_reason"] not in {Failure.TRANSIENT, Failure.FUNDS}:
            return "This failure reason does not permit a retry."
    if action in CONTACT and not facts["contact_allowed"]:
        return "Customer contact is not authorized."
    if action in EXTERNAL and any(
        attempt["status"] in {"sending", "uncertain"} for attempt in facts["history"]
    ):
        return "A previous delivery still needs reconciliation."
    for attempt in facts["history"]:
        if attempt["action"] != action or attempt["status"] not in {"sent", "uncertain"}:
            continue
        if action in CONTACT or (action == Action.RETRY and attempt["episode"] == facts["episode"]):
            return "This action has already been issued for this recovery context."
    return ""
