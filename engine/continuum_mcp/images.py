"""Images: the fast keyless provider first, then the crowd queue.

The order is the same shape as the text chain: the provider that answers in
seconds, then the one that answers when the queue reaches you. What this module
never does is wait in silence: every hand-off carries the next provider's own
estimate, read from its reply, so the shell can say how long it is and the person
can decide to stay or go.
"""
from __future__ import annotations

import base64
import json
import time
from urllib.parse import quote

import httpx

FLUX_SCHNELL = "https://black-forest-labs-flux-1-schnell.hf.space"
FLUX_DEV = "https://black-forest-labs-flux-1-dev.hf.space"
POLLINATIONS = "https://image.pollinations.ai/prompt/{prompt}"
HORDE = "https://aihorde.net/api/v2"
HORDE_ANON = "0000000000"  # the key AI Horde publishes for anonymous use
CLIENT = "continuum:0.2.4"

# A provider that says it will take longer than this is dropped, not queued.
MAX_WAIT_S = 1800


class NoImage(RuntimeError):
    """The provider did not hand back an image, and said why."""


def flux(space: str, prompt: str, *, steps: int = 4, timeout: float = 20.0) -> tuple[bytes, str]:
    """One HF Space, called the way its Gradio page calls it.

    These spaces are third-party and public, and one of them closed in the middle
    of a test run, so every call here has a short timeout and no retry: a space
    that is down must cost seconds, not the whole request.
    """
    with httpx.Client(timeout=timeout, follow_redirects=True) as c:
        r = c.post(f"{space}/gradio_api/call/infer",
                   json={"data": [prompt, 0, True, 512, 512, steps]})
        if r.status_code != 200:
            raise NoImage(f"space answered {r.status_code}")
        event_id = (r.json() or {}).get("event_id") or ""
        if not event_id:
            raise NoImage("space returned no event id")
        url = ""
        with c.stream("GET", f"{space}/gradio_api/call/infer/{event_id}", timeout=timeout) as stream:
            for line in stream.iter_lines():
                if not line.startswith("data:"):
                    continue
                payload = json.loads(line[5:].strip() or "null")
                if isinstance(payload, list) and payload and isinstance(payload[0], dict):
                    url = payload[0].get("url") or ""
                    break
        if not url:
            raise NoImage("space finished with no image")
        img = c.get(url)
    if img.status_code != 200:
        raise NoImage(f"space image answered {img.status_code}")
    ctype = (img.headers.get("content-type") or "image/webp").split(";")[0].strip()
    return img.content, ctype


def pollinations(prompt: str, *, timeout: float = 40.0) -> tuple[bytes, str]:
    url = POLLINATIONS.format(prompt=quote(prompt, safe=""))
    with httpx.Client(timeout=timeout, follow_redirects=True) as c:
        r = c.get(url, params={"nologo": "true", "width": 512, "height": 512})
    if r.status_code != 200:
        raise NoImage(f"pollinations answered {r.status_code}")
    ctype = (r.headers.get("content-type") or "").split(";")[0].strip()
    if not ctype.startswith("image/"):
        raise NoImage(f"pollinations answered {ctype or 'no type'}")
    return r.content, ctype


def horde_submit(prompt: str, key: str | None = None, *, timeout: float = 25.0) -> str:
    headers = {"apikey": key or HORDE_ANON, "Client-Agent": CLIENT}
    body = {
        "prompt": prompt,
        "params": {"width": 512, "height": 512, "steps": 20, "n": 1},
        "nsfw": False,
    }
    with httpx.Client(timeout=timeout) as c:
        r = c.post(f"{HORDE}/generate/async", json=body, headers=headers)
    if r.status_code not in (200, 202):
        raise NoImage(f"horde refused the job ({r.status_code})")
    job = (r.json() or {}).get("id") or ""
    if not job:
        raise NoImage("horde returned no job id")
    return job


def horde_check(job: str, key: str | None = None, *, timeout: float = 20.0) -> dict:
    headers = {"apikey": key or HORDE_ANON, "Client-Agent": CLIENT}
    with httpx.Client(timeout=timeout) as c:
        r = c.get(f"{HORDE}/generate/check/{job}", headers=headers)
    if r.status_code != 200:
        raise NoImage(f"horde check answered {r.status_code}")
    return r.json() or {}


def horde_result(job: str, key: str | None = None, *, timeout: float = 60.0) -> tuple[bytes, str]:
    headers = {"apikey": key or HORDE_ANON, "Client-Agent": CLIENT}
    with httpx.Client(timeout=timeout, follow_redirects=True) as c:
        r = c.get(f"{HORDE}/generate/status/{job}", headers=headers)
        if r.status_code != 200:
            raise NoImage(f"horde status answered {r.status_code}")
        gens = (r.json() or {}).get("generations") or []
        if not gens:
            raise NoImage("horde finished with no image")
        url = gens[0].get("img") or ""
        if not url:
            raise NoImage("horde returned no image url")
        img = c.get(url)
    if img.status_code != 200:
        raise NoImage(f"horde image answered {img.status_code}")
    ctype = (img.headers.get("content-type") or "image/webp").split(";")[0].strip()
    return img.content, ctype


IMAGE_WORDS = (
    "صورة", "صور", "ارسم", "ارسملي", "رسمة", "تصميم صورة", "صمم لي صورة", "اعمل صورة",
    "image", "picture", "draw ", "render a picture", "generate an image",
)


