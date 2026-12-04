"""Case transitions shared by the recovery desk, API, and webhook handlers."""

import hashlib
import json
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from . import agent, gateway
from .models import Case, Decision, Event, Receipt
from .policy import ACTION_LABELS, SENSITIVE, block_reason
from .schema import Action, Failure, Proposal


class Conflict(Exception):
    """A valid request conflicts with the case's current state."""


def audit(case, kind, detail, actor="system"):
    Event.objects.create(case=case, kind=kind, detail=detail, actor=actor)


def digest(data):
    payload = data.model_dump(mode="json")
    # Older intake records were hashed before transaction history was an input.
    if payload.get("transaction_history") == []:
        payload.pop("transaction_history")
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def facts_for(case):
    return {
        "amount_minor": case.amount_minor,
        "currency": case.currency,
        "failure_reason": case.failure_reason,
        "previous_successes": case.previous_successes,
        "transaction_history": case.transaction_history,
        "retry_count": case.retry_count,
        "retry_authorized": case.retry_authorized,
        "contact_allowed": case.contact_allowed,
        "opted_out": case.opted_out,
        "customer_response": case.customer_response,
        "last_event": case.last_event,
        "episode": case.episode,
        "history": list(
            case.decisions.order_by("created_at").values("action", "status", "episode")
        ),
    }


def progress(case_id):
    plan(case_id)
    dispatch(case_id)
    return Case.objects.get(pk=case_id)


def create_case(data, actor):
    fingerprint = digest(data)
    fields = data.model_dump(mode="json", exclude={"previous_retries"})
    with transaction.atomic():
        case, created = Case.objects.get_or_create(
            payment_ref=data.payment_ref,
            defaults={**fields, "retry_count": data.previous_retries, "intake_digest": fingerprint},
        )
        if created:
            audit(
                case,
                "case.opened",
                f"Failed payment received ({case.failure_reason.replace('_', ' ')}).",
                actor,
            )
        elif case.intake_digest != fingerprint:
            raise Conflict("This payment reference already has a different intake record.")
    return progress(case.id), created


def plan(case_id):
    case = Case.objects.get(pk=case_id)
    if case.state != "ready":
        return
    version = case.version
    facts = facts_for(case)
    try:
        proposal = agent.propose(facts)
    except agent.PlannerError:
        with transaction.atomic():
            if Case.objects.filter(pk=case_id, state="ready", version=version).update(
                state="manual_review", updated_at=timezone.now()
            ):
                audit(
                    case,
                    "planner.unavailable",
                    "Planner unavailable or returned an invalid tool call. Review required.",
                )
        return
    with transaction.atomic():
        case = Case.objects.get(pk=case_id)
        # A payment or opt-out can arrive while Gemini is considering the old facts.
        if case.version != version or case.state != "ready":
            return
        blocked = block_reason(facts_for(case), proposal)
        if blocked:
            status, case.state, reason = "blocked", "manual_review", blocked
        elif proposal.action in SENSITIVE:
            status, case.state, reason = (
                "pending",
                "pending_approval",
                "A reviewer must authorize this action.",
            )
        elif proposal.action == Action.ESCALATE:
            status, case.state, reason = (
                "completed",
                "manual_review",
                "The case needs a human decision.",
            )
        elif proposal.action == Action.WAIT:
            status, case.state, reason = (
                "completed",
                "awaiting_event",
                "Waiting for an external payment or customer event.",
            )
        else:
            status, case.state, reason = "queued", "queued", "Policy checks passed."
        Decision.objects.create(
            case=case,
            version=version,
            episode=case.episode,
            action=proposal.action,
            confidence=proposal.confidence,
            evidence={k: facts[k] for k in proposal.evidence},
            source=settings.AGENT_MODE,
            status=status,
            reason=reason,
        )
        case.save()
        audit(
            case,
            "decision." + status,
            f"{ACTION_LABELS[proposal.action]}. {reason}",
            settings.AGENT_MODE,
        )


