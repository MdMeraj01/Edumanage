"""Gemini client for EduManage.

Plain HTTPS calls with `requests` (no extra SDK to install). Everything that talks to Gemini goes through
`generate()` / `generate_json()`, so the key, the model name, timeouts and error messages live in one place.

Rules this module follows:
* The API key is sent in a header and never written to a log or shown on screen.
* No sampling settings (temperature, top_p, top_k) are sent: newer Gemini models refuse them.
* Every error becomes an `AIError` whose message is safe to show to the person using the app.
"""
import json
import logging
import re

import requests
from flask import current_app

log = logging.getLogger(__name__)

API_ROOT = "https://generativelanguage.googleapis.com/v1beta/models"


class AIError(Exception):
    """Something went wrong with the AI. `str(error)` is written for the person using the app."""


class AIInputError(AIError):
    """The person asked for something we cannot do (empty question, nothing to work with). Shown as HTTP 400."""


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


# ------------------------------------------------------------------ low level call
def _post(model, payload, timeout, key):
    return requests.post(f"{API_ROOT}/{model}:generateContent", json=payload, timeout=timeout,
                         headers={"x-goog-api-key": key, "Content-Type": "application/json"})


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


def generate(prompt, system=None, history=None, json_mode=False, max_output_tokens=4096):
    """Ask Gemini and return the answer text.

    prompt   -- the new user message (a string)
    system   -- instructions that frame the whole job (role, rules, language)
    history  -- earlier turns as [{"role": "user" | "model", "text": "..."}], oldest first
    json_mode -- ask for a JSON answer (use generate_json to also parse it)

    `max_output_tokens` is generous on purpose: newer models spend part of this budget on thinking, and a small
    number can leave nothing for the visible answer. Keep answers short through the prompt instead.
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

    last_problem = None
    for index, model in enumerate(models):
        has_fallback = index + 1 < len(models)
        try:
            try:
                resp = _post(model, payload, timeout, key)
            except requests.ConnectionError:
                if has_fallback:
                    raise
                resp = _post(model, payload, timeout, key)
            if resp.status_code >= 500 and not has_fallback:              # Google had a hiccup: one more try
                resp = _post(model, payload, timeout, key)
        except requests.Timeout:
            if has_fallback:
                log.warning("Gemini model %s timed out, trying %s", model, models[index + 1])
                last_problem = "timeout"
                continue
            raise AIError("The AI took too long to answer. Please try again.")
        except requests.RequestException as exc:
            if has_fallback:
                log.warning("Gemini model %s failed (%s), trying %s", model, type(exc).__name__, models[index + 1])
                last_problem = "network"
                continue
            log.warning("Gemini request failed (network)", exc_info=True)
            raise AIError("Could not reach the AI service. Check the internet connection and try again.")

        status = resp.status_code
        if status == 200:
            try:
                return _extract_text(resp.json())
            except ValueError:
                raise AIError("The AI sent an answer that could not be read. Please try again.")
        if (status in (404, 429) or status >= 500) and has_fallback:
            log.warning("Gemini model %s returned HTTP %s, trying %s", model, status, models[index + 1])
            last_problem = status
            continue
        last_problem = status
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
