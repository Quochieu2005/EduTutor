"""Delete local sign-ups whose email was never verified (dry run unless --apply)."""

from datetime import datetime, timedelta, timezone

from django.core.management.base import BaseCommand

from accounts.documents import User


class Command(BaseCommand):
    help = 'Remove website accounts that never verified their email within --days (default 7).'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=7)
        parser.add_argument('--apply', action='store_true')

    def handle(self, *args, **options):
        cutoff = datetime.now(timezone.utc) - timedelta(days=options['days'])
        # Only accounts explicitly stored as unverified and never confirmed;
        # accounts created before verification existed have no such value.
        stale = User.objects(email_verified=False, email_verified_at=None, created_at__lt=cutoff)
        count = stale.count()
        self.stdout.write(f'{count} unverified account(s) older than {options["days"]} day(s).')
        if not options['apply']:
            self.stdout.write('Dry run. Add --apply to delete them.')
            return
        # delete() runs the CASCADE rule that removes their pending tokens.
        for user in stale:
            user.delete()
        self.stdout.write(self.style.SUCCESS(f'Deleted {count} account(s).'))
