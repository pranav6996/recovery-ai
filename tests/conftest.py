import pytest
from recovery.schema import Failure, Intake, PaymentEvent
from recovery.workflow import create_case, apply_payment
from uuid import uuid4


@pytest.fixture(autouse=True)
def local_settings(settings):
    settings.AGENT_MODE = "local"
    settings.GATEWAY_MODE = "sandbox"


@pytest.fixture
def intake():
    def build(**overrides):
        return Intake(
            **{
                "payment_ref": "INV-" + uuid4().hex[:8],
                "amount_minor": 4900,
                "currency": "USD",
                "failure_reason": Failure.TRANSIENT,
                "retry_authorized": True,
                "contact_allowed": True,
                **overrides,
            }
        )

    return build


@pytest.fixture
def open_case(intake):
    def create(**overrides):
        return create_case(intake(**overrides), "test operator")[0]

    return create


@pytest.fixture
def event():
    def send(case, kind, **overrides):
        case.refresh_from_db()
        return apply_payment(
            PaymentEvent(
                **{
                    "event_id": uuid4(),
                    "case_id": case.id,
                    "sequence": case.sequence + 1,
                    "type": kind,
                    **overrides,
                }
            )
        )

    return send


@pytest.fixture(scope="session")
def django_db_modify_db_settings(django_db_modify_db_settings_parallel_suffix, tmp_path_factory):
    # File-backed SQLite exercises the same lock behavior as the application.
    from django.conf import settings

    settings.DATABASES["default"].setdefault("TEST", {})["NAME"] = str(
        tmp_path_factory.mktemp("recoverai-db") / "test.sqlite3"
    )
