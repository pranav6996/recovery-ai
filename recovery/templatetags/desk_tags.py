from decimal import Decimal
from django import template

from recovery.policy import ACTION_LABELS, STATE_LABELS

register = template.Library()


@register.filter
def human(value):
    return (
        STATE_LABELS.get(value)
        or ACTION_LABELS.get(value)
        or str(value).replace("_", " ").capitalize()
    )


@register.filter
def amount(case):
    # Display only known exponents; preserve minor units for other currencies.
    scale = {
        "USD": 2,
        "EUR": 2,
        "GBP": 2,
        "INR": 2,
        "CAD": 2,
        "AUD": 2,
        "JPY": 0,
        "KRW": 0,
        "KWD": 3,
        "BHD": 3,
    }.get(case.currency)
    if scale is None:
        return f"{case.amount_minor:,} {case.currency} (minor units)"
    value = Decimal(case.amount_minor).scaleb(-scale)
    return f"{case.currency} {value:,.{scale}f}"


@register.filter
def percent(value):
    return f"{value:.0%}"


@register.filter
def fact(value):
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, list) and value and "days_before_case" in value[0]:
        return ", ".join(
            f"{i['days_before_case']} days earlier: {i['currency']} {i['amount_minor']} minor units, {i['outcome']}"
            for i in value
        )
    if isinstance(value, list):
        return ", ".join(f"{human(i['action'])} ({i['status']})" for i in value) or "None recorded"
    return str(value).replace("_", " ")
