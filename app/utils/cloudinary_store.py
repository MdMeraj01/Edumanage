"""Lightweight Cloudinary REST integration (signed upload, fetch fallback, destroy) using `requests`."""
import hashlib
import os
import threading
import time
from urllib.parse import urlparse
import requests
from flask import current_app

_thread_local = threading.local()
_ORIG_POST = requests.post
_ORIG_GET = requests.get


def _session():
    if requests.post is not _ORIG_POST or requests.get is not _ORIG_GET:
        return requests
    sess = getattr(_thread_local, "session", None)
    if sess is None:
        sess = requests.Session()
        _thread_local.session = sess
    return sess


def _creds():
    """Return (cloud_name, api_key, api_secret, root_folder) or None if disabled/incomplete."""
    if not current_app.config.get("CLOUDINARY_ENABLED", True):
        return None
    cloud = (current_app.config.get("CLOUDINARY_CLOUD_NAME") or "").strip()
    key = (current_app.config.get("CLOUDINARY_API_KEY") or "").strip()
    secret = (current_app.config.get("CLOUDINARY_API_SECRET") or "").strip()
    raw_url = (current_app.config.get("CLOUDINARY_URL") or "").strip()
    if raw_url and not (cloud and key and secret):
        parsed = urlparse(raw_url)
        if parsed.scheme == "cloudinary" and parsed.username and parsed.password and parsed.hostname:
            key = key or parsed.username
            secret = secret or parsed.password
            cloud = cloud or parsed.hostname
    if not (cloud and key and secret):
        return None
    root = (current_app.config.get("CLOUDINARY_FOLDER") or "edumanage").strip("/")
    return cloud, key, secret, root


def is_configured():
    return _creds() is not None


def public_id_for(folder, filename):
    stem = os.path.splitext(os.path.basename(filename))[0]
    creds = _creds()
    root = creds[3] if creds else "edumanage"
    return f"{root}/{folder}/{stem}" if root else f"{folder}/{stem}"


def _signature(params, secret):
    parts = [f"{k}={v}" for k, v in sorted(params.items()) if v is not None and v != ""]
    payload = "&".join(parts) + secret
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def cdn_url(folder, filename, transform="f_auto,q_auto"):
    creds = _creds()
    if not creds or not filename:
        return None
    cloud = creds[0]
    safe = os.path.basename(filename)
    ext = safe.rsplit(".", 1)[-1].lower() if "." in safe else "jpg"
    pid = public_id_for(folder, safe)
    if transform:
        return f"https://res.cloudinary.com/{cloud}/image/upload/{transform}/{pid}.{ext}"
    return f"https://res.cloudinary.com/{cloud}/image/upload/{pid}.{ext}"


def upload_image(folder, filename, raw_bytes):
    """Upload compressed image bytes to Cloudinary. Returns secure_url on success, None on failure."""
    creds = _creds()
    if not creds:
        return None
    cloud, key, secret, _ = creds
    safe = os.path.basename(filename)
    pid = public_id_for(folder, safe)
    ts = int(time.time())
    sign_params = {"invalidate": "true", "overwrite": "true", "public_id": pid, "timestamp": ts}
    sig = _signature(sign_params, secret)
    ext = safe.rsplit(".", 1)[-1].lower() if "." in safe else "jpg"
    mime = "image/png" if ext == "png" else ("image/webp" if ext == "webp" else "image/jpeg")
    try:
        resp = _session().post(
            f"https://api.cloudinary.com/v1_1/{cloud}/image/upload",
            data={**sign_params, "api_key": key, "signature": sig},
            files={"file": (safe, raw_bytes, mime)},
            timeout=20,
        )
        if resp.ok:
            return resp.json().get("secure_url")
        current_app.logger.warning("Cloudinary upload failed (%s) for %s/%s", resp.status_code, folder, safe)
    except Exception:
        current_app.logger.warning("Cloudinary upload error for %s/%s", folder, safe, exc_info=True)
    return None


def download_image(folder, filename):
    """Fetch stored image bytes from Cloudinary for local cache restoration / PDFs."""
    url = cdn_url(folder, filename, transform="")
    if not url:
        return None
    try:
        resp = _session().get(url, timeout=15)
        if resp.ok and resp.content:
            return resp.content
    except Exception:
        current_app.logger.debug("Cloudinary download failed for %s/%s", folder, filename, exc_info=True)
    return None


def delete_image(folder, filename):
    """Delete an image from Cloudinary when replaced or removed."""
    creds = _creds()
    if not creds or not filename:
        return False
    cloud, key, secret, _ = creds
    pid = public_id_for(folder, filename)
    ts = int(time.time())
    sign_params = {"invalidate": "true", "public_id": pid, "timestamp": ts}
    sig = _signature(sign_params, secret)
    try:
        resp = _session().post(
            f"https://api.cloudinary.com/v1_1/{cloud}/image/destroy",
            data={**sign_params, "api_key": key, "signature": sig},
            timeout=15,
        )
        return resp.ok
    except Exception:
        current_app.logger.debug("Cloudinary delete failed for %s/%s", folder, filename, exc_info=True)
        return False
