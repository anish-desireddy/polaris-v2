from django.core.management.base import BaseCommand

from scraping.link_health import enrich_links


class Command(BaseCommand):
    help = "Check research links and fetch one-hop lab evidence (404/410 only mark links dead)."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=0)
        parser.add_argument("--only-unchecked", action="store_true")
        parser.add_argument("--delay", type=float, default=0.5)

    def handle(self, *args, **options):
        counters = enrich_links(
            limit=options["limit"] or None,
            only_unchecked=options["only_unchecked"],
            delay=options["delay"],
        )
        self.stdout.write(self.style.SUCCESS(f"Link enrichment complete: {counters}"))
