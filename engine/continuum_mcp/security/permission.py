"""Explicit-permission gate. Default deny: nothing automates until the user says the word.

The automation setting is one record with two scopes, the project and a single chat, and the
narrower one wins. It is the person's own setting: only their words, or the app's settings
surface, may write it, and it can be changed at any moment. Everything downstream reads this
record, so there is not a second gate beside it.
"""
from __future__ import annotations
import json, time
from pathlib import Path
from typing import NamedTuple

GRANT_WORDS = {"automatic", "automatically", "اوتوماتيك", "أوتوماتيك", "تلقائي", "اتوماتيك"}

# The two surfaces that may change the setting. A connected client, a tool call and the MCP
# surface are deliberately not on this list: a client that can write the approval record makes
# every gate below it optional.
AUTOMATION_SURFACES = ("person_words", "settings")

# The same two surfaces may grant a scope, for the same reason. `person_words` means the person
# said it and the words are checked against GRANT_WORDS; `settings` means the person pressed the
# app's own approval, which is what `set_automation` already accepts without words. A desktop
# client reaches the engine over HTTP, so without the settings surface a person using the app
# could never grant anything - the arena screen was refused forever for exactly that reason.
GRANT_SURFACES = AUTOMATION_SURFACES

# Matched as whole words: "مشروع" contains "مش", and a substring test would read "for the project"
# as a refusal.
_NEGATIONS = ("مش", "متبقاش", "بدون", "no", "not", "don't", "dont")
_CHAT_WORDS = ("chat", "شات", "الشات", "المحادثة")
_PROJECT_WORDS = ("project", "مشروع", "المشروع")


class PermissionDenied(RuntimeError): pass


# The words the setting is about. His own messages carry these, and they are the reason a phrase
# counts as a request at all: a sentence about something else must not be read as one.
# Stems are written after normalisation (final alef-hamza becomes a plain alef, ى becomes ي).
_AUTOMATION_STEMS = ("اوتومات", "تلقاي", "automatic")
_AUTOMATION_TOKENS = ("auto", "automatically", "automatic")
_APPROVAL_STEMS = ("موافق", "approval")
# Whole words. "شغل" is left out on purpose: it is his ordinary word for work.
_SET_TOKENS = ("اعملها", "اعمله", "اعمل", "اتعمل", "تتعمل", "يتعمل", "خليها", "خليه", "خلي",
               "نخلي", "خليهم", "فعل", "فعله", "فعلي", "enable")
# "turn" and "switch" are not on/off by themselves: "turn off" must not read as turning it on.
_SET_PHRASES = ("ما تستناش", "متستناش", "ما تستني", "من غير ما تستني", "بدون ما تستني",
                "من غير موافق", "بدون موافق", "turn on", "switch on", "make it", "set it",
                "make automatic", "set automatic", "go automatic")
_CLEAR_TOKENS = ("شيل", "تشيل", "نشيل", "الغي", "الغيه", "الغيها", "اقفل", "اقفله", "قفل", "وقف", "اوقف",
                 "توقف", "بلاش", "بطل", "متبقاش", "remove", "stop", "disable", "cancel", "off")
_NEGATIONS = ("مش", "مفيش", "no", "not", "dont", "never")
_PROJECT_STEMS = ("مشروع", "project")
_CHAT_STEMS = ("شات", "محادث", "chat", "conversation")

# One line per phrase that was not understood, in the data directory beside the record it did not
# change. This file is how the list of understood phrasings grows.
UNMATCHED_LOG_NAME = "automation_unmatched.log"

QUESTION = ("مش متأكد تحبها أوتوماتيك للمشروع كله، ولا للشات ده بس؟ "
            "قولها بأي صيغة وأنا أظبطها.")


class AutomationAsk(NamedTuple):
    """What his words meant, or the question to ask when they did not say."""
    understood: bool
    phrase: str
    automatic: bool = False
    chat_id: str | None = None
    question: str = ""


def _normalise(text: str) -> str:
    text = (text or "").lower().replace("\u0640", "")
    for a, b in (("\u0623", "\u0627"), ("\u0625", "\u0627"), ("\u0622", "\u0627"),
                 ("\u0671", "\u0627"), ("\u0649", "\u064a"), ("\u0626", "\u064a"),
                 ("\u0624", "\u0648")):
        text = text.replace(a, b)
    cleaned = "".join(ch if (ch.isalnum() or ch.isspace()) else " " for ch in text)
    return " ".join(cleaned.split())


