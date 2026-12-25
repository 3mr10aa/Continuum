"""The application itself, as something a model can look at and be asked about.

The chat surface could read a drawing and build a model, and it could not answer the questions a
person actually asks about the program: "why is nothing happening", "what did the last report
say", "is my key saved", "what is in the log", "is the model even there". Every one of those is
answerable from files and objects this process already holds, so they belong in the tool
registry - not in a longer prompt, and not in a sentence a model invents.

What is here, and the rules it keeps:

* `reports` reads what the app wrote for the person: the report files in the data folder and the
  run records the panel and the arena wrote. Titles and questions in the list; the answers only
  when one report is asked for, so a listing costs a line per report.
* `log` reads the run log the Log page reads, and the engine's own stderr, in the same compacted
  shape the page draws. Secrets were already redacted when the rows were written.
* `settings` reads the running configuration. A secret is reported as set or not set, never as a
  value, and `hub_url` is treated the same way because the tree's own rule is that it never
  leaves the process.
* `settings.set` is the only writer, and it is not reachable by accident: the tool that wraps it
  goes through the approval gate first, the value is validated by the configuration class itself
  (so a range or a choice of two words is stated once, where it is declared), and the change is
  written to the overrides file the configuration reads at the next start. A key that is not on
  the `SETTABLE` list is refused with the list of what is, because a path or a permission changed
  from a chat message is how a person loses their work.
* `selfcheck` answers "is this app healthy" in one call: engine, model, keys, log errors, disk,
  version, reports, voice. Each check carries one plain Arabic sentence, and so does the whole
  answer, because the person reading it is not reading JSON.

Every result carries `said`: one plain Arabic line that says what the result means to a person.
The route uses it when a model calls a tool and then answers with nothing, so a tool turn is
never an empty bubble and never a wall of JSON.
"""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path

from . import __version__ as ENGINE_VERSION
from .config import (DEFAULT_MODELS_DIR, overrides_file, resolve_local_dir, settings)
from .local_runtime.manifest import model_rows
from .security.runlog import RunLog

# Settings a model may change, and what each one is for. Three kinds are deliberately absent: a
# path (moving the data folder from a chat message loses work), a secret (a key is written by the
# person through the window), and a permission (`filesystem_mode` and `allow_file_writes` widen
# what this process may do, and a tool that widens its own permissions is the defect every gate
# above it is written against).
SETTABLE = {
    "log_level": "how much the engine writes to its own log",
    "agent_model": "the model the local agent asks for; empty means the engine chooses",
    "agent_base_url": "where a local OpenAI-compatible server answers",
    "agent_timeout_seconds": "how long one agent call may take",
    "rollover_seconds": "how long the engine may spend rolling to the next model",
    "rollover_local_first": "whether the machine's own model is tried before any provider",
    "local_model": "which local model tier the app runs",
    "local_autostart": "whether the local weights are fetched at start-up",
    "local_idle_seconds": "how long the local model is kept in memory while the app is quiet",
    "local_threads": "how many CPU threads the local model may use; 0 means the engine chooses",
    "local_context": "the local model's context size; 0 means the engine's own pin",
    "local_gpu_layers": "how many layers go to the GPU; 0 means none",
    "code_mode_timeout_seconds": "how long a program the model writes may run",
    "code_mode_memory_mb": "how much memory that program may take",
    "code_mode_max_calls": "how many tool calls that program may make",
    "code_mode_max_output": "how much output it may return",
    "max_tool_steps": "how many tool rounds one request may take",
    "voice_terms_correct": "whether the engineering glossary is applied to a transcript",
    "retrieval_mode": "vector or hybrid retrieval",
}

# Reported as set or not set, never as a value.
PROTECTED = frozenset({"aps_client_secret", "hub_url"})

# The fields of a log row a person reads on the Log page, and the ones that matter in a
# diagnosis. A row's free text is not here: it can be a whole reply.
LOG_FIELDS = ("ts", "event", "provider", "model", "tool", "ok", "status", "reason", "scope",
              "state", "latency_ms", "chars_delivered", "steps", "run_id", "key")

