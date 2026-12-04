from uuid import uuid4
from django.db import models


class Case(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    payment_ref = models.CharField(max_length=96, unique=True)
    intake_digest = models.CharField(max_length=64)
    amount_minor = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3)
    failure_reason = models.CharField(max_length=32)
    retry_authorized = models.BooleanField()
    contact_allowed = models.BooleanField()
    opted_out = models.BooleanField()
    transaction_history = models.JSONField(default=list)
    previous_successes = models.PositiveIntegerField()
    retry_count = models.PositiveIntegerField(default=0)
    customer_response = models.CharField(max_length=32)
    state = models.CharField(max_length=24, default="ready", db_index=True)
    version = models.PositiveIntegerField(default=1)
    sequence = models.PositiveIntegerField(default=0)
    episode = models.PositiveIntegerField(default=1)
    last_event = models.CharField(max_length=32, default="case.opened")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "id"]


class Decision(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    case = models.ForeignKey(Case, related_name="decisions", on_delete=models.CASCADE)
    version = models.PositiveIntegerField()
    episode = models.PositiveIntegerField()
    action = models.CharField(max_length=32)
    confidence = models.FloatField()
    evidence = models.JSONField(default=dict)
    source = models.CharField(max_length=20)
    status = models.CharField(max_length=24)
    reason = models.CharField(max_length=200)
    reviewer = models.CharField(max_length=100, blank=True)
    review = models.CharField(max_length=12, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["case", "version"], name="decision_per_version")
        ]


class Event(models.Model):
    case = models.ForeignKey(Case, related_name="events", on_delete=models.CASCADE)
    kind = models.CharField(max_length=48)
    detail = models.CharField(max_length=250)
    actor = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class Receipt(models.Model):
    source = models.CharField(max_length=16)
    event_id = models.UUIDField()
    digest = models.CharField(max_length=64)
    case = models.ForeignKey(Case, on_delete=models.CASCADE)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["source", "event_id"], name="unique_delivery")
        ]
