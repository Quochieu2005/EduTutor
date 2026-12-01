"""Shared test helpers: every test starts from an empty in-memory MongoDB."""

from django.core.cache import cache
from django.test import TestCase, override_settings
from mongoengine.connection import get_db

from accounts.documents import Admin


# Production serves hashed static files from a manifest that does not exist
# while testing, which would break every rendered admin page.
@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class MongoTestCase(TestCase):
    def setUp(self):
        database = get_db()
        # Refuse to run against anything that is not the in-memory database.
        assert 'mongomock' in type(database.client).__module__, 'Tests must use mongomock'
        database.client.drop_database(database.name)
        cache.clear()

    @staticmethod
    def make_admin(email='admin@example.com', role=Admin.ROLE_ADMIN, permissions=None, password='Passw0rd!x'):
        admin = Admin(name=email.split('@')[0].title(), email=email, role=role, permissions=permissions)
        admin.set_password(password)
        admin.save()
        return admin