ERROR_WORDS = ("error", "failed", "failure", "denied", "refused", "unavailable", "timeout",
               "crashed", "rejected", "exhausted")

MAX_REPORT_CHARS = 8000


def _json_file(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _one_line(text, limit: int = 200) -> str:
    return " ".join(str(text or "").split())[:limit]


def _first_user_text(messages) -> str:
    """The question a run was asked, from the messages the run stored."""
    for message in reversed(list(messages or [])):
        if isinstance(message, dict) and str(message.get("role")) == "user":
            return _one_line(message.get("content"), 300)
    return ""


def _stamp(row) -> str:
    return str((row or {}).get("ts") or (row or {}).get("created_at") or "")


class AppSurface:
    """One object a tool call builds, with the app's own objects handed to it.

    Everything it reads is a path the running application already knows: the session file names
    the data folder, the configuration names the run folder, and the key store and run log are the
    ones the server built once. Tests pass their own, which is why none of this is a global.
    """

    def __init__(self, settings_obj=None, *, key_store=None, run_log=None, permissions=None):
        self.settings = settings_obj if settings_obj is not None else settings
        self._keys = key_store
        self._run_log = run_log
        self._permissions = permissions

    # -- where the app keeps its own things --------------------------------
    def session_path(self) -> Path:
        return Path(str(getattr(self.settings, "api_session_path", "data/session.json")))

    def data_dir(self) -> Path:
        """The folder the launcher puts session.json and prefs.json in.

        The session path is the one path the engine is told, so its parent is the data folder. A
        source checkout that never set it falls back to the configured data directory rather than
        to a path beside the current working directory that nothing writes.
        """
        parent = self.session_path().parent
        if str(parent) in ("", "."):
            return Path(str(self.settings.data_dir))
        return parent

    def reports_dir(self) -> Path:
        # The shell writes one report per arena turn beside its prefs file, which sits in the same
        # folder as the session (package/launcher.ps1 names both).
        return self.data_dir() / "reports"

    def runs_dirs(self) -> list:
        """Where panel and arena records are: the configured folder, then the data folder.

        `runs_dir` is a relative default in a source checkout and a data-folder path in an
        install, and a relative path resolves against the working directory - which is the app
        folder for the launcher. Both are read, in that order, and a folder that is not there is
        simply not there; nothing is created by looking.
        """
        seen, out = set(), []
        for candidate in (Path(str(self.settings.runs_dir)), self.data_dir() / "runs"):
            key = str(candidate)
            if key not in seen:
                seen.add(key)
                out.append(candidate)
        return out

    def run_log(self) -> RunLog:
        if self._run_log is None:
            self._run_log = RunLog(Path(str(self.settings.run_log_dir)))
        return self._run_log

    def key_store(self):
        return self._keys

    # -- reports ------------------------------------------------------------
    def reports(self, limit: int = 20) -> dict:
        """What the app wrote for the person, newest first, without the answers.

        Two sources, because the app writes two kinds of report and a person calls both of them
        reports: the shell's own file per arena turn (`reports/*.json`), and the engine's run
        record per panel or arena request (`runs/<id>.json`). A file that will not parse is
        counted and named, never skipped in silence.
        """
        limit = max(1, min(200, int(limit or 20)))
        rows, unreadable, where = [], [], []

        folder = self.reports_dir()
        if folder.is_dir():
            where.append(str(folder))
            for path in sorted(folder.glob("*.json")):
                data = _json_file(path)
                if not isinstance(data, dict):
                    unreadable.append(path.name)
                    continue
                rows.append({"source": "report", "id": path.name,
                             "title": _one_line(data.get("title"), 120),
                             "when": str(data.get("ts") or "")[:19],
                             "question": _one_line(data.get("question"), 200),
                             "answer_chars": len(str(data.get("answer") or ""))})

        for folder in self.runs_dirs():
            if not folder.is_dir():
                continue
            where.append(str(folder))
            for path in folder.glob("*.json"):
                data = _json_file(path)
                if not isinstance(data, dict) or not data.get("run_id"):
                    continue
                outputs = [str((row or {}).get("output") or "") for row in data.get("results") or []]
                rows.append({"source": "run", "id": str(data.get("run_id")),
                             "title": _one_line(data.get("purpose"), 120) or "تشغيل من غير عنوان",
                             "when": str(data.get("created_at") or "")[:19],
                             "question": _first_user_text(data.get("messages")),
                             "status": str(data.get("status") or ""),
                             "models": len(data.get("models") or []),
                             "answer_chars": sum(len(output) for output in outputs)})

        rows.sort(key=lambda row: row["when"], reverse=True)
        shown = rows[:limit]
        if not rows:
            said = ("مفيش تقارير لسة. التقارير بتتكتب لما تشغّل الساحة أو لوحة الموديلات، "
                    f"وبتتحفظ في {self.reports_dir()}.")
        else:
            newest = shown[0]
            said = (f"فيه {len(rows)} تقرير، آخرهم «{newest['title']}»"
                    f"{(' بتاريخ ' + newest['when']) if newest['when'] else ''}.")
            if unreadable:
                said += f" و{len(unreadable)} ملف مش مقروء: {', '.join(unreadable[:3])}."
        return {"ok": True, "dirs": where, "count": len(rows), "unreadable": unreadable,
                "reports": shown, "said": said}

    def report(self, name: str) -> dict:
        """One report in full: a file name from `reports.list`, or a run id."""
        name = str(name or "").strip()
        if not name or name != Path(name).name:
            return {"ok": False, "said": "محتاج اسم تقرير من غير مسار (اسم الملف أو رقم التشغيل)."}
        stem = name[:-5] if name.lower().endswith(".json") else name

        path = self.reports_dir() / f"{stem}.json"
        data = _json_file(path) if path.is_file() else None
        if isinstance(data, dict) and not data.get("run_id"):
            answer = str(data.get("answer") or "")
            said = f"تقرير «{_one_line(data.get('title'), 80) or stem}»"
            said += f" بتاريخ {str(data.get('ts') or '')[:19]}." if data.get("ts") else "."
            return {"ok": True, "source": "report", "id": path.name,
                    "title": _one_line(data.get("title"), 200),
                    "when": str(data.get("ts") or "")[:19],
                    "question": str(data.get("question") or ""),
                    "answer": answer[:MAX_REPORT_CHARS],
                    "truncated": len(answer) > MAX_REPORT_CHARS,
                    "said": said}

        for folder in self.runs_dirs():
            candidate = folder / f"{stem}.json"
            record = _json_file(candidate) if candidate.is_file() else None
            if not isinstance(record, dict):
                continue
            answers = [{"model": str((row or {}).get("model") or ""),
                        "status": str((row or {}).get("status") or ""),
                        "output": str((row or {}).get("output") or "")[:MAX_REPORT_CHARS],
                        "error": str((row or {}).get("error") or "")}
                       for row in record.get("results") or []]
            arena = record.get("arena") or {}
            winner = (arena.get("judge") or {}).get("winner") or arena.get("best")
            said = f"تشغيل «{_one_line(record.get('purpose'), 80) or stem}»"
            said += f"، حالته {record.get('status')}" if record.get("status") else ""
            said += f"، والفايز {winner}." if winner else "."
            return {"ok": True, "source": "run", "id": str(record.get("run_id") or stem),
                    "title": _one_line(record.get("purpose"), 200),
                    "when": str(record.get("created_at") or "")[:19],
                    "status": str(record.get("status") or ""),
                    "question": _first_user_text(record.get("messages")),
                    "models": record.get("models") or [],
                    "answers": answers,
                    "winner": winner,
                    "said": said}

        known = ", ".join(str(row["id"]) for row in self.reports(limit=5)["reports"][:5])
        return {"ok": False,
                "said": f"مفيش تقرير بالاسم «{name}»." + (f" اللي موجود: {known}." if known else "")}

    # -- log ----------------------------------------------------------------
    def log_tail(self, lines: int = 50, source: str = "run") -> dict:
        """The newest rows of the log the Log page shows, or of the engine's own stderr."""
        lines = max(1, min(500, int(lines or 50)))
        source = str(source or "run").strip().lower()
        if source in ("engine", "stderr", "err"):
            return self._engine_log(lines)
        rows = [self._compact(row) for row in reversed(self.run_log().read(limit=lines))]
        said = (f"آخر {len(rows)} سطر من سجل التشغيل، أحدثهم «{rows[0]['event']}»"
                f"{(' في ' + rows[0]['ts']) if rows[0].get('ts') else ''}." if rows
                else "سجل التشغيل فاضي: مفيش أي حدث اتكتب لسة.")
        return {"ok": True, "source": "run", "count": len(rows), "lines": rows, "said": said}

    def log_search(self, query: str, limit: int = 20) -> dict:
        """Rows of the run log that contain these words, newest first."""
        query = str(query or "").strip()
        limit = max(1, min(200, int(limit or 20)))
        if not query:
            return {"ok": False, "said": "اكتب كلمة أدور عليها في السجل."}
        rows = [row for row in self.run_log().read(limit=5000)
                if query.lower() in json.dumps(row, ensure_ascii=False).lower()]
        picked = []
        for row in reversed(rows[-limit:]):
            compact = self._compact(row)
            compact["detail"] = _one_line(json.dumps(row, ensure_ascii=False), 240)
            picked.append(compact)
        said = (f"فيه {len(rows)} سطر فيه «{query}»، آخرهم {len(picked)} تحت." if rows
                else f"مفيش أي سطر في السجل فيه «{query}».")
        return {"ok": True, "query": query, "count": len(rows), "lines": picked, "said": said}

    def _engine_log(self, lines: int) -> dict:
        folder = self.data_dir()
        picked, where = [], []
        for name in ("engine.err.log", "engine.out.log"):
            path = folder / name
            if not path.is_file():
                continue
            where.append(str(path))
            try:
                text = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for line in text[-lines:]:
                if line.strip():
                    picked.append({"file": name, "line": line.strip()[:400]})
        said = (f"آخر {len(picked)} سطر من ملفات المحرّك في {folder}." if picked
                else f"مفيش ملف سجل للمحرّك في {folder} (engine.err.log / engine.out.log).")
        return {"ok": True, "source": "engine", "count": len(picked), "files": where,
                "lines": picked[-lines:], "said": said}

    @staticmethod
    def _compact(row: dict) -> dict:
        return {name: row[name] for name in LOG_FIELDS
                if name in row and row[name] not in (None, "", [])}

    # -- settings -----------------------------------------------------------
    def settings_view(self, key: str = "") -> dict:
        """The running configuration: values for what is not secret, set/not set for what is."""
        key = str(key or "").strip()
        fields = type(self.settings).model_fields
        if key:
            if key not in fields:
                return {"ok": False, "said": f"مفيش إعداد اسمه «{key}».",
                        "known": sorted(fields)}
            return {"ok": True, **self._one_setting(key), "said": self._setting_said(key)}

        values, protected = {}, {}
        for name in fields:
            if name in PROTECTED:
                protected[name] = "set" if getattr(self.settings, name, None) else "not set"
            else:
                values[name] = self._plain(getattr(self.settings, name, None))
        return {"ok": True, "settings": values, "protected": protected,
                "editable": sorted(SETTABLE),
                "said": (f"{len(values)} إعداد مقروء، و{len(protected)} محمي مش بيتعرض. "
                         f"{len(SETTABLE)} منهم ممكن يتغيروا بأمر منك.")}

    def _one_setting(self, key: str) -> dict:
        if key in PROTECTED:
            return {"key": key, "value": None,
                    "state": "set" if getattr(self.settings, key, None) else "not set",
                    "protected": True}
        return {"key": key, "value": self._plain(getattr(self.settings, key, None)),
                "editable": key in SETTABLE}

    def _setting_said(self, key: str) -> str:
        if key in PROTECTED:
            state = "محفوظ" if getattr(self.settings, key, None) else "مش محفوظ"
            return f"«{key}» {state}، وقيمته مش بتتعرض."
        said = f"«{key}» = {self._plain(getattr(self.settings, key, None))}."
        if key in SETTABLE:
            said += " وممكن أغيّره لو طلبت."
        return said

    @staticmethod
    def _plain(value):
        if isinstance(value, Path):
            return str(value)
        if value is None or isinstance(value, (str, int, float, bool)):
            return value
        return str(value)

    def _why_not(self, key: str, exc: Exception) -> str:
        """Why a value was refused, in the words the rule is written in.

        The validation message is an English paragraph with a URL in it, and a person reading the
        chat should get the rule instead: the range the field carries, when it carries one, and
        the message's own first clause when it does not.
        """
        field = type(self.settings).model_fields.get(key)
        limits = {}
        for rule in (field.metadata if field is not None else []):
            for attribute in ("ge", "gt", "le", "lt"):
                if hasattr(rule, attribute):
                    limits[attribute] = getattr(rule, attribute)
        if limits:
            low = limits.get("ge", limits.get("gt"))
            high = limits.get("le", limits.get("lt"))
            if low is not None and high is not None:
                return f"لازم تكون بين {low} و{high}."
            if low is not None:
                return f"لازم تكون {low} أو أكبر."
            if high is not None:
                return f"لازم تكون {high} أو أقل."
        first = _one_line(str(exc).split("[type=")[0], 160)
        return first or "القيمة مش من نوع الحقل."

    def set_setting(self, key: str, value) -> dict:
        """Change one setting, validate it, and make it survive the next start.

        The caller has already asked the approval gate; this function does not decide whether the
        change is allowed, only whether it is a change the configuration accepts. The value is
        validated by building the configuration class with it, so a rule written in the class - a
        range, a choice of two words - is the rule that applies here rather than a second copy of
        it in this file.
        """
        key = str(key or "").strip()
        if key not in SETTABLE:
            return {"ok": False, "said": f"مش مسموح أعدّل «{key}» من الشات.",
                    "editable": sorted(SETTABLE)}
        old = getattr(self.settings, key, None)
        try:
            candidate = type(self.settings)(**{key: value})
        except Exception as exc:
            return {"ok": False, "key": key,
                    "said": f"القيمة «{value}» مش مقبولة لـ«{key}»: {self._why_not(key, exc)}"}
        new = getattr(candidate, key)
        path = overrides_file()
        try:
            existing = _json_file(path)
            merged = dict(existing) if isinstance(existing, dict) else {}
            merged[key] = self._plain(new)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            os.replace(tmp, path)
        except OSError as exc:
            return {"ok": False, "key": key,
                    "said": f"مش قادر أكتب ملف الإعدادات: {_one_line(exc, 160)}"}
        setattr(self.settings, key, new)
        return {"ok": True, "key": key, "old": self._plain(old), "new": self._plain(new),
                "file": str(path),
                "said": (f"«{key}» اتغيّر من {self._plain(old)} لـ{self._plain(new)}، "
                         "وهيفضل كده بعد ما التطبيق يتقفل ويفتح.")}

    # -- diagnosis ----------------------------------------------------------
    def selfcheck(self) -> dict:
        """One call that answers "is this app healthy", with a sentence per answer."""
        checks = []

        def add(name, state, said, **extra):
            checks.append({"name": name, "state": state, "said": said, **extra})

        add("engine", "ok", f"المحرّك شغّال، نسخته {ENGINE_VERSION}.")
        add("version", *self._version_state())

        keys = {}
        if self._keys is not None:
            try:
                keys = self._keys.describe()
            except Exception as exc:  # a keystore that cannot answer is itself a finding
                add("keys", "fail", f"مش قادر أقرأ مخزن المفاتيح: {_one_line(exc, 120)}.")

        local = []
        # The tier the person chose, not the tier the configuration defaults to. On 25
        # December this line read `settings.local_model` - the default - and the check told
        # Amr "Qwen3 0.6B" while the 1.7B was the model answering him. A number on the screen
        # that describes another thing is worse than no number: he decides from this line.
        chosen = str(self.settings.local_model)
        try:
            from .local_runtime import read_choice
            models_dir = resolve_local_dir(Path(str(self.settings.local_models_dir)),
                                           default=DEFAULT_MODELS_DIR, name="models")
            chosen = read_choice(models_dir, chosen)
            local = [row for row in model_rows(models_dir, selected=chosen)
                     if row.get("downloaded")]
            # The chosen row, not the first downloaded one: model_rows lists every tier and
            # marks the chosen one, and `local[0]` was the 0.6B while the 1.7B answered.
            chosen_rows = [row for row in local if str(row.get("id") or "") == chosen]
            if chosen_rows:
                local = chosen_rows + [row for row in local if row not in chosen_rows]
        except Exception:
            local = []

        if keys:
            saved = list(keys.get("providers") or [])
            protection = str(keys.get("protection") or "")
            answered = self._answered_providers()
            live = [name for name in saved if name in answered]
            if live:
                add("model", "ok", f"الموديل جاهز: {', '.join(live)} ردّ فعلًا قبل كده.")
            elif local:
                add("model", "ok",
                    f"الموديل المحلي متحمّل: {local[0].get('display') or local[0].get('id')}.")
            elif saved:
                add("model", "warn",
                    f"فيه مفتاح محفوظ لـ{', '.join(saved)} بس لسه مفيش رد رجع منه. "
                    "ابعت رسالة واحدة وأنا أشوف.")
            else:
                add("model", "fail",
                    "مفيش موديل جاهز: مفيش مفتاح مزوّد ومفيش موديل محلي. ضيف مفتاح من صفحة "
                    "المفاتيح أو نزّل الموديل المحلي من الإعدادات.")
            plain = protection.lower().startswith("plain")
            if plain and saved:
                add("keys", "warn",
                    f"{len(saved)} مفتاح محفوظ من غير تشفير ({protection})، وده خطر: أي برنامج "
                    "على الجهاز يقدر يقراهم.", providers=saved, protection=protection)
            elif plain and not saved:
                # A zero and a warning in one sentence is a contradiction: with nothing saved
                # there is nothing to read. The fact is stated, the alarm waits for a key.
                add("keys", "ok",
                    f"مفيش مفتاح محفوظ، فمفيش حاجة تتقرا من المخزن ({protection}).",
                    providers=saved, protection=protection)
            else:
                add("keys", "ok",
                    (f"{len(saved)} مفتاح محفوظ ومشفّر" if saved else "مفيش مفاتيح محفوظة، والمخزن جاهز")
                    + (f" ({protection})." if protection else "."),
                    providers=saved, protection=protection)
        elif local:
            add("model", "ok",
                f"الموديل المحلي متحمّل: {local[0].get('display') or local[0].get('id')}.")
        elif self._keys is not None:
            add("model", "fail",
                "مفيش موديل جاهز: مفيش مفتاح مزوّد ومفيش موديل محلي. ضيف مفتاح من صفحة "
                "المفاتيح أو نزّل الموديل المحلي من الإعدادات.")

        log_state = self._log_state()
        add("log", log_state[0], log_state[1], **(log_state[2] if len(log_state) > 2 else {}))

        folder = self.data_dir()
        free_gb = None
        try:
            free_gb = shutil.disk_usage(str(folder)).free / (1 << 30)
            state = "fail" if free_gb < 0.5 else ("warn" if free_gb < 2 else "ok")
            add("disk", state, f"فاضي على القرص {free_gb:.1f} جيجا في {folder}.")
        except OSError as exc:
            add("disk", "warn", f"مش قادر أقيس مساحة القرص: {_one_line(exc, 120)}.")

        if folder.is_dir() and os.access(str(folder), os.W_OK):
            add("data_folder", "ok", f"مجلد البيانات مكتوب فيه: {folder}.")
        else:
            add("data_folder", "fail", f"مجلد البيانات مش موجود أو مش قابل للكتابة: {folder}.")

        reports = self.reports(limit=1)
        add("reports", "ok" if not reports["unreadable"] else "warn",
            f"{reports['count']} تقرير" +
            (f"، و{len(reports['unreadable'])} ملف مش مقروء." if reports["unreadable"] else "."))

        whisper = Path(str(self.settings.voice_binary_path))
        metro = Path(str(self.settings.voice_metro_path))
        if whisper.is_file() or metro.is_dir():
            add("voice", "ok", "ملفات الصوت موجودة.")
        else:
            add("voice", "warn",
                "الصوت مش متسطّب: مفيش whisper-cli.exe ولا مجلد metro. الكتابة بالصوت هترفض "
                "لحد ما يتسطّبوا.")

        state = ("fail" if any(check["state"] == "fail" for check in checks)
                 else "warn" if any(check["state"] == "warn" for check in checks) else "ok")
        trouble = [check["said"] for check in checks if check["state"] != "ok"]
        if trouble:
            said = " ".join(trouble[:4])
        elif free_gb is not None:
            said = ("كل حاجة تمام: المحرّك شغّال، والموديل جاهز، والمفاتيح محفوظة، "
                    f"ومفيش أخطاء في السجل، وفاضي {free_gb:.0f} جيجا على القرص.")
        else:
            said = "كل حاجة تمام."
        return {"ok": True, "status": state, "checks": checks,
                "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "said": said}

    def _answered_providers(self) -> set:
        """The providers whose call actually came back, from the rows the caller writes.

        A saved key and a working model are different facts, and the run log is where the second
        one is recorded: `ModelCaller` writes a `model_call` row with `answered` true only when a
        completion arrived. Reading that is reading evidence, not asking the keystore to guess.
        """
        out = set()
        try:
            rows = self.run_log().read(limit=5000)
        except Exception:
            return out
        for row in rows:
            if row.get("event") == "model_call" and row.get("answered") is True:
                name = str(row.get("provider") or "")
                if name:
                    out.add(name)
        return out

    def _version_state(self):
        """The number the window, the installer and the update check agree on, or a warning."""
        if ENGINE_VERSION and not ENGINE_VERSION.endswith("unknown"):
            return ("ok", f"نسخة التطبيق {ENGINE_VERSION} (من version.txt).")
        return ("warn",
                "نسخة التطبيق مش معروفة: مفيش version.txt مقروء. النسخة اللي بتتقري من الملف ده "
                "هي اللي صفحة «حول» والمحدّث بيتفقوا عليها.")

    def _log_state(self):
        """How many errors the log holds in the last day, and the newest one by name."""
        try:
            rows = self.run_log().read(limit=5000)
        except Exception as exc:
            return ("warn", f"مش قادر أقرأ سجل التشغيل: {_one_line(exc, 120)}.")
        cutoff = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 86400))
        recent = [row for row in rows if _stamp(row)[:19] >= cutoff]
        errors = [row for row in recent
                  if row.get("ok") is False
                  or any(word in str(row.get("event") or "").lower() for word in ERROR_WORDS)]
        if not errors:
            return ("ok", f"مفيش أخطاء في السجل آخر 24 ساعة ({len(recent)} حدث).")
        newest = errors[-1]
        return ("warn", f"فيه {len(errors)} خطأ في السجل آخر 24 ساعة، آخرهم «{newest.get('event')}»"
                        f"{(' في ' + _stamp(newest)) if _stamp(newest) else ''}.",
                {"errors": len(errors), "newest": _one_line(newest.get("event"), 80)})
