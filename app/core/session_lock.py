"""단일 매장 프로세스에서 요청·워커·초기화의 짧은 변경 구간을 직렬화한다."""

import threading
from contextlib import contextmanager
from datetime import datetime
from functools import wraps

from app.core.errors import SessionNotFound

_registry_lock = threading.Lock()
_locks: dict[str, tuple[object, int]] = {}


@contextmanager
def session_lock(session_id: str):
    with _registry_lock:
        lock, users = _locks.get(session_id, (threading.RLock(), 0))
        _locks[session_id] = (lock, users + 1)
    try:
        with lock:
            yield
    finally:
        with _registry_lock:
            _, users = _locks[session_id]
            if users == 1:
                del _locks[session_id]
            else:
                _locks[session_id] = (lock, users - 1)


def session_mutation(fn):
    @wraps(fn)
    def wrapped(db, sess, *args, **kwargs):
        with session_lock(sess.id):
            db.expire_all()
            db.refresh(sess)
            if sess.state == "expired" or (
                sess.expires_at is not None and sess.expires_at <= datetime.now()
            ):
                raise SessionNotFound("세션이 종료되었습니다.")
            return fn(db, sess, *args, **kwargs)

    return wrapped
