from django import forms
from .schema import Failure


class CaseForm(forms.Form):
    payment_ref = forms.RegexField(
        r"^[A-Za-z0-9_-]+$",
        label="Payment reference",
        max_length=96,
        widget=forms.TextInput(attrs={"placeholder": "INV-1042"}),
    )
    amount_minor = forms.IntegerField(
        label="Amount in minor units",
        min_value=1,
        max_value=100_000_000_000,
        help_text="For example, enter 4900 for USD 49.00.",
    )
    currency = forms.RegexField(r"^[A-Z]{3}$", initial="USD", max_length=3)
    failure_reason = forms.ChoiceField(
        choices=[(v.value, v.value.replace("_", " ").capitalize()) for v in Failure]
    )
    previous_successes = forms.IntegerField(
        initial=0, min_value=0, max_value=100000, label="Previous successful payments"
    )
    previous_retries = forms.IntegerField(
        initial=0, min_value=0, max_value=1000, label="Previous retries"
    )
    customer_response = forms.ChoiceField(
        choices=[
            ("none", "No response"),
            ("engaged", "Engaged"),
            ("promised_payment", "Promised payment"),
        ]
    )
    retry_authorized = forms.BooleanField(
        required=False, label="Customer authorized payment retries"
    )
    contact_allowed = forms.BooleanField(required=False, label="Customer permits recovery messages")
    opted_out = forms.BooleanField(required=False, label="Customer opted out of recovery")
