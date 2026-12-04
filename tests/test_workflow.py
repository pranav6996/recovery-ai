from datetime import timedelta
from uuid import uuid4

import pytest
from django.utils import timezone
from pydantic import ValidationError

from recovery import agent, gateway, workflow as w
from recovery.models import Decision, Receipt
from recovery.schema import Action, ApprovalHook, Failure, PaymentEvent, Proposal

pytestmark = pytest.mark.django_db


def test_end_to_end_approval_webhook_and_settlement(open_case, event, monkeypatch):
    deliveries = []
    monkeypatch.setattr(gateway, "deliver", lambda c, d: deliveries.append(d.id))
    case = open_case()
    assert case.state == "pending_approval" and not deliveries
    decision = case.decisions.get()
    hook = ApprovalHook(
        event_id=uuid4(), decision_id=decision.id, decision="approve", reviewer_ref="alice"
    )
    assert w.apply_approval(hook).state == "awaiting_event"
    assert w.apply_approval(hook).retry_count == 1
    assert deliveries == [decision.id]
    case = event(case, "payment.succeeded", decision_id=decision.id)
    assert case.state == "recovered" and case.decisions.get().status == "settled"
    assert case.events.filter(kind="review.approve", actor="hook/alice").exists()


def test_retry_failure_replans_until_limit(open_case, event):
    case = open_case()
    for expected in (1, 2, 3):
        d = case.decisions.first()
        assert d.status == "pending" and d.action == Action.RETRY
        case = w.progress(w.review(d.id, "approve", "operator"))
        assert case.retry_count == expected
        case = event(case, "payment.failed", decision_id=d.id, failure_reason=Failure.TRANSIENT)
    assert case.state == "manual_review"
    assert case.decisions.filter(status="failed").count() == 3


def test_rejection_stays_stopped_until_new_information(open_case, event):
    case = open_case()
    d = case.decisions.get()
    case = w.progress(w.review(d.id, "reject", "alice"))
    assert case.state == "manual_review" and case.retry_count == 0
    with pytest.raises(w.Conflict):
        w.review(d.id, "approve", "bob")
    w.recover_pending()
    case = event(case, "customer.promised_payment")
    assert case.state == "awaiting_event" and case.decisions.first().action == Action.WAIT


def test_opt_out_invalidates_approval_and_closes_only_with_review(open_case, event):
    case = open_case()
    old = case.decisions.get()
    case = event(case, "customer.opted_out")
    assert case.opted_out and not case.contact_allowed and not case.retry_authorized
    with pytest.raises(w.Conflict):
        w.review(old.id, "approve", "late")
    assert case.decisions.first().action == Action.CLOSE
    case = w.progress(w.review(case.decisions.first().id, "approve", "alice"))
    assert case.state == "closed" and case.retry_count == 0
    assert event(case, "method.updated").state == "closed"
    assert event(case, "payment.succeeded").state == "recovered"


@pytest.mark.parametrize(
    "reason,state,action",
    [
        (Failure.FUNDS, "awaiting_event", Action.REMIND),
        (Failure.EXPIRED, "pending_approval", Action.UPDATE),
        (Failure.UNKNOWN, "manual_review", Action.ESCALATE),
        (Failure.HARD, "manual_review", Action.ESCALATE),
    ],
)
def test_strategies(open_case, reason, state, action):
    case = open_case(failure_reason=reason)
    assert case.state == state and case.decisions.get().action == action


def test_reminder_then_funds_available(open_case, event):
    case = open_case(failure_reason=Failure.FUNDS)
    assert case.decisions.get().status == "sent"
    assert event(case, "customer.engaged").decisions.first().action == Action.WAIT
    assert event(case, "funds.available").decisions.first().action == Action.RETRY


def test_method_update_replans(open_case, event):
    case = open_case(failure_reason=Failure.EXPIRED)
    w.progress(w.review(case.decisions.get().id, "approve", "alice"))
    case = event(case, "method.updated")
    assert case.decisions.first().action == Action.RETRY and case.state == "pending_approval"


def test_payment_during_review_supersedes_proposal(open_case, event):
    case = open_case()
    d = case.decisions.get()
    event(case, "payment.succeeded")
    with pytest.raises(w.Conflict):
        w.review(d.id, "approve", "alice")
    assert w.progress(case.id).retry_count == 0


def test_intake_idempotency(intake):
    data = intake()
    c, created = w.create_case(data, "intake")
    replay, created_again = w.create_case(data, "intake")
    assert created and not created_again and replay.id == c.id
    with pytest.raises(w.Conflict):
        w.create_case(data.model_copy(update={"currency": "INR"}), "intake")