def _has_any(text: str, tokens=(), stems=(), phrases=()) -> bool:
    """`tokens` are whole words, `stems` match inside a word, `phrases` are word sequences."""
    if any(stem in text for stem in stems):
        return True
    if any(phrase in text for phrase in phrases):
        return True
    return any(token in text.split() for token in tokens)


def is_automation_phrase(text: str) -> bool:
    """Whether the words are about the automation setting at all."""
    text = _normalise(text)
    return (_has_any(text, _AUTOMATION_TOKENS, _AUTOMATION_STEMS)
            or any(stem in text for stem in _APPROVAL_STEMS))


def read_automation_words(text: str, *, chat_id: str | None = None) -> AutomationAsk | None:
    """His own words, read. None when the message is not about the setting at all.

    Understood phrases name a direction (on or off) and, when they name a scope, one scope. The
    scope he does not name is the chat he is typing in. Everything else is a question, never a
    guess: a phrase that names both scopes, or both on and off, or neither, comes back
    `understood=False` with a question naming the two scopes.
    """
    phrase = (text or "").strip()
    if not phrase:
        return None
    normalised = _normalise(phrase)
    if not is_automation_phrase(phrase):
        return None

    sets = _has_any(normalised, _SET_TOKENS, (), _SET_PHRASES)
    clears = _has_any(normalised, _CLEAR_TOKENS)
    # Negations are whole words here, never stems: "مشروع" contains "مش", and a substring test
    # would read "for the project" as a refusal.
    negated = _has_any(normalised, _NEGATIONS)
    names_project = any(stem in normalised for stem in _PROJECT_STEMS)
    names_chat = any(stem in normalised for stem in _CHAT_STEMS)

    def ask() -> AutomationAsk:
        return AutomationAsk(understood=False, phrase=phrase, chat_id=chat_id, question=QUESTION)

    if names_project and names_chat:
        return ask()
    if sets and (clears or negated):
        return ask()
    if negated and clears:
        # "مش عايز تشيل": a double negative. Asking is the only honest reading.
        return ask()

    scope = None if names_project else chat_id
    if sets:
        return AutomationAsk(understood=True, phrase=phrase, automatic=True, chat_id=scope)
    if clears or negated:
        return AutomationAsk(understood=True, phrase=phrase, automatic=False, chat_id=scope)
    if any(stem in normalised for stem in _APPROVAL_STEMS) and any(stem in normalised for stem in _AUTOMATION_STEMS):
        # "الموافقه تلقائي": he is naming the state he wants, and nothing points the other way.
        # A bare "اوتوماتيك" is not this: that one asks.
        return AutomationAsk(understood=True, phrase=phrase, automatic=True, chat_id=scope)
    return ask()


#: What each scope covers, in words a settings screen can show without translating anything. A
#: grant that spends money has to say so on the screen where it can be taken back.
GRANT_DESCRIPTIONS = {
    "automation.model_call": {
        "covers": "model calls: every arena, panel, discussion and chain run that asks a provider",
        "spends": True,
        "spends_says": ("each call is billed by the provider to the key stored on this machine; "
                        "tokens are counted in every run record and no dollar figure is claimed"),
    },
}


