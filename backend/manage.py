#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""
import os
import sys


def main():
    """Run administrative tasks."""
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
    if len(sys.argv) > 1 and sys.argv[1] == 'test':
        # Safety: tests must never reach the real (Atlas) database that .env
        # points to. Process variables take precedence over .env values.
        os.environ['MONGO_MOCK'] = '1'
        os.environ['MONGODB_URI'] = os.environ['MONGO_URI'] = 'mongodb://mongo-mock.invalid'
        os.environ['MONGO_DB_NAME'] = 'edututor_test'
        os.environ['BACKGROUND_TASKS_SYNC'] = '1'
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc
    execute_from_command_line(sys.argv)


if __name__ == '__main__':
    main()