def test_receipt_replays_mutations_and_gap(open_case):
    c = open_case()
    e = PaymentEvent(case_id=c.id, sequence=1, event_id=uuid4(), type="customer.engaged")
    with pytest.raises(w.Conflict):
        w.apply_payment(e.model_copy(update={"sequence": 2}))
    first = w.apply_payment(e)
    second = w.apply_payment(e)
    assert first.version == second.version
    with pytest.raises(w.Conflict):
        w.apply_payment(e.model_copy(update={"type": "payment.succeeded"}))
    assert Receipt.objects.count() == 1


def test_retry_failure_requires_ownership(open_case, event):
    first, second = open_case(), open_case()
    d = first.decisions.get()
    w.progress(w.review(d.id, "approve", "alice"))
    with pytest.raises(w.Conflict):
        event(second, "payment.failed", decision_id=d.id, failure_reason=Failure.TRANSIENT)
    with pytest.raises(ValidationError):
        event(second, "payment.failed", failure_reason=Failure.TRANSIENT)
    assert w.progress(second.id).sequence == 0


def test_outstanding_retry_waits_for_its_outcome(open_case, event):
    case = open_case()
    w.progress(w.review(case.decisions.get().id, "approve", "alice"))
    case = event(case, "method.updated")
    assert case.state == "awaiting_event" and case.decisions.count() == 1


def test_stale_model_result_never_committed(open_case, event, monkeypatch):
    case = open_case(failure_reason=Failure.HARD)

    def interrupted(facts):
        event(case, "payment.succeeded")
        return agent.local_plan(facts)

    monkeypatch.setattr(agent, "propose", interrupted)
    result = w.manual_action(case.id, "replan", "alice", case.version)
    assert result.state == "recovered" and result.decisions.count() == 1


def test_failed_planner_goes_to_manual_review(open_case, monkeypatch):
    def unavailable(facts):
        raise agent.PlannerError()

    monkeypatch.setattr(agent, "propose", unavailable)
    c = open_case()
    assert c.state == "manual_review" and c.decisions.count() == 0 and c.retry_count == 0


def test_execution_rechecks_authorization(open_case):
    c = open_case()
    d = c.decisions.get()
    w.review(d.id, "approve", "alice")
    c.retry_authorized = False
    c.save(update_fields=["retry_authorized"])
    result = w.progress(c.id)
    assert result.state == "manual_review" and result.retry_count == 0
    assert result.decisions.get().status == "blocked"


def test_recover_after_interruption_before_send(open_case):
    case = open_case()
    d = case.decisions.get()
    w.review(d.id, "approve", "alice")
    w.recover_pending()
    w.recover_pending()
    case.refresh_from_db()
    assert case.retry_count == 1 and case.decisions.get().status == "sent"


def test_ambiguous_delivery_never_repeated(open_case, monkeypatch, event):
    attempts = []

    def timeout(c, d):
        attempts.append(d.id)
        raise TimeoutError

    monkeypatch.setattr(gateway, "deliver", timeout)
    c = open_case()
    d = c.decisions.get()
    c = w.progress(w.review(d.id, "approve", "alice"))
    w.recover_pending()
    assert c.state == "manual_review" and attempts == [d.id]
    with pytest.raises(w.Conflict):
        w.manual_action(c.id, "replan", "operator", c.version)
    assert event(c, "payment.succeeded", decision_id=d.id).state == "recovered"


def test_reconcile_interrupted_contact(open_case):
    c = open_case(failure_reason=Failure.FUNDS)
    d = c.decisions.get()
    Decision.objects.filter(id=d.id).update(
        status="sending", updated_at=timezone.now() - timedelta(minutes=5)
    )
    w.recover_pending()
    assert c.decisions.get().status == "uncertain"
    w.reconcile_contact(d.id, True, "operator")
    assert w.progress(c.id).state == "awaiting_event"


def test_success_callback_can_arrive_before_adapter_returns(open_case, event, monkeypatch):
    monkeypatch.setattr(
        gateway, "deliver", lambda c, d: event(c, "payment.succeeded", decision_id=d.id)
    )
    c = open_case()
    c = w.progress(w.review(c.decisions.get().id, "approve", "alice"))
    assert c.state == "recovered" and c.decisions.get().status == "settled"


def test_duplicate_action_is_blocked_even_if_model_suggests_it(open_case, event, monkeypatch):
    c = open_case(failure_reason=Failure.FUNDS)
    monkeypatch.setattr(
        agent,
        "propose",
        lambda facts: Proposal(action=Action.REMIND, confidence=0.99, evidence=["failure_reason"]),
    )
    c = event(c, "customer.engaged")
    assert c.state == "manual_review" and c.decisions.first().status == "blocked"
    assert c.events.filter(kind="delivery.started").count() == 1