class PermissionGate:
    def __init__(self, path: Path, runlog=None):
        self.path = Path(path)
        self.runlog = runlog

    def _read(self) -> dict:
        if not self.path.exists(): return {}
        try: return json.loads(self.path.read_text(encoding="utf-8"))
        except Exception: return {}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    def _log(self, event: dict) -> None:
        if self.runlog is not None:
            self.runlog.append(event)

    # -- the automation setting -------------------------------------------
    def set_automation(self, *, automatic: bool, surface: str, chat_id: str | None = None,
                       user_words: str = "", issued_by: str = "person") -> dict:
        """Write the setting for the project, or for one chat. Only the two surfaces may."""
        if surface not in AUTOMATION_SURFACES:
            self._log({"event": "automation_refused", "surface": surface, "chat_id": chat_id,
                       "reason": "only the person's own words or the settings surface may change this"})
            raise PermissionDenied(
                "Refusing to change the automation setting from %r: only the person's own words "
                "or the app's settings surface may set it." % (surface,))
        if surface == "person_words":
            if not is_automation_phrase(user_words):
                raise PermissionDenied("Refusing to grant: the user has not said 'automatic' for this scope.")
        record = {"automatic": bool(automatic), "surface": surface,
                  "words": (user_words or "").strip(), "issued_by": issued_by,
                  "granted_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
        data = self._read()
        automation = data.setdefault("automation", {})
        if chat_id:
            automation.setdefault("chats", {})[str(chat_id)] = record
        else:
            automation["project"] = record
        self._write(data)
        self._log({"event": "automation_set", "scope": "chat" if chat_id else "project",
                   "chat_id": chat_id, "automatic": bool(automatic), "surface": surface})
        return record

    def clear_automation(self, *, surface: str, chat_id: str | None = None) -> bool:
        if surface not in AUTOMATION_SURFACES:
            self._log({"event": "automation_refused", "surface": surface, "chat_id": chat_id,
                       "reason": "only the person's own words or the settings surface may change this"})
            raise PermissionDenied(
                "Refusing to change the automation setting from %r: only the person's own words "
                "or the app's settings surface may set it." % (surface,))
        data = self._read()
        automation = data.get("automation") or {}
        removed = False
        if chat_id:
            removed = (automation.get("chats") or {}).pop(str(chat_id), None) is not None
        elif "project" in automation:
            automation.pop("project"); removed = True
        self._write(data)
        if removed:
            self._log({"event": "automation_cleared", "scope": "chat" if chat_id else "project",
                       "chat_id": chat_id, "surface": surface})
        return removed

    def automation_record(self, chat_id: str | None = None) -> dict | None:
        """The record that applies here. A chat setting is narrower than the project setting."""
        automation = self._read().get("automation") or {}
        if chat_id and str(chat_id) in (automation.get("chats") or {}):
            return {"scope": "chat", "chat_id": str(chat_id), **automation["chats"][str(chat_id)]}
        if automation.get("project"):
            return {"scope": "project", **automation["project"]}
        return None

    def automation_allowed(self, chat_id: str | None = None) -> bool:
        record = self.automation_record(chat_id)
        return bool(record and record.get("automatic"))

    @property
    def unmatched_log(self) -> Path:
        return self.path.parent / UNMATCHED_LOG_NAME

    def note_unmatched(self, asked: "AutomationAsk") -> Path:
        """One line per phrase that was not understood: when, where, and exactly what he typed."""
        line = "%s | chat=%s | %s\n" % (
            time.strftime("%Y-%m-%dT%H:%M:%S%z"), asked.chat_id or "-",
            asked.phrase.replace("\n", "\\n"))
        self.unmatched_log.parent.mkdir(parents=True, exist_ok=True)
        with self.unmatched_log.open("a", encoding="utf-8") as handle:
            handle.write(line)
        self._log({"event": "automation_phrase_unmatched", "phrase": asked.phrase,
                   "chat_id": asked.chat_id})
        return self.unmatched_log

    def automation_records(self) -> dict:
        """The raw record, for the settings surface to show the person what is set."""
        automation = self._read().get("automation") or {}
        return {"project": automation.get("project"), "chats": automation.get("chats") or {}}

    def describe_automation(self, chat_id: str | None = None) -> dict:
        return {"record": self.automation_record(chat_id),
                "allowed": self.automation_allowed(chat_id),
                "surfaces": list(AUTOMATION_SURFACES)}

    # -- scope grants (model calls and the other automations) --------------
    def grant(self, scope: str, *, user_words: str, issued_by: str = "user") -> dict:
        if scope == "automation.execute":
            # One source of truth: this is not a scope, and a scope grant must not open it.
            raise PermissionDenied(
                "automation.execute is not a scope grant. It is the automation setting, set by the "
                "person's own words or from the app's settings surface (set_automation).")
        words = (user_words or "").strip().lower()
        if not any(w in words.split() or w == words for w in GRANT_WORDS):
            raise PermissionDenied("Refusing to grant: the user has not said 'automatic' for this scope.")
        data = self._read()
        data[scope] = {"issued_by": issued_by, "granted_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "words": user_words.strip()}
        self._write(data)
        return data[scope]

    def grant_scope(self, scope: str, *, surface: str, user_words: str = "", confirmed: bool = False,
                    issued_by: str = "person") -> dict:
        """Grant a scope from one of the two surfaces that may: the person's words, or their click.

        `person_words` goes through `grant()` unchanged, so the 'automatic' word is still required.
        `settings` needs `confirmed=True`, which is the caller saying the person pressed the app's own
        approval - the same trust `set_automation(surface="settings")` already extends to the setting.
        Any other surface is refused, and the refusal is logged.
        """
        if scope == "automation.execute":
            raise PermissionDenied(
                "automation.execute is not a scope grant. It is the automation setting, set by the "
                "person's own words or from the app's settings surface (set_automation).")
        if surface not in GRANT_SURFACES:
            self._log({"event": "grant_refused", "scope": scope, "surface": surface,
                       "reason": "only the person's own words or the settings surface may grant a scope"})
            raise PermissionDenied(
                "Refusing to grant %r from %r: only the person's own words or the app's settings "
                "surface may grant a scope." % (scope, surface))
        if surface == "person_words":
            record = self.grant(scope, user_words=user_words, issued_by=issued_by)
            self._log({"event": "permission_granted", "scope": scope, "surface": surface})
            return record
        if not confirmed:
            self._log({"event": "grant_refused", "scope": scope, "surface": surface,
                       "reason": "the settings surface must carry an explicit confirmation"})
            raise PermissionDenied(
                "Refusing to grant %r from the settings surface without an explicit confirmation."
                % (scope,))
        data = self._read()
        record = {"issued_by": issued_by, "granted_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                  "words": (user_words or "").strip(), "surface": "settings"}
        data[scope] = record
        self._write(data)
        self._log({"event": "permission_granted", "scope": scope, "surface": "settings"})
        return record

    def revoke_scope(self, scope: str, *, surface: str, confirmed: bool = False) -> bool:
        """Take a scope back. Same two surfaces, same rule: a client cannot revoke what it cannot grant."""
        if scope == "automation.execute":
            raise PermissionDenied(
                "automation.execute is the automation setting; clear it with clear_automation, not here.")
        if surface not in GRANT_SURFACES:
            self._log({"event": "revoke_refused", "scope": scope, "surface": surface})
            raise PermissionDenied(
                "Refusing to revoke %r from %r: only the person's own words or the app's settings "
                "surface may change a grant." % (scope, surface))
        if surface == "settings" and not confirmed:
            raise PermissionDenied(
                "Refusing to revoke %r from the settings surface without an explicit confirmation." % (scope,))
        removed = self.revoke(scope)
        self._log({"event": "permission_revoked", "scope": scope, "surface": surface, "removed": removed})
        return removed

    def revoke(self, scope: str) -> bool:
        data = self._read()
        if scope not in data: return False
        del data[scope]; self._write(data)
        return True

    def is_allowed(self, scope: str) -> bool:
        if scope == "automation.execute":
            return self.automation_allowed()
        return scope in self._read()

    def require(self, scope: str, *, chat_id: str | None = None) -> None:
        if scope == "automation.execute":
            if not self.automation_allowed(chat_id):
                self._log({"event": "permission_denied", "scope": scope, "chat_id": chat_id,
                           "reason": "the automation setting is off for this scope"})
                raise PermissionDenied(
                    "The automation setting is off. Nothing runs without the user turning it on, "
                    "in their own words or from the settings surface.")
            return
        if not self.is_allowed(scope):
            self._log({"event": "permission_denied", "scope": scope,
                       "reason": "no explicit grant for this scope"})
            raise PermissionDenied(f"Scope {scope!r} is not granted. Nothing runs without the user's explicit 'automatic'.")

    def grants_view(self) -> list:
        """What is granted, in the shape a settings screen shows it: what it covers, whether it
        spends, and when it was given. The route that revokes it belongs to the HTTP layer, which
        adds it; this stays free of transport so one description serves every surface."""
        out = []
        for scope, record in self.describe().items():
            info = GRANT_DESCRIPTIONS.get(scope, {"covers": scope, "spends": False, "spends_says": ""})
            out.append({"scope": scope, "covers": info["covers"], "spends": info["spends"],
                        "spends_says": info["spends_says"],
                        "granted_at": record.get("granted_at"), "issued_by": record.get("issued_by")})
        return out

    def describe(self) -> dict:
        return {scope: {"granted_at": v.get("granted_at"), "issued_by": v.get("issued_by")}
                for scope, v in self._read().items() if scope != "automation"}
