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
    yield {"provider": "pollinations", "state": "failed", "why": first}
    try:
        job = horde_submit(prompt, key)
    except Exception as exc:  # noqa: BLE001
        yield {"provider": "horde", "state": "failed", "why": str(exc)}
        return
    try:
        check = horde_check(job, key)
    except Exception as exc:  # noqa: BLE001
        check = {}
        yield {"provider": "horde", "state": "queued", "job": job, "eta_s": None,
               "why": str(exc), "keyed": bool(key)}
    else:
        yield {"provider": "horde", "state": "queued", "job": job,
               "eta_s": check.get("wait_time"), "queue": check.get("queue_position"),
               "possible": check.get("is_possible"), "keyed": bool(key)}
    started = time.monotonic()
    while time.monotonic() - started < deadline_s:
        time.sleep(3.0)
        try:
            check = horde_check(job, key)
        except Exception:  # noqa: BLE001 - a failed poll is not a failed job
            continue
        if check.get("finished"):
            try:
                data, mime = horde_result(job, key)
            except Exception as exc:  # noqa: BLE001
                yield {"provider": "horde", "state": "failed", "why": str(exc)}
                return
            yield {"provider": "horde", "state": "done", "mime": mime,
                   "b64": base64.b64encode(data).decode("ascii"), "bytes": len(data)}
            return
        yield {"provider": "horde", "state": "waiting", "job": job,
               "eta_s": check.get("wait_time"), "queue": check.get("queue_position")}
    yield {"provider": "horde", "state": "timeout", "job": job,
           "why": f"the queue did not reach the job within {int(deadline_s)}s"}