def review(decision_id, verdict, actor):
    with transaction.atomic():
        decision = Decision.objects.select_related("case").get(pk=decision_id)
        case = decision.case
        if decision.review == verdict:
            return case.id
        if (
            decision.status != "pending"
            or case.state != "pending_approval"
            or case.version != decision.version
        ):
            raise Conflict("This proposal is no longer awaiting approval.")
        decision.review, decision.reviewer = verdict, actor
        if verdict == "approve":
            decision.status, case.state = "queued", "queued"
            decision.reason = "Reviewer approved the proposed action."
        else:
            decision.status, case.state = "rejected", "manual_review"
            decision.reason = "Reviewer rejected the proposed action."
        decision.save()
        case.save()
        audit(case, "review." + verdict, ACTION_LABELS[decision.action], actor)
    return case.id


def dispatch(case_id):
    with transaction.atomic():
        case = Case.objects.get(pk=case_id)
        if case.state != "queued":
            return
        decision = case.decisions.get(version=case.version, status="queued")
        proposal = Proposal(
            action=decision.action, confidence=decision.confidence, evidence=list(decision.evidence)
        )
        blocked = block_reason(facts_for(case), proposal)
        if decision.action in SENSITIVE and decision.review != "approve":
            blocked = "Human approval is missing."
        if blocked:
            decision.status, case.state, decision.reason = "blocked", "manual_review", blocked
            audit(case, "execution.blocked", blocked)
        elif decision.action == Action.CLOSE:
            decision.status, case.state = "completed", "closed"
            decision.reason = "Reviewer authorized closure."
            audit(
                case,
                "case.closed",
                "Recovery closed with reviewer authorization.",
                decision.reviewer,
            )
        else:
            # Reserve the retry now. Even a timed-out request may have reached the processor.
            decision.status, case.state = "sending", "awaiting_event"
            if decision.action == Action.RETRY:
                case.retry_count += 1
            audit(case, "delivery.started", ACTION_LABELS[decision.action], settings.GATEWAY_MODE)
        decision.save()
        case.save()
    if decision.status != "sending":
        return
    try:
        gateway.deliver(case, decision)
    except (OSError, ValueError):
        finish_delivery(decision.id, accepted=False)
    else:
        finish_delivery(decision.id, accepted=True)


@transaction.atomic
def finish_delivery(decision_id, accepted):
    decision = Decision.objects.select_related("case").get(pk=decision_id)
    if decision.status != "sending":
        return  # A definitive provider callback may have arrived during the request.
    case = decision.case
    decision.status = "sent" if accepted else "uncertain"
    decision.reason = (
        "Accepted by the delivery adapter. Awaiting outcome."
        if accepted
        else "Delivery outcome unknown. Reconcile with the provider before any further action."
    )
    decision.save()
    audit(case, "delivery." + decision.status, decision.reason, settings.GATEWAY_MODE)
    if not accepted and case.version == decision.version and case.state == "awaiting_event":
        case.state = "manual_review"
        case.save()


def recover_pending():
    # Reconcile interrupted HTTP calls conservatively. Never repeat a claimed attempt.
    stale = timezone.now() - timedelta(minutes=2)
    for decision_id in Decision.objects.filter(status="sending", updated_at__lt=stale).values_list(
        "id", flat=True
    ):
        finish_delivery(decision_id, accepted=False)
    for case_id in list(
        Case.objects.filter(state__in=["ready", "queued"]).values_list("id", flat=True)
    ):
        progress(case_id)


def check_receipt(source, data):
    existing = Receipt.objects.filter(source=source, event_id=data.event_id).first()
    if existing and existing.digest != digest(data):
        raise Conflict("Event ID was already used with a different payload.")
    return existing


def record_receipt(source, data, case_id):
    Receipt.objects.create(
        source=source, event_id=data.event_id, digest=digest(data), case_id=case_id
    )


def apply_approval(data):
    with transaction.atomic():
        receipt = check_receipt("approval", data)
        if receipt:
            case_id = receipt.case_id
        else:
            case_id = review(data.decision_id, data.decision, "hook/" + data.reviewer_ref)
            record_receipt("approval", data, case_id)
    return progress(case_id)


