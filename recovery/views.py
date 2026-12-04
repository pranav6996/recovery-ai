from uuid import uuid4

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import user_passes_test
from django.core.paginator import Paginator
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST
from pydantic import ValidationError

from . import workflow
from .forms import CaseForm
from .models import Case, Decision, Event
from .policy import STATE_LABELS
from .schema import Action, Failure, Intake, PaymentEvent

staff = user_passes_test(lambda u: u.is_authenticated and u.is_active and u.is_staff)


def page(request, template, **context):
    return render(
        request,
        "recovery/" + template,
        {**context, "gateway": settings.GATEWAY_MODE, "planner": settings.AGENT_MODE},
    )


@staff
@require_GET
def desk(request):
    state = request.GET.get("state", "")
    search = request.GET.get("q", "").strip()[:96]
    cases = Case.objects.all()
    counts = {
        x["state"]: x["total"] for x in cases.values("state").order_by().annotate(total=Count("id"))
    }
    if state in STATE_LABELS:
        cases = cases.filter(state=state)
    else:
        state = ""
    if search:
        cases = cases.filter(payment_ref__icontains=search)
    pager = Paginator(cases, 12).get_page(request.GET.get("page"))
    cards = [
        ("Total cases", sum(counts.values()), "", "all"),
        ("Needs approval", counts.get("pending_approval", 0), "pending_approval", "approval"),
        ("Awaiting event", counts.get("awaiting_event", 0), "awaiting_event", "event"),
        ("Recovered", counts.get("recovered", 0), "recovered", "recovered"),
    ]
    return page(
        request,
        "desk.html",
        cases=pager,
        cards=cards,
        states=STATE_LABELS.items(),
        state=state,
        q=search,
        recent=Event.objects.select_related("case")[:5],
    )


@staff
def new_case(request):
    form = CaseForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            case, _ = workflow.create_case(
                Intake.model_validate(form.cleaned_data), request.user.get_username()
            )
            return redirect("case", case.id)
        except (workflow.Conflict, ValidationError) as exc:
            form.add_error(
                None, str(exc) if isinstance(exc, workflow.Conflict) else "Check the case details."
            )
    return page(request, "form.html", form=form)


@staff
@require_GET
def case_view(request, case_id):
    case = get_object_or_404(Case, pk=case_id)
    decisions = case.decisions.all()
    return page(
        request,
        "case.html",
        case=case,
        latest=decisions.first(),
        decisions=decisions,
        timeline=case.events.all(),
        attempt=decisions.filter(
            action=Action.RETRY, status__in=["sent", "sending", "uncertain"]
        ).first(),
    )


@staff
@require_POST
def review_view(request, decision_id):
    decision = get_object_or_404(Decision, pk=decision_id)
    verdict = request.POST.get("decision")
    if verdict in {"approve", "reject"}:
        try:
            workflow.progress(workflow.review(decision.id, verdict, request.user.get_username()))
        except workflow.Conflict as exc:
            messages.error(request, str(exc))
    return redirect("case", decision.case_id)


@staff
@require_POST
def manual_view(request, case_id):
    case = get_object_or_404(Case, pk=case_id)
    operation = request.POST.get("operation")
    if operation in {"close", "replan"}:
        try:
            workflow.manual_action(
                case.id,
                operation,
                request.user.get_username(),
                int(request.POST.get("version", -1)),
            )
        except (workflow.Conflict, ValueError) as exc:
            messages.error(request, str(exc))
    return redirect("case", case.id)


@staff
@require_POST
def simulate(request, case_id):
    case = get_object_or_404(Case, pk=case_id)
    if settings.GATEWAY_MODE != "sandbox":
        from django.http import Http404

        raise Http404
    kind = request.POST.get("event")
    try:
        data = {
            "event_id": uuid4(),
            "case_id": case.id,
            "sequence": int(request.POST.get("sequence", 0)),
            "type": kind,
        }
        if kind == "payment.failed":
            data.update(decision_id=request.POST.get("attempt"), failure_reason=Failure.TRANSIENT)
        workflow.apply_payment(PaymentEvent(**data), "sandbox/" + request.user.get_username())
    except (ValidationError, ValueError, workflow.Conflict):
        messages.error(request, "This event could not be applied. Check the current case state.")
    return redirect("case", case.id)


@staff
@require_POST
def reconcile(request, decision_id):
    decision = get_object_or_404(Decision, pk=decision_id)
    outcome = request.POST.get("outcome")
    if outcome in {"accepted", "undelivered"}:
        try:
            workflow.reconcile_contact(
                decision_id, outcome == "accepted", request.user.get_username()
            )
        except workflow.Conflict as exc:
            messages.error(request, str(exc))
    return redirect("case", decision.case_id)
