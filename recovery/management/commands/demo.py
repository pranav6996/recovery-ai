import os
import secrets
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from recovery.models import Case
from recovery.schema import Failure, Intake, PaymentEvent
from recovery.workflow import apply_payment, create_case


class Command(BaseCommand):
    help = "Prepare a private sandbox, add sample cases and start the local recovery desk."
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument("--port", type=int, default=8000)
        parser.add_argument("--prepare-only", action="store_true")

    def handle(self, *args, **options):
        if settings.GATEWAY_MODE != "sandbox" or settings.AGENT_MODE != "local":
            raise CommandError("The demo requires the local planner and sandbox gateway.")
        call_command("migrate", verbosity=0)
        user_model = get_user_model()
        key_file = settings.DATA_DIR / "reviewer.key"
        try:
            with os.fdopen(
                os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
            ) as file:
                file.write(secrets.token_urlsafe(16))
        except FileExistsError:
            pass
        password = key_file.read_text().strip()
        user, created = user_model.objects.get_or_create(
            username="reviewer", defaults={"is_staff": True}
        )
        if created:
            user.set_password(password)
            user.save()
        if not user.check_password(password) or not user.is_staff:
            raise CommandError(
                "Demo reviewer differs from the saved credentials. Use a fresh RECOVERAI_DEMO_DIR."
            )
        examples = [
            (2401, 14900, Failure.TRANSIENT, "none"),
            (2402, 7900, Failure.FUNDS, "none"),
            (2403, 24900, Failure.EXPIRED, "engaged"),
            (2404, 3900, Failure.HARD, "none"),
            (2405, 9900, Failure.FUNDS, "promised_payment"),
            (2406, 18900, Failure.TRANSIENT, "none"),
            (2407, 5900, Failure.EXPIRED, "none"),
            (2408, 12900, Failure.TRANSIENT, "engaged"),
        ]
        for number, amount, reason, response in examples:
            ref = f"INV-{number}"
            if Case.objects.filter(payment_ref=ref).exists():
                continue
            case, _ = create_case(
                Intake(
                    payment_ref=ref,
                    amount_minor=amount,
                    currency="USD",
                    failure_reason=reason,
                    retry_authorized=True,
                    contact_allowed=True,
                    previous_successes=number % 9,
                    customer_response=response,
                ),
                "demo fixture",
            )
            if number in {2406, 2407}:
                apply_payment(
                    PaymentEvent(
                        event_id=uuid4(), case_id=case.id, sequence=1, type="payment.succeeded"
                    ),
                    "sandbox fixture",
                )
        self.stdout.write(f"Recovery desk   http://127.0.0.1:{options['port']}/")
        self.stdout.write(f"Username        reviewer\nPassword        {password}")
        if not options["prepare_only"]:
            call_command(
                "runserver",
                f"127.0.0.1:{options['port']}",
                use_reloader=False,
                insecure_serving=True,
            )
