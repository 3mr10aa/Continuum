"""Autodesk Platform Services (APS) client: auth, HTTP, OSS, Model Derivative,
Automation (Design Automation v3). Stdlib only.

Auth (first match wins):
  APS_ACCESS_TOKEN                 -> static bearer token (what the testing agent has)
  APS_CLIENT_ID + APS_CLIENT_SECRET -> 2-legged OAuth, auto-refreshed
Other env:
  APS_DA_REGION   us-east (default) | eu-west ...
  APS_DRY_RUN=1   no network; deterministic fake responses (for tests/CI)
"""
from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field

BASE = "https://developer.api.autodesk.com"
#: Design Automation refuses a 101st version of an appbundle.
APP_BUNDLE_VERSION_CAP = 100
SCOPES = "data:read data:write data:create bucket:read bucket:create code:all viewables:read"


class APSError(Exception):
    def __init__(self, status: int, method: str, url: str, body: str):
        self.status, self.body = status, body
        super().__init__(f"APS {method} {url} -> HTTP {status}: {body[:800]}")


@dataclass
class Response:
    status: int
    body: bytes
    headers: dict = field(default_factory=dict)

    def json(self):
        return json.loads(self.body.decode() or "null")


# ---------------------------------------------------------------- transport
class HttpTransport:
    def request(self, method, url, headers=None, body: bytes | None = None, timeout=120) -> Response:
        req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return Response(r.status, r.read(), dict(r.headers))
        except urllib.error.HTTPError as e:
            return Response(e.code, e.read(), dict(e.headers or {}))


class FakeTransport:
    """Deterministic in-memory APS for dry runs. Records every call in .calls."""

    def __init__(self):
        self.calls: list[tuple[str, str]] = []
        self.objects: dict[str, bytes] = {}
        self.workitems: dict[str, dict] = {}
        self.workitem_outputs: dict[str, dict[str, bytes]] = {}  # activity -> {localName: bytes}

    def request(self, method, url, headers=None, body=None, timeout=120) -> Response:
        self.calls.append((method, url))
        p = urllib.parse.urlparse(url)
        path = p.path

        def ok(obj, status=200):
            return Response(status, json.dumps(obj).encode())

        if path.endswith("/authentication/v2/token"):
            return ok({"access_token": "fake-token-for-tests-only", "expires_in": 3600})
        if p.netloc == "fake-s3":
            if method == "PUT":
                self.objects[path] = body or b""
                return ok({})
            return Response(200, self.objects.get(path, b""))
        if "/oss/v2/buckets" in path:
            if method == "POST" and path.endswith("/buckets"):
                return ok({"bucketKey": json.loads(body)["bucketKey"]})
            if path.endswith("/details"):
                return ok({"bucketKey": path.split("/")[-2]})
            if path.endswith("/signeds3upload"):
                key = path.split("/objects/")[1].rsplit("/", 1)[0]
                if method == "GET":
                    return ok({"uploadKey": "uk", "urls": [f"https://fake-s3/{key}"]})
                return ok({"objectId": f"urn:adsk.objects:os.object:{path.split('/')[4]}/{key}"})
            if path.endswith("/signeds3download"):
                key = path.split("/objects/")[1].rsplit("/", 1)[0]
                return ok({"url": f"https://fake-s3/{key}"})
            if "/signed" in path:
                key = path.split("/objects/")[1].rsplit("/", 1)[0]
                return ok({"signedUrl": f"https://fake-s3/{key}"})
        if "/modelderivative/" in path:
            if path.endswith("/job"):
                return ok({"result": "created", "urn": json.loads(body)["input"]["urn"]})
            if path.endswith("/manifest"):
                return ok({"status": "success", "progress": "complete", "derivatives": []})
            return ok({"data": {"metadata": [], "collection": []}})
        if "/da/" in path:
            tail = path.split("/v3", 1)[1]
            if tail == "/engines":
                return ok({"data": ["Autodesk.AutoCAD+25_1", "Autodesk.AutoCAD+24_3",
                                    "Autodesk.Revit+2026", "Autodesk.Revit+2025",
                                    "Autodesk.Inventor+2026", "Autodesk.3dsMax+2026",
                                    "Autodesk.Fusion+Latest"], "paginationToken": None})
            if tail == "/forgeapps/me":
                return ok("fakeNick")
            if tail.startswith("/workitems") and method == "POST":
                spec = json.loads(body)
                wid = uuid.uuid4().hex
                act = spec["activityId"].split(".", 1)[1].split("+")[0]
                for name, arg in spec["arguments"].items():
                    if isinstance(arg, dict) and arg.get("verb") == "put":
                        out = self.workitem_outputs.get(act, {}).get(name, b"{}")
                        self.objects[urllib.parse.urlparse(arg["url"]).path] = out
                self.workitems[wid] = {"id": wid, "status": "success",
                                       "reportUrl": "https://fake-s3/report.txt"}
                return ok({"id": wid, "status": "pending"})
            if tail.startswith("/workitems/"):
                return ok(self.workitems.get(tail.split("/")[2], {"status": "failedInstructions"}))
            if method == "GET":
                return Response(404, b'{"diagnostic":"not found"}')
            if tail.endswith("/aliases"):
                return ok({"id": json.loads(body)["id"], "version": 1})
            if tail in ("/appbundles", "/activities") or tail.endswith("/versions"):
                spec = json.loads(body)
                res = {"id": spec.get("id"), "version": 1}
                if "appbundles" in tail:
                    res["uploadParameters"] = {"endpointURL": "https://fake-s3/bundle", "formData": {"key": "k"}}
                return ok(res)
        return Response(404, json.dumps({"error": f"fake: no route {method} {path}"}).encode())


