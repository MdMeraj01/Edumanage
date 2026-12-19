"""Thread-safe short-TTL RAM cache (invalidated automatically on any SQLAlchemy commit) + 1-query fast_paginate."""
import math
import threading
import time
from types import SimpleNamespace
from flask import current_app
from sqlalchemy import event, func
from sqlalchemy.orm import Session

_LOCK = threading.Lock()
_CACHE = {}
_VERSION = 1
_HOOKED = False


def get_version():
    return _VERSION


def invalidate_all():
    global _VERSION
    with _LOCK:
        _VERSION += 1
        _CACHE.clear()


def install_session_invalidation():
    global _HOOKED
    if _HOOKED:
        return
    _HOOKED = True

    @event.listens_for(Session, "after_commit")
    def _on_commit(_session):
        invalidate_all()


def cached_value(key, ttl_seconds, loader):
    if current_app and current_app.testing:
        return loader()
    now = time.monotonic()
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and hit[0] == _VERSION and now < hit[1]:
            return hit[2]
    val = loader()
    with _LOCK:
        if len(_CACHE) >= 256:
            _CACHE.clear()
        _CACHE[key] = (_VERSION, now + ttl_seconds, val)
    return val


def cached_get_response(key, ttl_seconds=25.0):
    now = time.monotonic()
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and hit[0] == _VERSION and now < hit[1]:
            return hit[2]
    return None


def store_get_response(key, body_bytes, ttl_seconds=25.0):
    now = time.monotonic()
    with _LOCK:
        if len(_CACHE) >= 256:
            _CACHE.clear()
        _CACHE[key] = (_VERSION, now + ttl_seconds, body_bytes)


class FastPage:
    """Drop-in Flask-SQLAlchemy Pagination replacement populated by a single COUNT(*) OVER() query."""

    def __init__(self, items, page, per_page, total):
        self.items = items
        self.page = page
        self.per_page = per_page
        self.total = total
        self.pages = max(1, math.ceil(total / per_page)) if total else 0
        self.has_prev = page > 1
        self.has_next = page < self.pages
        self.prev_num = page - 1 if self.has_prev else None
        self.next_num = page + 1 if self.has_next else None

    def iter_pages(self, left_edge=2, left_current=2, right_current=4, right_edge=2):
        last = 0
        for num in range(1, self.pages + 1):
            if (
                num <= left_edge
                or (self.page - left_current <= num <= self.page + right_current)
                or num > self.pages - right_edge
            ):
                if last + 1 != num:
                    yield None
                yield num
                last = num


def fast_paginate(query, page=1, per_page=20):
    """Execute SELECT + COUNT(*) OVER() in a single database round-trip instead of two."""
    page = max(1, int(page or 1))
    rows = query.add_columns(func.count().over().label("_em_total")).limit(per_page).offset((page - 1) * per_page).all()
    if rows:
        items = [r[0] for r in rows]
        total = int(rows[0][1] or len(items))
    else:
        items = []
        total = 0 if page == 1 else int(query.count())
    return FastPage(items, page, per_page, total)


def cached_branches():
    from app.models import Branch
    return cached_value(
        "ref:branches",
        30.0,
        lambda: [SimpleNamespace(id=b.id, name=b.name, code=b.code, city=b.city, is_main=b.is_main, is_active=b.is_active)
                 for b in Branch.query.order_by(Branch.is_main.desc(), Branch.name).all()],
    )


def cached_current_session():
    from app.models import AcademicSession
    return cached_value(
        "ref:current_session",
        30.0,
        lambda: (lambda s: SimpleNamespace(id=s.id, name=s.name, end_date=s.end_date) if s else None)(
            AcademicSession.query.filter_by(is_current=True).first()
        ),
    )


def cached_institute_meta():
    from app.models import Institute
    return cached_value(
        "ref:institute_meta",
        30.0,
        lambda: (lambda i: SimpleNamespace(id=i.id, name=i.name, tagline=i.tagline, registration_no=i.registration_no,
                                           phone=i.phone, logo=i.logo, updated_at=i.updated_at) if i else None)(
            Institute.query.first()
        ),
    )
