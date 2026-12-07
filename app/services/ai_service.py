"""Gemini client for EduManage.

Plain HTTPS calls over a pooled `requests.Session` (no extra SDK to install). Everything that talks to Gemini goes
through `generate()` / `generate_json()`, so connection pooling, concurrency control, retries, fallback models,
timeouts and friendly errors live in one place.

Rules this module follows:
* The API key is sent in a header and never written to a log or shown on screen.
* No sampling settings (temperature, top_p, top_k) are sent: newer Gemini models refuse them.
* Every error becomes an `AIError` whose message is safe to show to the person using the app.
* Under heavy simultaneous multi-user traffic, requests share a bounded concurrency pool, coalesce identical
  in-flight prompts, reuse short-lived context caches, and retry transient 429/5xx responses with jittered backoff.
"""
import hashlib
import json
import logging
import random
import re
import threading
import time
from contextlib import contextmanager

import requests
from flask import current_app
from requests.adapters import HTTPAdapter

log = logging.getLogger(__name__)

API_ROOT = "https://generativelanguage.googleapis.com/v1beta/models"

_SESSION_LOCK = threading.Lock()
_HTTP_SESSION = None
_HTTP_POOL_SIZE = 0

_SEM_LOCK = threading.Lock()
_SEM = None
_SEM_LIMIT = 0

_CACHE_LOCK = threading.Lock()
_TTL_CACHE = {}          # (namespace, key_hash) -> (expires_at, value)
_MAX_CACHE_ENTRIES = 256

_INFLIGHT_LOCK = threading.Lock()
_INFLIGHT = {}           # req_hash -> {"event": Event, "value": None, "error": None}

_STATS_LOCK = threading.Lock()
_STATS = {
    "in_flight": 0,
    "queued": 0,
    "peak_concurrent": 0,
    "total_requests": 0,
    "total_success": 0,
    "total_errors": 0,
    "total_timeouts": 0,
    "total_rate_limited": 0,
    "cache_hits": 0,
    "coalesced_hits": 0,
}


class AIError(Exception):
    """Something went wrong with the AI. `str(error)` is written for the person using the app."""


class AIInputError(AIError):
    """The person asked for something we cannot do (empty question, nothing to work with). Shown as HTTP 400."""


def _stat_inc(key, delta=1):
    with _STATS_LOCK:
        _STATS[key] = _STATS.get(key, 0) + delta
        if key == "in_flight" and _STATS["in_flight"] > _STATS["peak_concurrent"]:
            _STATS["peak_concurrent"] = _STATS["in_flight"]


def get_runtime_stats():
    """Thread-safe snapshot of live AI concurrency & health counters for the Owner dashboard."""
    with _STATS_LOCK:
        snap = dict(_STATS)
    with _CACHE_LOCK:
        snap["cache_entries"] = len(_TTL_CACHE)
    return snap


def reset_runtime_stats():
    with _STATS_LOCK:
        for k in _STATS:
            _STATS[k] = 0


def configured():
    """True when AI is switched on and a key is present. Templates use this to show or hide AI buttons."""
    cfg = current_app.config
    return bool(cfg.get("AI_ENABLED") and (cfg.get("GEMINI_API_KEY") or "").strip())


