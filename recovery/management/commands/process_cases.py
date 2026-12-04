import time
from django.core.management.base import BaseCommand
from recovery.workflow import recover_pending


class Command(BaseCommand):
    help = "Resume durable planning and queued deliveries. Use --watch for continuous operation."

    def add_arguments(self, parser):
        parser.add_argument("--watch", action="store_true")

    def handle(self, *args, **options):
        while True:
            recover_pending()
            if not options["watch"]:
                return
            time.sleep(5)
