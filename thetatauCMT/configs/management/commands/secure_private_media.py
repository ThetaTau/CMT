from django.conf import settings
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand, CommandError

from thetatauCMT.utils.storages import PrivatePrefixGoogleCloudStorage


class Command(BaseCommand):
    help = "Remove public access from files already uploaded under PRIVATE_MEDIA_PREFIXES. Safe to re-run."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="List the files without changing them.")

    def handle(self, *args, **options):
        if not isinstance(default_storage, PrivatePrefixGoogleCloudStorage):
            raise CommandError("The default storage is not PrivatePrefixGoogleCloudStorage; nothing to do.")
        dry_run = options["dry_run"]
        done, failed = 0, 0
        for prefix in settings.PRIVATE_MEDIA_PREFIXES:
            for blob in default_storage.bucket.list_blobs(prefix=prefix):
                if dry_run:
                    self.stdout.write(f"Would make private: {blob.name}")
                else:
                    try:
                        blob.acl.save_predefined(default_storage.private_acl)
                    except Exception as exc:
                        failed += 1
                        self.stderr.write(f"Failed: {blob.name}: {exc}")
                        continue
                done += 1
        self.stdout.write(f"{'Would make' if dry_run else 'Made'} {done} file(s) private.")
        if failed:
            raise CommandError(f"{failed} file(s) are still public. Fix the cause and run this again.")