def apply_payment(data, actor="payment webhook"):
    with transaction.atomic():
        receipt = check_receipt("payment", data)
        if receipt:
            case_id = receipt.case_id
        else:
            case = Case.objects.get(pk=data.case_id)
            if data.sequence != case.sequence + 1:
                raise Conflict(f"Expected payment event sequence {case.sequence + 1}.")
            advance(case, data, actor)
            record_receipt("payment", data, case.id)
            case_id = case.id
    return progress(case_id)


def advance(case, event, actor):
    outstanding = case.decisions.filter(
        action=Action.RETRY, status__in=["sending", "sent", "uncertain"]
    )
    attempt = None
    if event.decision_id:
        attempt = outstanding.filter(id=event.decision_id).first()
        if not attempt:
            raise Conflict("Outcome must reference an outstanding retry on this case.")
    case.sequence = event.sequence
    case.last_event = event.type
    detail = event.type.replace(".", " ").replace("_", " ").capitalize()
    if event.failure_reason:
        detail += f" ({event.failure_reason.value.replace('_', ' ')})"
    if event.decision_id:
        detail += f" · decision {event.decision_id}"
    audit(case, event.type, detail, actor)
    next_state = "ready"
    if event.type == "payment.succeeded":
        outstanding.update(status="settled", reason="Payment confirmed by a payment event.")
        next_state = "recovered"
    elif event.type == "customer.opted_out":
        case.opted_out = True
        case.contact_allowed = case.retry_authorized = False
    elif event.type == "payment.failed":
        attempt.status = "failed"
        attempt.reason = "Payment provider confirmed the retry failed."
        attempt.save()
        case.failure_reason = event.failure_reason
        case.episode += 1
    elif event.type == "method.updated":
        case.failure_reason = Failure.TRANSIENT
        case.episode += 1
        case.customer_response = "engaged"
    elif event.type.startswith("customer."):
        case.customer_response = event.type.removeprefix("customer.")
    elif event.type == "funds.available":
        case.customer_response = "engaged"
    terminal = case.state in {"recovered", "closed"} and event.type != "payment.succeeded"
    in_flight = outstanding.exists() and event.type not in {
        "payment.succeeded",
        "customer.opted_out",
    }
    if not terminal and not in_flight:
        case.decisions.filter(status__in=["pending", "queued"]).update(
            status="superseded", reason="An external event superseded this proposal."
        )
        case.version += 1
        case.state = next_state
    case.save()


def manual_action(case_id, operation, actor, expected_version):
    with transaction.atomic():
        case = Case.objects.get(pk=case_id)
        if case.state != "manual_review" or case.version != expected_version:
            raise Conflict("This review is no longer current.")
        if (
            operation == "replan"
            and case.decisions.filter(status__in=["uncertain", "sending"]).exists()
        ):
            raise Conflict("Reconcile the outstanding delivery first.")
        case.version += 1
        case.state = "closed" if operation == "close" else "ready"
        case.save()
        audit(
            case,
            "human." + operation,
            (
                "Reviewer closed the case."
                if operation == "close"
                else "Reviewer requested a fresh evaluation."
            ),
            actor,
        )
    return progress(case_id)


@transaction.atomic
def reconcile_contact(decision_id, accepted, actor):
    """A reviewer records the relay's confirmed result for an ambiguous message."""
    decision = Decision.objects.select_related("case").get(pk=decision_id)
    if decision.status != "uncertain" or decision.action not in (Action.REMIND, Action.UPDATE):
        raise Conflict("Only an uncertain customer message can be reconciled here.")
    case = decision.case
    decision.status = "sent" if accepted else "undelivered"
    decision.reason = "Reviewer verified the message was " + (
        "accepted." if accepted else "not delivered."
    )
    decision.save()
    if case.state == "manual_review" and accepted and case.version == decision.version:
        case.state = "awaiting_event"
        case.save()
    audit(case, "delivery.reconciled", decision.reason, actor)
    return case.id
