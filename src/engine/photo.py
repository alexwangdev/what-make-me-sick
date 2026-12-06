"""Log by photo (v2.1 spec feature 2): a photo becomes an editable meal *draft*, never a saved meal.

With a vision key configured (``ANTHROPIC_API_KEY`` / ``ANTHROPIC_AUTH_TOKEN`` / an ``ant auth login``
profile flagged by ``MYSICK_VISION=1``, plus the optional ``anthropic`` package), the photo is sent to
the Claude API once to name the foods and guess portions. Only the image and a fixed prompt are sent:
no diary data, no person name. Without a key nothing leaves the machine and the draft is blank for
manual entry. Either way the image is never written to the .rl file, and the draft is saved only
through ``confirm_draft``.
"""
from __future__ import annotations

import base64
import json
import os
from datetime import datetime

from .diary import load
from .diary_log import guess_meal_type, meal_warnings
from .queries import iso
from ..graph.store import Store

MODEL = "claude-opus-5-5"
AMOUNTS = ["taste", "small", "normal", "large"]
MEDIA_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
MAX_BYTES = 5 * 1024 * 1024
PRIVACY_NOTE = ("The photo is sent once to Anthropic's API to name the foods. No diary data or names are "
                "sent, the photo is not stored in your diary, and nothing is saved until you confirm.")

SCHEMA = {
    "type": "object",
    "properties": {
        "foods": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "food": {"type": "string"},
                    "amount": {"type": "string", "enum": AMOUNTS},
                    "ingredients": {"type": "array", "items": {"type": "string"}},
                    "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                },
                "required": ["food", "amount", "ingredients", "confidence"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["foods"],
    "additionalProperties": False,
}

PROMPT = ("List the distinct foods and drinks visible in this meal photo. For each: a short lowercase "
          "common name (e.g. 'shrimp dumplings'), the portion relative to a normal single serving "
          "(taste, small, normal, large), the likely main ingredients in lowercase (up to 6; leave empty "
          "if you cannot tell), and how confident you are in the identification. Name only what you can "
          "see; if nothing is food, return an empty list.")


def vision_available() -> bool:
    if os.environ.get("MYSICK_VISION", "").lower() in ("0", "off", "false", "no"):
        return False
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")
                or os.environ.get("MYSICK_VISION", "").lower() in ("1", "on", "true", "yes"))


def recognise(image: bytes, media_type: str) -> list[dict]:
    """One Claude API call: image in, food list out. Raises on API errors; the caller falls back."""
    import anthropic

    client = anthropic.Anthropic()
    response = client.beta.messages.create(
        model=MODEL,
        max_tokens=4000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": media_type,
                                         "data": base64.standard_b64encode(image).decode("ascii")}},
            {"type": "text", "text": PROMPT},
        ]}],
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("the vision model declined this photo")
    text = next(b.text for b in response.content if b.type == "text")
    return json.loads(text)["foods"]


def _decode(image) -> bytes:
    if isinstance(image, bytes):
        return image
    s = str(image)
    if s.startswith("data:"):
        s = s.split(",", 1)[1]
    return base64.b64decode(s)


def photo_draft(store: Store, image=None, media_type: str = "image/jpeg", person: str | None = None,
                at: str | datetime | None = None, recogniser=None) -> dict:
    """Return an editable draft. Never saves anything; never stores the image."""
    d = load(store)
    pid = d.resolve_person(person)
    at = datetime.fromisoformat(at) if isinstance(at, str) else (at or datetime.now().replace(second=0, microsecond=0))
    raw = _decode(image) if image else b""
    if len(raw) > MAX_BYTES:
        raise ValueError("photo is larger than 5 MB; take a smaller one")
    if media_type not in MEDIA_TYPES:
        raise ValueError(f"unsupported image type {media_type}")

    use = recogniser or (recognise if vision_available() else None)
    foods, parser, error = [], "manual (no vision key configured; nothing was sent)", None
    if use and raw:
        try:
            found = use(raw, media_type)
            parser = "vision (Claude API)" if recogniser is None else "vision"
            for f in found:
                name = f["food"].strip().lower()
                known = name in d.foods
                foods.append({"food": name, "amount": f.get("amount") if f.get("amount") in AMOUNTS else "normal",
                              "ingredients": d.foods[name] if known else [i.strip().lower() for i in f.get("ingredients", [])],
                              "known": known, "confidence": f.get("confidence", "low"),
                              "note": None if known else "new food: check the ingredients"})
        except Exception as ex:  # network, auth, refusal: degrade to manual entry
            parser, error = "manual (vision unavailable)", str(ex)[:200]
    draft = {"person": pid, "meal": {"at": iso(at), "meal_type": guess_meal_type(at), "foods": foods},
             "episode": None, "source_text": "logged from a photo", "parser": parser,
             "confirm_required": True, "image_stored": False, "privacy": PRIVACY_NOTE}
    if error:
        draft["error"] = error
    if foods:
        draft["warnings"] = meal_warnings(store, pid, foods)
    return draft