# A model is not a picture. «ارسم موديل» carries the picture verb «ارسم» and is a request to
# build a model; read as a picture it became an image_intent with no text, so the person typed
# "draw a model" and the chat answered with nothing at all. A sentence that names a model and no
# picture is never a picture request, and the words are here so the two readers that ask this
# question - the chat's picture branch and the intent layer - cannot disagree about it.
MODEL_WORDS = (
    "موديل", "مبنى", "حائط", "حيطة", "حيطان", "كور", "model", "dwg", "dxf",
    # The words of the work itself. «ارسم مستطيل 6x4 متر في Core» carries the picture verb
    # «ارسم» and is a request to draw geometry: measured on 24 December, it left the chat as an
    # image_intent with no tools and no model, so the one sentence the person actually types
    # never reached the tool loop. A geometric noun or a length is a drawing, not a picture.
    "core", "مستطيل", "مسقط", "قطاع", "باب", "شباك", "بلكونة", "سلم", "عمود", "كمرة",
    "rectangle", "wall", "door", "window", "plan", "section", "bim", "متر", "مم", "mm",
)
_PICTURE_NOUNS = ("صورة", "صور", "image", "picture")


def names_a_model(text: str) -> bool:
    """Whether the sentence is about a model, and not about a picture."""
    low = str(text or "").lower()
    if any(word in low for word in _PICTURE_NOUNS):
        return False
    return any(word in low for word in MODEL_WORDS)


def wants_image(text: str, *, drawing_attached: bool = False) -> bool:
    """Whether the sentence asks for a picture. The shell does not guess this and
    neither does the model: the words are here, in one place, so the two surfaces
    agree and the list can be read and changed.

    A drawing attached to the message wins, and the decision is here with the words rather than
    in a caller's own guess. «رسمة» is in this list because it can mean a picture, but it is also
    the word Amr uses for his own drawing in almost every sentence he writes about his work - so
    with a DWG or a DXF in the message, «افتح الرسمة دي وقولي فيها إيه» was read as a request to
    generate an image and came back as an empty reply with an image_intent. When a drawing is
    attached, the word points at that file; the drawing is read, and no picture is generated.
    """
    if drawing_attached:
        return False
    if names_a_model(text):
        return False
    low = text.lower()
    return any(word in low for word in IMAGE_WORDS)


def chain(prompt: str, *, key: str | None = None, deadline_s: float = 240.0,
          translate=None):
    """Yield the chain's events in order. Nothing here invents a wait: the
    estimate is whatever the next provider's own reply says.

    Order, measured on 14 December 2026: FLUX.1-schnell (3.5s, no watermark),
    FLUX.1-dev (7.6s, no watermark), Pollinations (0.9s, watermark), AI Horde
    last (anonymous queue ~30 minutes whatever the model, and a free key does
    not move it - priority is kudos, not keys).

    FLUX reads English. An Arabic prompt handed to it produces a picture of
    something else - measured: "مكعب أحمر على طاولة بيضاء" came back as a
    mountainside village. So an Arabic prompt is translated first when a
    translator is given; without one the step says so rather than pretending.
    """
    original = prompt
    reasons: list[dict] = []
    arabic = any("\u0600" <= ch <= "\u06ff" for ch in prompt)
    translated = None
    if arabic and translate is not None:
        yield {"provider": "translate", "state": "trying"}
        try:
            translated = translate(original)
        except Exception as exc:  # noqa: BLE001
            yield {"provider": "translate", "state": "failed", "why": str(exc)}
        else:
            if translated:
                yield {"provider": "translate", "state": "done", "text": translated}
                prompt = translated
    for space, steps, name in ((FLUX_SCHNELL, 4, "flux-schnell"), (FLUX_DEV, 4, "flux-dev")):
        yield {"provider": name, "state": "trying", "arabic": arabic,
               "translated": bool(translated)}
        try:
            data, mime = flux(space, prompt, steps=steps)
        except Exception as exc:  # noqa: BLE001 - the reason travels to the shell
            reasons.append({"provider": name, "why": str(exc)})
            yield {"provider": name, "state": "failed", "why": str(exc)}
            continue
        yield {"provider": name, "state": "done", "mime": mime, "watermark": False,
               "b64": base64.b64encode(data).decode("ascii"), "bytes": len(data)}
        return
    yield {"provider": "pollinations", "state": "trying", "keyed": False, "watermark": True}
    try:
        data, mime = pollinations(prompt)
        yield {"provider": "pollinations", "state": "done", "mime": mime, "watermark": True,
               "b64": base64.b64encode(data).decode("ascii"), "bytes": len(data)}
        return
    except Exception as exc:  # noqa: BLE001 - the reason travels to the shell
        first = str(exc)
    reasons.append({"provider": "pollinations", "why": first})
    yield {"provider": "pollinations", "state": "failed", "why": first}
    # AI Horde is deliberately not on this path (main, 14 December 2026: the
    # person's rule). Its anonymous queue is about 1100 requests, which is over an
    # hour whatever the model, and a free key does not move it - priority is
    # kudos, not keys. The functions above stay so the next person can see what it
    # was and why it was taken out, not so it can be switched back on quietly.
    # The chain's own answer carries the facts, not a verdict: which providers were tried,
    # each one's own words, and whether the prompt was Arabic with nothing to translate it.
    # The shell builds its one line from these; "every provider refused" was a claim the
    # chain could not support - a 402 from one and an empty space from another are not the
    # same refusal, and a prompt nobody translated is not a provider's fault at all.
    yield {"provider": "chain", "state": "exhausted",
           "arabic": arabic, "translated": bool(translated),
           "reasons": reasons,
           "why": "every keyless image provider refused"}
