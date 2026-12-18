"""Management commands, proxy handling and the permission catalogue."""

import io
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import RequestFactory, override_settings

from accounts.admin_access import ADMIN_PERMISSIONS, client_ip_diagnostics
from accounts.documents import Admin, User
from accounts.session import client_ip
from tests.base import MongoTestCase


def run(command, *args):
    out = io.StringIO()
    call_command(command, *args, stdout=out)
    return out.getvalue()


class GrantAdminPermissionsTests(MongoTestCase):
    def test_dry_run_changes_nothing_and_apply_sets_the_catalogue(self):
        staff = self.make_admin('staff@example.com', permissions=[])
        boss = self.make_admin('boss@example.com', role=Admin.ROLE_SUPER_ADMIN)
        run('grant_admin_permissions')
        self.assertEqual(Admin.objects(id=staff.id).first().permissions, [])
        run('grant_admin_permissions', '--apply')
        updated = Admin.objects(id=staff.id).first()
        self.assertEqual(updated.permissions, list(ADMIN_PERMISSIONS))
        self.assertEqual(updated.session_version, 2)
        self.assertIsNone(Admin.objects(id=boss.id).first().permissions, 'super admins are never touched')

    def test_unknown_keys_are_refused(self):
        self.make_admin('staff@example.com')
        with self.assertRaises(CommandError):
            run('grant_admin_permissions', '--permissions', 'nope.manage', '--apply')


class PermissionCatalogueTests(MongoTestCase):
    def test_every_route_permission_is_a_known_key(self):
        source = (Path(settings.BASE_DIR) / 'config' / 'urls.py').read_text(encoding='utf-8')
        used = set(re.findall(r"require_admin_permission\('([^']+)'\)", source))
        self.assertTrue(used, 'no protected routes found')
        self.assertEqual(used - set(ADMIN_PERMISSIONS), set(), 'unknown permission used in urls.py')

    def test_a_list_is_enforced_but_none_means_a_legacy_unrestricted_account(self):
        self.assertTrue(Admin(role='admin', status='active', permissions=None).has_permission('blog.manage'))
        self.assertFalse(Admin(role='admin', status='active', permissions=[]).has_permission('blog.manage'))
        self.assertTrue(Admin(role='admin', status='active', permissions=['blog.manage']).has_permission('blog.manage'))
        self.assertFalse(Admin(role='admin', status='inactive', permissions=None).has_permission('blog.manage'))


class ProxyHandlingTests(MongoTestCase):
    def request(self, forwarded='1.1.1.1, 203.0.113.7'):
        return RequestFactory().get('/', HTTP_X_FORWARDED_FOR=forwarded, REMOTE_ADDR='10.0.0.9')

    @override_settings(DEBUG=False, TRUSTED_PROXY_COUNT=0)
    def test_default_uses_the_right_most_entry_which_a_caller_cannot_forge(self):
        self.assertEqual(client_ip(self.request()), '203.0.113.7')

    @override_settings(DEBUG=False, TRUSTED_PROXY_COUNT=2)
    def test_a_longer_trusted_chain_goes_further_left(self):
        self.assertEqual(client_ip(self.request('9.9.9.9, 203.0.113.7, 10.1.1.1')), '203.0.113.7')

    @override_settings(DEBUG=True)
    def test_in_development_the_header_is_ignored(self):
        self.assertEqual(client_ip(self.request()), '10.0.0.9')

    def test_diagnostics_page_is_for_super_admins_only(self):
        def call(admin):
            request = RequestFactory().get('/admin/diagnostics/client-ip/', HTTP_X_FORWARDED_FOR='1.1.1.1, 2.2.2.2')
            request.admin_account = admin
            return client_ip_diagnostics(request)

        self.assertEqual(call(None).status_code, 403)
        self.assertEqual(call(Admin(name='a', email='a@example.com', role='admin')).status_code, 403)
        ok = call(Admin(name='s', email='s@example.com', role='super_admin'))
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(json.loads(ok.content)['x_forwarded_for'], '1.1.1.1, 2.2.2.2')
