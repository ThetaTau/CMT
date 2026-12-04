from django.core.management.base import BaseCommand

from thetatauCMT.events.models import Picture


class Command(BaseCommand):
    help = (
        "Make the small copies that photo grids show, for event photos that have none "
        "(photos uploaded before thumbnails existed). Safe to run again."
    )

    def add_arguments(self, parser):
        parser.add_argument("--all", action="store_true", help="Remake every thumbnail, not only the missing ones.")
        parser.add_argument("--limit", type=int, default=0, help="Stop after this many photos.")

    def handle(self, *args, **options):
        photos = Picture.objects.exclude(image="").order_by("pk")
        if not options["all"]:
            photos = photos.filter(thumbnail="")
        if options["limit"]:
            photos = photos[: options["limit"]]
        made = failed = 0
        for photo in photos.iterator():
            if photo.refresh_thumbnail():
                made += 1
            else:
                failed += 1
                self.stdout.write(f"Could not read photo {photo.pk} ({photo.image.name}).")
        self.stdout.write(
            self.style.SUCCESS(f"Made {made} thumbnail{'' if made == 1 else 's'}. {failed} could not be read.")
        )
