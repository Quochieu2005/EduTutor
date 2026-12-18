"""One booking write at a time per key (tutor, learner, poster).

"Check for a clash, then save" is not atomic: two requests that run together both
pass the check. The lock lives in MongoDB so every worker process shares it.
"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from pymongo.errors import DuplicateKeyError

from lessons.documents import Lesson

# A lock left behind by a worker that crashed is taken over after this long.
STALE_AFTER = timedelta(minutes=2)


class LessonWorkflowError(ValueError):
    pass


@contextmanager
def booking_lock(*keys):
    locks = Lesson._get_db()['booking_locks']
    owner = uuid4().hex
    now = datetime.now(timezone.utc)
    try:
        for key in sorted(set(keys)):
            locks.delete_one({'_id': key, 'at': {'$lt': now - STALE_AFTER}})
            try:
                locks.insert_one({'_id': key, 'owner': owner, 'at': now})
            except DuplicateKeyError as error:
                raise LessonWorkflowError(
                    'Yêu cầu này đang được xử lý ở một thao tác khác. Vui lòng thử lại sau vài giây.',
                ) from error
        yield
    finally:
        locks.delete_many({'owner': owner})
