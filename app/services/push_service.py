"""Web Push: real-time notifications on phones and computers (Android, iPhone / iPad, Windows, Mac).

How it works
- Every notification row created by `notification_service` is queued in the session (`pending_push`).
- Right after the real work is committed, `dispatch_pending()` looks up the recipients' devices and sends the push at once,
  on a background thread so the admin's page never waits for the phone's push service.
- Only notifications that really exist in the database are sent (a rolled-back action never pushes).
- A device that is gone (the app was uninstalled or permission was withdrawn) is removed automatically.
- The server keys (VAPID) come from .env, or are created once and kept in generated/vapid_keys.json.
"""
import base64
import hashlib
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from flask import current_app
from sqlalchemy import func
from extensions import db
from app.models import Notification, PushSubscription

MAX_DEVICES_PER_USER = 8
MAX_FAILURES = 5
PUSH_CHUNK = 500
PUSH_WORKERS = 24
_lock = threading.Lock()
_thread_local = threading.local()
_executor = None
_delivery_pool = None


def _http_session():
    sess = getattr(_thread_local, "session", None)
    if sess is None:
        import requests
        from requests.adapters import HTTPAdapter
        sess = requests.Session()
        adapter = HTTPAdapter(pool_connections=32, pool_maxsize=32)
        sess.mount("https://", adapter)
        sess.mount("http://", adapter)
        _thread_local.session = sess
    return sess


class PushGone(Exception):
    """The device's push service says this subscription no longer exists (HTTP 404 / 410)."""


class PushError(Exception):
    """Any other delivery problem."""