# ---------------------------------------------------------------- client
class APS:
    def __init__(self, transport=None):
        dry = os.environ.get("APS_DRY_RUN") == "1"
        self.transport = transport or (FakeTransport() if dry else HttpTransport())
        self.dry_run = isinstance(self.transport, FakeTransport)
        self._token, self._exp = os.environ.get("APS_ACCESS_TOKEN"), float("inf")
        if self.dry_run and not self._token:
            self._token = "fake-token"
        self.region = os.environ.get("APS_DA_REGION", "us-east")
        self._nickname = None

    # ---- auth
    def token(self) -> str:
        if self._token and time.time() < self._exp - 60:
            return self._token
        cid, sec = os.environ.get("APS_CLIENT_ID"), os.environ.get("APS_CLIENT_SECRET")
        if not (cid and sec):
            raise APSError(401, "AUTH", "-", "Set APS_ACCESS_TOKEN or APS_CLIENT_ID/APS_CLIENT_SECRET")
        basic = base64.b64encode(f"{cid}:{sec}".encode()).decode()
        r = self.transport.request("POST", f"{BASE}/authentication/v2/token",
                                   {"Authorization": f"Basic {basic}",
                                    "Content-Type": "application/x-www-form-urlencoded"},
                                   urllib.parse.urlencode({"grant_type": "client_credentials",
                                                           "scope": os.environ.get("APS_SCOPES", SCOPES)}).encode())
        if r.status != 200:
            raise APSError(r.status, "POST", "token", r.body.decode(errors="replace"))
        d = r.json()
        self._token, self._exp = d["access_token"], time.time() + d["expires_in"]
        return self._token

    # ---- http
    def call(self, method, path, json_body=None, raw: bytes | None = None, headers=None,
             auth=True, ok=(200, 201, 202, 204), retries=4):
        url = path if path.startswith("http") else BASE + path
        h = dict(headers or {})
        body = raw
        if json_body is not None:
            body = json.dumps(json_body).encode()
            h.setdefault("Content-Type", "application/json")
        for attempt in range(retries + 1):
            if auth:
                h["Authorization"] = f"Bearer {self.token()}"
            r = self.transport.request(method, url, h, body)
            if r.status in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(float(r.headers.get("Retry-After", 2 ** attempt)) if not self.dry_run else 0)
                continue
            if r.status not in ok:
                raise APSError(r.status, method, url, r.body.decode(errors="replace"))
            if not r.body:
                return None
            try:
                return r.json()
            except ValueError:
                return r.body
        raise AssertionError("unreachable")

    # ---- OSS
    def ensure_bucket(self, key: str, policy="transient"):
        try:
            return self.call("GET", f"/oss/v2/buckets/{key}/details")
        except APSError as e:
            if e.status != 404:
                raise
        return self.call("POST", "/oss/v2/buckets", {"bucketKey": key, "policyKey": policy}, ok=(200, 409))

    def upload(self, bucket: str, key: str, data: bytes) -> str:
        q = urllib.parse.quote(key, safe="")
        s = self.call("GET", f"/oss/v2/buckets/{bucket}/objects/{q}/signeds3upload?parts=1")
        self.call("PUT", s["urls"][0], raw=data, auth=False)
        done = self.call("POST", f"/oss/v2/buckets/{bucket}/objects/{q}/signeds3upload",
                         {"uploadKey": s["uploadKey"]})
        return done["objectId"]

    def download(self, bucket: str, key: str) -> bytes:
        q = urllib.parse.quote(key, safe="")
        s = self.call("GET", f"/oss/v2/buckets/{bucket}/objects/{q}/signeds3download")
        r = self.transport.request("GET", s["url"])
        if r.status != 200:
            raise APSError(r.status, "GET", s["url"], r.body.decode(errors="replace"))
        return r.body

    def signed_url(self, bucket: str, key: str, access="read", minutes=60) -> str:
        q = urllib.parse.quote(key, safe="")
        return self.call("POST", f"/oss/v2/buckets/{bucket}/objects/{q}/signed?access={access}",
                         {"minutesExpiration": minutes})["signedUrl"]

    # ---- Model Derivative
    @staticmethod
    def urn(object_id: str) -> str:
        return base64.urlsafe_b64encode(object_id.encode()).decode().rstrip("=")

    def translate(self, urn: str, fmt="svf2"):
        return self.call("POST", "/modelderivative/v2/designdata/job",
                         {"input": {"urn": urn}, "output": {"formats": [{"type": fmt, "views": ["2d", "3d"]}]}},
                         headers={"x-ads-force": "true"})

    def manifest(self, urn):
        return self.call("GET", f"/modelderivative/v2/designdata/{urn}/manifest")

    def properties(self, urn, guid=None):
        meta = self.call("GET", f"/modelderivative/v2/designdata/{urn}/metadata")
        views = meta["data"]["metadata"]
        if guid is None:
            if not views:
                return {"views": [], "note": "no views yet; check manifest"}
            guid = views[0]["guid"]
        props = self.call("GET", f"/modelderivative/v2/designdata/{urn}/metadata/{guid}/properties",
                          ok=(200, 202))
        return {"views": views, "guid": guid, "properties": props}

    # ---- Automation API (Design Automation v3)
    @property
    def da(self):
        return f"/da/{self.region}/v3"

    def nickname(self) -> str:
        if not self._nickname:
            self._nickname = self.call("GET", f"{self.da}/forgeapps/me")
        return self._nickname

    def engines(self) -> list[str]:
        out, token = [], None
        while True:
            d = self.call("GET", f"{self.da}/engines" + (f"?page={token}" if token else ""))
            out += d["data"]
            token = d.get("paginationToken")
            if not token:
                return out

    def _upsert(self, kind: str, spec: dict, alias="prod") -> dict:
        """Create kind (appbundles|activities) or add a version; then point alias at it."""
        sid = spec["id"]
        before = self.version_count(sid) if kind == "appbundles" else None
        try:
            res = self.call("POST", f"{self.da}/{kind}", spec)
        except APSError as e:
            if e.status != 409:
                raise
            body = {k: v for k, v in spec.items() if k != "id"}
            res = self.call("POST", f"{self.da}/{kind}/{sid}/versions", body)
        ver = res["version"]
        try:
            self.call("POST", f"{self.da}/{kind}/{sid}/aliases", {"id": alias, "version": ver})
        except APSError as e:
            if e.status != 409:
                raise
            self.call("PATCH", f"{self.da}/{kind}/{sid}/aliases/{alias}", {"version": ver})
        res["qualifiedId"] = f"{self.nickname()}.{sid}+{alias}"
        if before is not None:
            # Recorded on every upsert: when the count is unknown this says so, with the cap,
            # instead of leaving a caller to assume it started from zero.
            res["versionCheck"] = before
        return res

    def read_appbundle(self, bundle_id: str) -> dict:
        """Read an appbundle back, or say plainly that the read failed - never an empty answer.

        Measured 2026-12-11 against the live API: GET /da/us-east/v3/appbundles/{id} answers
        HTTP 400 {"id":["Cannot parse id."]} for the bare id, for the owner-qualified id, and for
        its /versions and /aliases paths. The list endpoint (GET /appbundles?limit=N) works, so a
        bundle can be proved to exist but not read. A caller must be able to tell "the endpoint
        refused" from "the bundle has nothing", which is why this returns readable: False with
        the status and the detail rather than {}.
        """
        attempts = []
        for candidate in (bundle_id, f"{self.nickname()}.{bundle_id}"):
            try:
                info = self.call("GET", f"{self.da}/appbundles/{candidate}")
                return {"readable": True, "id": candidate, "info": info}
            except APSError as error:
                attempts.append({"id": candidate, "status": error.status, "detail": str(error)[:300]})
        return {"readable": False, "attempts": attempts,
                "note": "APS refused the appbundle read-back; the version count is unknown, not zero"}

    def version_count(self, bundle_id: str) -> dict:
        """How many versions an appbundle has, or why that cannot be known.

        Design Automation caps an appbundle at 100 versions. Before adding a version a caller
        wants the current count so it can warn instead of discovering the cap as a failed
        upload. With the read-back refusing (see `read_appbundle`), the count is unknowable
        through this API, so this returns count: None with the reason and the cap, and a caller
        that ignores it is choosing to be surprised.
        """
        read = self.read_appbundle(bundle_id)
        if not read["readable"]:
            return {"count": None, "cap": APP_BUNDLE_VERSION_CAP, "reason": read["note"],
                    "detail": read["attempts"]}
        info = read["info"]
        versions = info.get("versions") if isinstance(info, dict) else None
        count = len(versions) if isinstance(versions, list) else None
        return {"count": count, "cap": APP_BUNDLE_VERSION_CAP,
                "reason": "" if count is not None else "the response carried no version list"}

    def upsert_appbundle(self, bundle_id: str, engine: str, zip_bytes: bytes, description=""):
        res = self._upsert("appbundles", {"id": bundle_id, "engine": engine, "description": description})
        up = res.get("uploadParameters")
        if up:
            body, ctype = _multipart(up["formData"], "file", f"{bundle_id}.zip", zip_bytes)
            self.call("POST", up["endpointURL"], raw=body, headers={"Content-Type": ctype},
                      auth=False, ok=(200, 201, 204))
        return res

    def upsert_activity(self, spec: dict, alias="prod"):
        return self._upsert("activities", spec, alias)

    def post_workitem(self, activity_qid: str, arguments: dict):
        """One POST for a WorkItem. Returns (status, payload); the caller records it.

        A 429 is retried: it created nothing. A 5xx, a timeout or a dropped connection
        may have created the WorkItem, so the answer is handed back as ambiguous and
        never retried here - `da_core.submit_once` turns that into SUBMISSION_UNKNOWN.
        Measured 2026-12-14 (audit F-20): the generic `call()` retried 5xx on this POST,
        and a retried POST is a second WorkItem.
        """
        url = f"{BASE}{self.da}/workitems"
        body = json.dumps({"activityId": activity_qid, "arguments": arguments}).encode()
        r = None
        for attempt in range(3):
            headers = {"Content-Type": "application/json",
                       "Authorization": f"Bearer {self.token()}"}
            r = self.transport.request("POST", url, headers, body)
            if r.status == 429 and attempt < 2:
                time.sleep(0 if self.dry_run else float(r.headers.get("Retry-After", 2 ** attempt)))
                continue
            break
        try:
            payload = r.json()
        except ValueError:
            payload = r.body.decode(errors="replace")
        return r.status, payload

    def workitem(self, wid: str) -> dict:
        return self.call("GET", f"{self.da}/workitems/{wid}")

    def wait_workitem(self, wid: str, timeout=900, poll=5) -> dict:
        t0 = time.time()
        while True:
            st = self.workitem(wid)
            if st["status"] not in ("pending", "inprogress"):
                if st.get("reportUrl"):
                    r = self.transport.request("GET", st["reportUrl"])
                    st["reportTail"] = r.body.decode(errors="replace")[-4000:]
                return st
            if time.time() - t0 > timeout:
                st["status"] = "timeoutWaiting"
                return st
            time.sleep(0 if self.dry_run else poll)


def _multipart(fields: dict, file_field: str, filename: str, data: bytes):
    b = uuid.uuid4().hex
    parts = []
    for k, v in fields.items():
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
                 f'Content-Type: application/octet-stream\r\n\r\n'.encode() + data + b"\r\n")
    parts.append(f"--{b}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={b}"
