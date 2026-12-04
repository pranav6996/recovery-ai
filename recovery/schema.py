"""Closed vocabularies for untrusted API and model inputs."""

from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class Action(StrEnum):
    RETRY = "retry_payment"
    REMIND = "send_reminder"
    UPDATE = "request_payment_update"
    WAIT = "wait_for_event"
    ESCALATE = "escalate_to_human"
    CLOSE = "close_case"


class Failure(StrEnum):
    TRANSIENT = "temporary_decline"
    FUNDS = "insufficient_funds"
    EXPIRED = "expired_method"
    HARD = "permanent_decline"
    UNKNOWN = "unknown"


class HistoricalPayment(StrictInput):
    days_before_case: int = Field(strict=True, ge=0, le=3650)
    amount_minor: int = Field(strict=True, gt=0, le=100_000_000_000)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    outcome: Literal["succeeded", "failed"]


class Intake(StrictInput):
    payment_ref: str = Field(min_length=1, max_length=96, pattern=r"^[A-Za-z0-9_-]+$")
    amount_minor: int = Field(strict=True, gt=0, le=100_000_000_000)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    failure_reason: Failure
    retry_authorized: StrictBool = False
    contact_allowed: StrictBool = False
    opted_out: StrictBool = False
    transaction_history: list[HistoricalPayment] = Field(default_factory=list, max_length=20)
    previous_successes: int = Field(default=0, strict=True, ge=0, le=100000)
    previous_retries: int = Field(default=0, strict=True, ge=0, le=1000)
    customer_response: Literal["none", "engaged", "promised_payment"] = "none"


Evidence = Literal[
    "failure_reason",
    "retry_count",
    "previous_successes",
    "transaction_history",
    "customer_response",
    "retry_authorized",
    "contact_allowed",
    "opted_out",
    "history",
    "last_event",
]


class Proposal(StrictInput):
    action: Action
    confidence: float = Field(strict=True, ge=0, le=1)
    evidence: list[Evidence] = Field(min_length=1, max_length=3)

    @model_validator(mode="after")
    def unique_evidence(self):
        if len(set(self.evidence)) != len(self.evidence):
            raise ValueError("Duplicate evidence")
        return self


class Review(StrictInput):
    decision: Literal["approve", "reject"]


class ApprovalHook(Review):
    event_id: UUID
    decision_id: UUID
    reviewer_ref: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")


class PaymentEvent(StrictInput):
    event_id: UUID
    case_id: UUID
    sequence: Annotated[int, Field(strict=True, ge=1, le=2**31 - 1)]
    type: Literal[
        "payment.succeeded",
        "payment.failed",
        "method.updated",
        "customer.opted_out",
        "customer.promised_payment",
        "customer.engaged",
        "funds.available",
    ]
    decision_id: UUID | None = None
    failure_reason: Failure | None = None

    @model_validator(mode="after")
    def validate_failure(self):
        if self.type == "payment.failed" and (not self.decision_id or not self.failure_reason):
            raise ValueError("Retry failure requires its decision and failure reason")
        if self.type != "payment.failed" and self.failure_reason is not None:
            raise ValueError("Unexpected failure reason")
        if self.type not in {"payment.succeeded", "payment.failed"} and self.decision_id:
            raise ValueError("Unexpected decision reference")
        return self