# ---------------------------------------------------------------- server keys (VAPID)
def generate_keys():
    """(public, private) as URL-safe base64 strings - the format browsers and pywebpush expect."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    key = ec.generate_private_key(ec.SECP256R1())
    raw_private = key.private_numbers().private_value.to_bytes(32, "big")
    raw_public = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()
    return b64(raw_public), b64(raw_private)


def _subject(app):
    cfg = app.config
    if cfg.get("VAPID_SUBJECT"):
        return cfg["VAPID_SUBJECT"]
    base = (cfg.get("PUBLIC_BASE_URL") or "").strip()
    if base.startswith("https://"):
        return base
    sender = cfg.get("MAIL_DEFAULT_SENDER")
    if isinstance(sender, (tuple, list)):
        sender = sender[-1]
    return f"mailto:{sender}" if sender else "mailto:admin@example.com"


def get_vapid(app=None):
    """{'public', 'private', 'subject'} or None when keys cannot be made. Created once, then kept."""
    app = app or current_app._get_current_object()
    cached = app.extensions.get("push_vapid")
    if cached:
        return cached
    with _lock:
        cached = app.extensions.get("push_vapid")
        if cached:
            return cached
        pub, priv = app.config.get("VAPID_PUBLIC_KEY"), app.config.get("VAPID_PRIVATE_KEY")
        if not (pub and priv):
            folder = app.config.get("GENERATED_FOLDER") or os.path.join(os.path.dirname(app.root_path), "generated")
            path = os.path.join(folder, "vapid_keys.json")
            try:
                if os.path.exists(path):
                    data = json.load(open(path))
                    pub, priv = data["public"], data["private"]
                else:
                    pub, priv = generate_keys()
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path, "w") as fh:
                        json.dump({"public": pub, "private": priv}, fh)
                    try:
                        os.chmod(path, 0o600)
                    except OSError:
                        pass
            except Exception:
                app.logger.exception("Could not create push keys")
                return None
        app.extensions["push_vapid"] = {"public": pub, "private": priv, "subject": _subject(app)}
        return app.extensions["push_vapid"]


def library_installed():
    try:
        import pywebpush  # noqa: F401
        return True
    except Exception:
        return False


def available(app=None):
    """Push can be used: the pywebpush package is installed and the server keys exist."""
    app = app or current_app._get_current_object()
    if app.config.get("PUSH_DISABLED"):
        return False
    return (library_installed() or app.config.get("PUSH_FAKE")) and get_vapid(app) is not None


def public_key():
    v = get_vapid()
    return v["public"] if v else None


# ---------------------------------------------------------------- devices
def device_name(ua):
    ua = (ua or "")
    low = ua.lower()
    os_name = ("iPhone" if "iphone" in low else "iPad" if "ipad" in low else "Android" if "android" in low
               else "Windows" if "windows" in low else "Mac" if "mac os" in low else "Linux" if "linux" in low else "Device")
    browser = ("Edge" if "edg/" in low or "edga/" in low else "Opera" if "opr/" in low else "Firefox" if "firefox" in low or "fxios" in low
               else "Chrome" if "chrome" in low or "crios" in low else "Safari" if "safari" in low else "Browser")
    return f"{browser} on {os_name}"


def _hash(endpoint):
    return hashlib.sha256(endpoint.encode()).hexdigest()


def save_subscription(user, data, user_agent=None):
    """Create or re-assign a device. A phone shared by two people always belongs to the one who is signed in now."""
    uid = user.id
    endpoint = (data.get("endpoint") or "").strip()
    keys = data.get("keys") or {}
    p256dh, auth = (keys.get("p256dh") or "").strip(), (keys.get("auth") or "").strip()
    if not endpoint.startswith("https://") or len(endpoint) > 1500:
        raise ValueError("This device cannot receive notifications.")
    if not (20 <= len(p256dh) <= 200 and 8 <= len(auth) <= 100):
        raise ValueError("The device sent incomplete notification keys.")
    with db.session.no_autoflush:
        sub = PushSubscription.query.filter_by(endpoint_hash=_hash(endpoint)).first()
    if sub is None:
        sub = PushSubscription(
            endpoint_hash=_hash(endpoint),
            endpoint=endpoint,
            user_id=uid,
            p256dh=p256dh,
            auth=auth,
        )
        db.session.add(sub)
    else:
        sub.user_id, sub.p256dh, sub.auth = uid, p256dh, auth
    sub.device, sub.failures, sub.last_error = device_name(user_agent), 0, None
    db.session.flush()
    extra = (PushSubscription.query.filter_by(user_id=uid).order_by(PushSubscription.updated_at.desc(),
                                                                    PushSubscription.id.desc())
             .offset(MAX_DEVICES_PER_USER).all())
    for old in extra:
        db.session.delete(old)
    db.session.commit()
    return sub


def remove_endpoint(user, endpoint):
    sub = PushSubscription.query.filter_by(endpoint_hash=_hash(endpoint or ""), user_id=user.id).first()
    if sub:
        db.session.delete(sub)
        db.session.commit()
    return bool(sub)


def user_devices(user_id):
    return PushSubscription.query.filter_by(user_id=user_id).order_by(PushSubscription.updated_at.desc()).all()


# ---------------------------------------------------------------- sending
def _deliver(subscription_info, payload, private_key, subject):
    """The one place that talks to the push service. Tests replace this function."""
    from pywebpush import webpush, WebPushException
    try:
        webpush(
            subscription_info=subscription_info,
            data=payload,
            vapid_private_key=private_key,
            vapid_claims={"sub": subject},
            ttl=60 * 60 * 24,
            timeout=6,
            headers={"Urgency": "high"},
            requests_session=_http_session(),
        )
    except WebPushException as e:
        status = getattr(getattr(e, "response", None), "status_code", None)
        if status in (404, 410):
            raise PushGone(str(e))
        raise PushError(f"{status or ''} {e}"[:200])
    except Exception as e:                                  # network problems and so on
        raise PushError(str(e)[:200])


def _chunked(seq, size=PUSH_CHUNK):
    for i in range(0, len(seq), size):
        yield seq[i:i + size]


def _subscriptions_by_user(user_ids):
    by_user = {}
    for chunk in _chunked(user_ids):
        for s in PushSubscription.query.filter(PushSubscription.user_id.in_(chunk)).all():
            by_user.setdefault(s.user_id, []).append(s)
    return by_user


def _unread_by_user(user_ids):
    unread = {}
    for chunk in _chunked(user_ids):
        for uid, cnt in (db.session.query(Notification.user_id, func.count(Notification.id))
                         .filter(Notification.user_id.in_(chunk), Notification.is_read.is_(False))
                         .group_by(Notification.user_id).all()):
            unread[uid] = int(cnt)
    return unread


def _build_job(sub, notif_id, kind, title, body, unread_cnt):
    payload = json.dumps({
        "title": title, "body": body or "",
        "url": f"/notifications/{notif_id}/go" if notif_id else "/notifications/",
        "tag": f"n{notif_id}" if notif_id else f"k-{kind}",
        "kind": kind, "id": notif_id, "unread": int(unread_cnt),
        "icon": "/pwa/icon/192.png", "badge": "/pwa/icon/badge.png",
    })
    return {"sub_id": sub.id, "info": {"endpoint": sub.endpoint, "keys": {"p256dh": sub.p256dh, "auth": sub.auth}},
            "payload": payload}


def _prepare(items, batches=()):
    """Turn queued notifications into ready-to-send jobs using chunked queries for subscribed users only."""
    valid_items = []
    if items:
        real = {}
        for id_chunk in _chunked([i["id"] for i in items]):
            for n in Notification.query.filter(Notification.id.in_(id_chunk)).all():
                real[n.id] = n
        valid_items = [i for i in items if i["id"] in real and real[i["id"]].user_id == i["user_id"]
                       and real[i["id"]].title == i["title"]]

    all_uids = sorted({i["user_id"] for i in valid_items} | {uid for b in batches for uid in b["user_ids"]})
    if not all_uids:
        return []

    # Query subscribed devices first: at 10k scale, skip unread/notification lookups for unsubscribed users.
    by_user = _subscriptions_by_user(all_uids)
    if not by_user:
        return []

    sub_uids = sorted(by_user)
    unread = _unread_by_user(sub_uids)
    jobs = []

    for i in valid_items:
        subs = by_user.get(i["user_id"])
        if not subs:
            continue
        u_cnt = unread.get(i["user_id"], 1)
        for s in subs:
            jobs.append(_build_job(s, i["id"], i["kind"], i["title"], i["body"], u_cnt))

    sub_uid_set = set(sub_uids)
    for b in batches:
        target_uids = [uid for uid in b["user_ids"] if uid in sub_uid_set]
        if not target_uids:
            continue
        latest_ids = {}
        for chunk in _chunked(target_uids):
            for uid, nid in (db.session.query(Notification.user_id, func.max(Notification.id))
                             .filter(Notification.user_id.in_(chunk), Notification.kind == b["kind"],
                                     Notification.title == b["title"])
                             .group_by(Notification.user_id).all()):
                latest_ids[uid] = nid
        for uid in target_uids:
            nid = latest_ids.get(uid)
            u_cnt = unread.get(uid, 1)
            for s in by_user.get(uid, []):
                jobs.append(_build_job(s, nid, b["kind"], b["title"], b["body"], u_cnt))
    return jobs


def _deliver_one(job, vapid):
    try:
        _deliver(job["info"], job["payload"], vapid["private"], vapid["subject"])
        return (job["sub_id"], "ok", None)
    except PushGone as e:
        return (job["sub_id"], "gone", str(e)[:200])
    except Exception as e:
        return (job["sub_id"], "error", str(e)[:200])


def _send_jobs(app, jobs, vapid, parallel=False):
    global _delivery_pool
    if parallel and len(jobs) > 1:
        with _lock:
            if _delivery_pool is None:
                _delivery_pool = ThreadPoolExecutor(max_workers=PUSH_WORKERS, thread_name_prefix="push-io")
        results = list(_delivery_pool.map(lambda j: _deliver_one(j, vapid), jobs))
    else:
        results = [_deliver_one(j, vapid) for j in jobs]
    with app.app_context():
        _record(results)


def _record(results):
    """Remember what happened: forget dead devices, count repeated errors, note the last good delivery."""
    try:
        now = datetime.utcnow()
        gone_ids = [sub_id for sub_id, outcome, _ in results if outcome == "gone"]
        if gone_ids:
            for chunk in _chunked(gone_ids):
                PushSubscription.query.filter(PushSubscription.id.in_(chunk)).delete(synchronize_session=False)
        for sub_id, outcome, err in results:
            if outcome == "gone":
                continue
            sub = db.session.get(PushSubscription, sub_id)
            if sub is None:
                continue
            if outcome == "error":
                sub.failures, sub.last_error = sub.failures + 1, err
                if sub.failures >= MAX_FAILURES:
                    db.session.delete(sub)
            else:
                sub.failures, sub.last_error, sub.last_used_at = 0, None, now
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Could not record push results")
    finally:
        db.session.remove() if threading.current_thread() is not threading.main_thread() else None


def _prepare_and_send(app, items, batches, vapid, sync=False):
    try:
        with app.app_context():
            jobs = _prepare(items, batches)
            if not jobs:
                return 0
            count = len(jobs)
        _send_jobs(app, jobs, vapid, parallel=not sync)
        return count
    except Exception:
        with app.app_context():
            app.logger.exception("Background push dispatch failed")
        return 0
    finally:
        if threading.current_thread() is not threading.main_thread():
            with app.app_context():
                db.session.remove()


def _run_in_thread(app, items, batches, vapid):
    global _executor
    with _lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="push")
    _executor.submit(_prepare_and_send, app, items, batches, vapid, False)


def dispatch_pending():
    """Send queued notifications immediately: parallel inline burst for <= 30 recipients so cloud containers never
    throttle/drop background threads, and background pool for huge 30+ bulk announcements."""
    items = db.session.info.pop("pending_push", None) or []
    batches = db.session.info.pop("pending_push_batches", None) or []
    if not items and not batches:
        return 0
    app = current_app._get_current_object()
    try:
        if not available(app):
            return 0
        vapid = get_vapid(app)
        if not vapid:
            return 0
        total = len(items) + sum(len(b["user_ids"]) for b in batches)
        if app.config.get("PUSH_SYNC"):
            return _prepare_and_send(app, items, batches, vapid, sync=True)
        if total <= 30:
            return _prepare_and_send(app, items, batches, vapid, sync=False)
        _run_in_thread(app, items, batches, vapid)
        return total
    except Exception:
        current_app.logger.exception("Push dispatch failed")
        return 0


def discard_pending():
    db.session.info.pop("pending_push", None)
    db.session.info.pop("pending_push_batches", None)