def clip(text, limit):
    """Shorten text for a prompt (or for storing), cutting at a word boundary."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return (cut or text[:limit]).rstrip() + "…"


# ------------------------------------------------------------------ TTL cache for shared DB snapshots / website facts
def cached_call(namespace, key_parts, ttl_seconds, loader):
    """Thread-safe TTL cache so concurrent users share heavy DB snapshots instead of slamming PostgreSQL."""
    ttl = int(ttl_seconds or 0)
    if ttl <= 0:
        return loader()
    raw = json.dumps(key_parts, sort_keys=True, default=str)
    cache_key = (namespace, hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24])
    now = time.monotonic()
    with _CACHE_LOCK:
        entry = _TTL_CACHE.get(cache_key)
        if entry and entry[0] > now:
            _stat_inc("cache_hits")
            return entry[1]
    value = loader()
    with _CACHE_LOCK:
        if len(_TTL_CACHE) >= _MAX_CACHE_ENTRIES:
            expired = [k for k, (exp, _) in _TTL_CACHE.items() if exp <= now]
            for k in expired:
                _TTL_CACHE.pop(k, None)
            if len(_TTL_CACHE) >= _MAX_CACHE_ENTRIES:
                _TTL_CACHE.clear()
        _TTL_CACHE[cache_key] = (time.monotonic() + ttl, value)
    return value


def invalidate_cache(namespace=None):
    with _CACHE_LOCK:
        if namespace is None:
            _TTL_CACHE.clear()
        else:
            for k in [k for k in _TTL_CACHE if k[0] == namespace]:
                _TTL_CACHE.pop(k, None)


# ------------------------------------------------------------------ pooled HTTP + concurrency bulkhead
def _get_session(pool_size=32):
    global _HTTP_SESSION, _HTTP_POOL_SIZE
    size = max(4, int(pool_size or 32))
    with _SESSION_LOCK:
        if _HTTP_SESSION is None or _HTTP_POOL_SIZE != size:
            sess = requests.Session()
            adapter = HTTPAdapter(pool_connections=size, pool_maxsize=size)
            sess.mount("https://", adapter)
            sess.mount("http://", adapter)
            _HTTP_SESSION = sess
            _HTTP_POOL_SIZE = size
        return _HTTP_SESSION


def _get_semaphore(limit):
    global _SEM, _SEM_LIMIT
    cap = max(1, int(limit or 12))
    with _SEM_LOCK:
        if _SEM is None or _SEM_LIMIT != cap:
            _SEM = threading.BoundedSemaphore(cap)
            _SEM_LIMIT = cap
        return _SEM


@contextmanager
def _concurrency_slot(limit, wait_timeout):
    sem = _get_semaphore(limit)
    _stat_inc("queued", 1)
    acquired = False
    try:
        acquired = sem.acquire(timeout=max(0.1, float(wait_timeout or 12)))
    finally:
        _stat_inc("queued", -1)
    if not acquired:
        _stat_inc("total_rate_limited", 1)
        _stat_inc("total_errors", 1)
        raise AIError("Many people are using AI at the same time right now. Please wait a few seconds and try again.")
    _stat_inc("in_flight", 1)
    try:
        yield
    finally:
        _stat_inc("in_flight", -1)
        sem.release()


def _post(model, payload, timeout, key):
    pool_size = 32
    try:
        pool_size = current_app.config.get("AI_POOL_SIZE", 32)
    except RuntimeError:
        pass
    return _get_session(pool_size).post(
        f"{API_ROOT}/{model}:generateContent",
        json=payload,
        timeout=timeout,
        headers={"x-goog-api-key": key, "Content-Type": "application/json"},
    )


def _extract_text(data):
    """Pull the answer text out of a generateContent response, or raise a friendly AIError."""
    block = (data.get("promptFeedback") or {}).get("blockReason")
    if block:
        raise AIError("The AI cannot answer this one. Please change the wording and try again.")
    candidates = data.get("candidates") or []
    if not candidates:
        raise AIError("The AI did not send an answer. Please try again.")
    cand = candidates[0]
    parts = (cand.get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought")).strip()
    if not text:
        if cand.get("finishReason") in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "RECITATION"):
            raise AIError("The AI cannot answer this one. Please change the wording and try again.")
        raise AIError("The AI answer came back empty. Please try again.")
    return text


def _retry_sleep(attempt, base_delay, resp=None):
    if base_delay <= 0:
        return
    wait = base_delay * (2 ** attempt) + random.uniform(0.0, 0.2)
    if resp is not None:
        hdr = (getattr(resp, "headers", None) or {}).get("Retry-After")
        if hdr:
            try:
                wait = min(3.0, max(0.1, float(hdr)))
            except (TypeError, ValueError):
                pass
    time.sleep(min(3.0, wait))


def _execute_gemini(models, payload, timeout, key, retry_attempts, retry_delay):
    last_problem = None
    for index, model in enumerate(models):
        has_fallback = index + 1 < len(models)
        max_tries = 1 + (max(0, int(retry_attempts or 0)) if not has_fallback else 1 if retry_attempts > 0 else 0)
        for attempt in range(max_tries):
            try:
                try:
                    resp = _post(model, payload, timeout, key)
                except requests.ConnectionError:
                    if has_fallback and attempt == max_tries - 1:
                        raise
                    resp = _post(model, payload, timeout, key)
                if resp.status_code >= 500 and not has_fallback and attempt == 0 and retry_attempts == 0:
                    # Preserves single automatic retry on 5xx when retry_attempts == 0
                    resp = _post(model, payload, timeout, key)
            except requests.Timeout:
                _stat_inc("total_timeouts")
                if has_fallback:
                    log.warning("Gemini model %s timed out, trying %s", model, models[index + 1])
                    last_problem = "timeout"
                    break
                raise AIError("The AI took too long to answer. Please try again.")
            except requests.RequestException as exc:
                if has_fallback:
                    log.warning("Gemini model %s failed (%s), trying %s", model, type(exc).__name__, models[index + 1])
                    last_problem = "network"
                    break
                log.warning("Gemini request failed (network)", exc_info=True)
                raise AIError("Could not reach the AI service. Check the internet connection and try again.")

            status = resp.status_code
            if status == 200:
                try:
                    return _extract_text(resp.json())
                except ValueError:
                    raise AIError("The AI sent an answer that could not be read. Please try again.")
            if status == 429:
                _stat_inc("total_rate_limited")
            if (status in (429,) or status >= 500) and attempt + 1 < max_tries:
                _retry_sleep(attempt, retry_delay, resp)
                last_problem = status
                continue
            if (status in (404, 429) or status >= 500) and has_fallback:
                log.warning("Gemini model %s returned HTTP %s, trying %s", model, status, models[index + 1])
                last_problem = status
                break
            last_problem = status
            break
        else:
            continue
        if last_problem is not None and last_problem not in ("timeout", "network", 404, 429) and not (isinstance(last_problem, int) and last_problem >= 500):
            break

    log.warning("Gemini returned HTTP %s", last_problem)
    if last_problem in (400, 401, 403):
        # 400 is also what Google sends for a wrong key ("API key not valid"), so one message covers both.
        raise AIError("The AI key was not accepted. Ask the owner to check GEMINI_API_KEY.")
    if last_problem == 404:
        raise AIError("The AI model name is wrong. Ask the owner to check GEMINI_MODEL.")
    if last_problem == 429:
        raise AIError("The AI is busy or the free limit is used up for now. Please try again in a few minutes.")
    raise AIError("The AI service had a problem. Please try again in a moment.")


def generate(prompt, system=None, history=None, json_mode=False, max_output_tokens=4096):
    """Ask Gemini and return the answer text.

    prompt   -- the new user message (a string)
    system   -- instructions that frame the whole job (role, rules, language)
    history  -- earlier turns as [{"role": "user" | "model", "text": "..."}], oldest first
    json_mode -- ask for a JSON answer (use generate_json to also parse it)

    Concurrent identical requests automatically coalesce onto one upstream call, and active calls are bounded
    by `AI_MAX_CONCURRENT` so bursts of simultaneous users queue cleanly instead of crashing the server.
    """
    cfg = current_app.config
    if not configured():
        raise AIError("AI is not switched on. Ask the owner to add the Gemini key in the settings file.")
    key = cfg["GEMINI_API_KEY"].strip()

    contents = []
    for turn in history or []:
        role = "model" if turn.get("role") == "model" else "user"
        text = (turn.get("text") or "").strip()
        if text:
            contents.append({"role": role, "parts": [{"text": text}]})
    contents.append({"role": "user", "parts": [{"text": prompt}]})     # a request must END with a user turn

    payload = {"contents": contents, "generationConfig": {"maxOutputTokens": max_output_tokens}}
    if system:
        payload["systemInstruction"] = {"parts": [{"text": system}]}
    if json_mode:
        payload["generationConfig"]["responseMimeType"] = "application/json"

    timeout = cfg.get("AI_TIMEOUT_SECONDS", 40)
    models = [cfg.get("GEMINI_MODEL") or "gemini-flash-latest"]
    fallback = cfg.get("GEMINI_FALLBACK_MODEL")
    if fallback and fallback not in models:
        models.append(fallback)

    max_conc = cfg.get("AI_MAX_CONCURRENT", 12)
    wait_timeout = cfg.get("AI_QUEUE_TIMEOUT_SECONDS", 12)
    retry_attempts = cfg.get("AI_RETRY_ATTEMPTS", 2)
    retry_delay = cfg.get("AI_RETRY_BASE_DELAY", 0.45)

    # Single-flight key for identical concurrent prompts
    req_sig = hashlib.sha256(
        json.dumps({"models": models, "payload": payload}, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()

    _stat_inc("total_requests")
    leader = False
    slot_info = None
    with _INFLIGHT_LOCK:
        existing = _INFLIGHT.get(req_sig)
        if existing is not None:
            slot_info = existing
        else:
            slot_info = {"event": threading.Event(), "value": None, "error": None}
            _INFLIGHT[req_sig] = slot_info
            leader = True

    if not leader:
        _stat_inc("coalesced_hits")
        slot_info["event"].wait(timeout=float(timeout or 40) + float(wait_timeout or 12))
        if slot_info["error"] is not None:
            _stat_inc("total_errors")
            raise slot_info["error"]
        if slot_info["value"] is None:
            _stat_inc("total_errors")
            raise AIError("The AI took too long to answer. Please try again.")
        _stat_inc("total_success")
        return slot_info["value"]

    try:
        with _concurrency_slot(max_conc, wait_timeout):
            out = _execute_gemini(models, payload, timeout, key, retry_attempts, retry_delay)
        slot_info["value"] = out
        _stat_inc("total_success")
        return out
    except AIError as exc:
        slot_info["error"] = exc
        _stat_inc("total_errors")
        raise
    except Exception as exc:
        err = AIError("The AI service had a problem. Please try again in a moment.")
        slot_info["error"] = err
        _stat_inc("total_errors")
        log.exception("Unexpected AI failure: %s", type(exc).__name__)
        raise err from exc
    finally:
        with _INFLIGHT_LOCK:
            _INFLIGHT.pop(req_sig, None)
        slot_info["event"].set()


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def parse_json(text):
    """Parse JSON from an AI answer, ignoring a ```json fence if the model added one."""
    cleaned = _FENCE.sub("", (text or "").strip()).strip()
    try:
        data = json.loads(cleaned)
    except ValueError:
        start, end = cleaned.find("{"), cleaned.rfind("}")           # last resort: the outermost {...}
        if start == -1 or end <= start:
            raise AIError("The AI answer was not in the expected form. Please try again.")
        try:
            data = json.loads(cleaned[start:end + 1])
        except ValueError:
            raise AIError("The AI answer was not in the expected form. Please try again.")
    if not isinstance(data, dict):
        raise AIError("The AI answer was not in the expected form. Please try again.")
    return data


def generate_json(prompt, system=None, history=None, max_output_tokens=4096):
    """Like generate(), but returns a parsed dict."""
    return parse_json(generate(prompt, system=system, history=history, json_mode=True,
                               max_output_tokens=max_output_tokens))


def check_connection():
    """Used by the `flask ai-check` command and the settings page: returns (ok, message)."""
    try:
        answer = generate("Reply with the single word: ready", max_output_tokens=256)
        return True, f"Gemini answered: {clip(answer, 60)}"
    except AIError as e:
        return False, str(e)
