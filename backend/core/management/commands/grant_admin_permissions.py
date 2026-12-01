"""Grant admin permissions from the command line (dry run unless --apply)."""

from django.core.management.base import BaseCommand, CommandError

from accounts.admin_access import ADMIN_PERMISSIONS
from accounts.documents import Admin


class Command(BaseCommand):
    help = (
        'Set the permission list of regular admins. Use it once after deploying '
        'permission enforcement so existing admins that already hold a list '
        'are not locked out. Super Admins always have every permission.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--email', help='Only this admin (default: every regular admin).')
        parser.add_argument(
            '--permissions', default='all',
            help='Comma separated keys, or "all" for the full catalogue. Valid: ' + ', '.join(ADMIN_PERMISSIONS),
        )
        parser.add_argument('--apply', action='store_true', help='Write the change (otherwise only print it).')

    def handle(self, *args, **options):
        raw = options['permissions'].strip()
        keys = list(ADMIN_PERMISSIONS) if raw == 'all' else [key.strip() for key in raw.split(',') if key.strip()]
        unknown = [key for key in keys if key not in ADMIN_PERMISSIONS]
        if unknown:
            raise CommandError(f'Unknown permission(s): {", ".join(unknown)}')

        admins = Admin.objects(role=Admin.ROLE_ADMIN)
        if options['email']:
            admins = admins.filter(email=options['email'].strip().lower())
        admins = list(admins)
        if not admins:
            raise CommandError('No matching regular admin.')

        for admin in admins:
            current = 'unrestricted (legacy)' if admin.permissions is None else ', '.join(admin.permissions) or 'none'
            self.stdout.write(f'{admin.email}: {current} -> {", ".join(keys)}')
            if options['apply']:
                # Update only these fields; a full save would also validate
                # unrelated legacy values. Bumping the version signs the admin
                # out so the new grant is used on the next login.
                Admin.objects(id=admin.id).update_one(set__permissions=keys, inc__session_version=1)
        if options['apply']:
            self.stdout.write(self.style.SUCCESS(f'Updated {len(admins)} admin(s).'))
        else:
            self.stdout.write('Dry run. Add --apply to write the change.')
