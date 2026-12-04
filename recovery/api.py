import hashlib
import hmac
import time
from functools import wraps

from django.conf import settings
from django.core.exceptions import RequestDataTooBig
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from pydantic import ValidationError

from . import workflow
from .models import Case, Decision
from .schema import ApprovalHook, Intake, PaymentEvent, Review


def summary(case):
    return {
        "id": str(case.id),
        "payment_ref": case.payment_ref,
        "state": case.state,
        "amount_minor": case.amount_minor,
        "currency": case.currency,
        "retry_count": case.retry_count,
        "sequence": case.sequence,
        "version": case.version,
        "opted_out": case.opted_out,
        "failure_reason": case.failure_reason,
        "agent": settings.AGENT_MODE,
        "gateway": settings.GATEWAY_MODE,
    }


def representation(case):
    return {
        **summary(case),
        "transaction_history": case.transaction_history,
        "decisions": list(
            case.decisions.values(
                "id",
                "action",
                "confidence",
                "evidence",
                "source",
                "status",
                "reason",
                "review",
                "reviewer",
            )
        ),
        "events": list(case.events.values("kind", "detail", "actor", "created_at")),
    }


def authorized(request, role):
    header = request.headers.get("Authorization", "")
    secrets = [settings.REVIEW_TOKEN] if role == "review" else [settings.INTAKE_TOKEN]
    if role == "read":
        secrets.append(settings.REVIEW_TOKEN)
    return any(
        secret and hmac.compare_digest(header.encode(), f"Bearer {secret}".encode())
        for secret in secrets
    )


def signed(request, secret):
    stamp = request.headers.get("X-RecoverAI-Timestamp", "")
    signature = request.headers.get("X-RecoverAI-Signature", "")
    if not secret or not (stamp.isascii() and stamp.isdigit() and len(stamp) <= 12):
        return False
    if abs(time.time() - int(stamp)) > 300:
        return False
    expected = hmac.new(
        secret.encode(), stamp.encode() + b"." + request.body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected.encode(), signature.encode())


def endpoint(methods, role):
    def decorate(view):
        @csrf_exempt  # JSON integrations authenticate only by bearer token or per-channel HMAC.
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if request.method not in methods:
                result = JsonResponse({"error": "Method not allowed."}, status=405)
                result["Allow"] = ", ".join(methods)
                return result
            try:
                if role in {"payment_hook", "approval_hook"}:
                    secret = (
                        settings.PAYMENT_SECRET
                        if role == "payment_hook"
                        else settings.APPROVAL_SECRET
                    )
                    permitted = signed(request, secret)
                else:
                    permitted = authorized(request, role)
                if not permitted:
                    return JsonResponse({"error": "Invalid credentials."}, status=401)
                if request.method == "POST" and request.content_type != "application/json":
                    return JsonResponse({"error": "Use application/json."}, status=415)
                return view(request, *args, **kwargs)
            except RequestDataTooBig:
                return JsonResponse({"error": "Payload exceeds 64 KiB."}, status=413)
            except ValidationError as exc:
                fields = [".".join(map(str, e["loc"])) for e in exc.errors() if e["loc"]]
                return JsonResponse({"error": "Invalid payload.", "fields": fields}, status=400)
            except (Case.DoesNotExist, Decision.DoesNotExist):
                return JsonResponse({"error": "Record not found."}, status=404)
            except workflow.Conflict as exc:
                return JsonResponse({"error": str(exc)}, status=409)

        return wrapped

    return decorate


@endpoint(["GET", "POST"], "read")
def cases(request):
    if request.method == "POST":
        if not authorized(request, "intake"):
            return JsonResponse({"error": "Intake credential required."}, status=403)
        case, created = workflow.create_case(Intake.model_validate_json(request.body), "intake API")
        return JsonResponse(representation(case), status=201 if created else 200)
    try:
        offset = int(request.GET.get("offset", "0"))
        if not 0 <= offset <= 2**31:
            raise ValueError
    except ValueError:
        return JsonResponse({"error": "Invalid offset."}, status=400)
    rows = Case.objects.all()
    return JsonResponse(
        {"total": rows.count(), "cases": [summary(c) for c in rows[offset : offset + 50]]}
    )


@endpoint(["GET"], "read")
def detail(request, case_id):
    return JsonResponse(representation(Case.objects.get(pk=case_id)))


@endpoint(["POST"], "review")
def decide(request, decision_id):
    data = Review.model_validate_json(request.body)
    case_id = workflow.review(decision_id, data.decision, "review API")
    return JsonResponse(representation(workflow.progress(case_id)))


@endpoint(["POST"], "payment_hook")
def payment_hook(request):
    return JsonResponse(
        representation(workflow.apply_payment(PaymentEvent.model_validate_json(request.body)))
    )


@endpoint(["POST"], "approval_hook")
def approval_hook(request):
    return JsonResponse(
        representation(workflow.apply_approval(ApprovalHook.model_validate_json(request.body)))
    )
