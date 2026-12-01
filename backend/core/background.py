"""Run slow, best-effort work (sending email) without delaying the response.

Doing the work inline makes the response time depend on whether the address
exists, which lets a caller discover registered emails by timing. A daemon
thread is enough here: if the worker restarts the person simply asks again.
"""

import logging
import threading

from django.conf import settings

logger = logging.getLogger(__name__)


def run_in_background(function, *args, **kwargs):
    def runner():
        try:
            function(*args, **kwargs)
        except Exception:
            logger.exception('Background task failed: %s', getattr(function, '__name__', function))

    if getattr(settings, 'BACKGROUND_TASKS_SYNC', False):
        runner()
        return
    threading.Thread(target=runner, daemon=True).start()
