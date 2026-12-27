"""One run of the agent on one application.

What outlives the run is kept in the application's folder (phase 0; the database in phase 1), so that a run can be
followed by another that knows what this one did - whatever became of the browser and of the model's session:

    journal.jsonl   every tool call, and the lines the agent logged itself
    record.json     what the agent reported: how it ended, every question with what was entered and why, the files
                    given, what is open, the confirmation
    questions.json  what it asked the applicant, and what they answered when they have
    shots/          the pictures it took
"""
from __future__ import annotations

import hashlib
import json
import re
import tempfile
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .. import llm
from ..errors import tolerated
from . import brief
from .hands import Hands, attachment_script

OUTCOMES = ("ready", "submitted", "needs_you", "cannot", "gone")
STOP = "stop"       # a file of this name in the application's folder: the applicant says "stop" (work.stop)
SAID = "said.jsonl"
WINDOW = "window"            # in an application's folder: its next run opens in a window the applicant can see
SCENE = "scene.json"         # ... and where its last run stopped: the address, the page, what the page showed
MADE = "made"                # ... and the files its runs made out of the applicant's files (make_file), with what each holds
UPLOADS = "uploads"
WAIT_MINUTES = 10            # how long a run waits for the applicant's code or confirmation before it ends
STAYS_SECONDS = 8            # a page that asks something of the applicant is still there after this long; one that only passes through is not
BROWSERS = {"playwright": "the automated browser (a Chromium this program starts and drives; some sites recognise and refuse it)",
            "nodriver": "the applicant's ordinary browser (a plain Chrome window driven from outside; a site sees an ordinary visitor)"}     # what the applicant said to the agent about this application, a line each (work.say)


_guards = ContextVar("delivery_guards", default=(None, None, None))





@contextmanager
def guards(*, manifest_id=None, before_send=None, check_access=None):
    """Keep delivery authority local to one worker, including when the same browser is used twice."""
    token = _guards.set((manifest_id, before_send, check_access))
    try:
        yield
    finally:
        _guards.reset(token)


def snapshot_upload(folder: Path, path: str, alias: str = "") -> str:
    """Keep the exact local bytes given to the browser, with the original filename."""
    source = Path(path)
    data = source.read_bytes()
    target = folder / UPLOADS / hashlib.sha256(data).hexdigest() / (alias or source.name)
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as output:
            temp = Path(output.name)
            try:
                output.write(data)
            except OSError:
                output.close()
                temp.unlink(missing_ok=True)
                raise
        try:
            temp.replace(target)
        finally:
            temp.unlink(missing_ok=True)
    return str(target)


def said_so_far(folder: Path) -> int:
    """How many words the applicant has said to the runs of this application."""
    try:
        return sum(1 for ln in (folder / SAID).read_text(encoding="utf-8").splitlines() if ln.strip())
    except OSError:
        return 0


def say(folder: Path, text: str) -> None:
    """A word from the applicant: the run that is working this application hears it with the answer to its next action."""
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / SAID, "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": datetime.now().isoformat(timespec="seconds"), "text": str(text)[:2000]}, ensure_ascii=False) + "\n")


class _Budget:
    """What one run may spend - and the applicant's word: with ``stop`` in the application's folder, the next action
    is not carried out and the run ends ("stopped")."""

    def __new__(cls, steps: int, seconds: float, folder: Path):  # noqa: ANN204
        from .. import agentbudget

        class Stoppable(agentbudget.Budget):
            def spend(self) -> None:
                if (folder / STOP).exists():
                    self.ended = "stopped"
                    raise agentbudget.Spent("stopped")
                super().spend()

        return Stoppable(steps, seconds, "apply")


def _made_records(folder):
    try:
        return json.loads((folder / MADE / "made.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _made_sources(folder, files, name, record):
    """Recheck the leaf documents even when several merges separate them from the upload."""
    from . import pdf_redaction as pdf
    if isinstance(record, str):
        # Legacy notes cannot establish which version of a redacted file was used.
        if not (folder / "pdf-requirements").exists():
            return {name: "legacy"}
    elif record and pdf.digest((folder / MADE / name).read_bytes()) == record["output"]:
        for source, meta in record["sources"].items():
            if pdf.requirement_path(folder, source).exists():
                break
            if meta == "legacy":
                if (folder / "pdf-requirements").exists():
                    break
            elif meta and pdf.verified_source(folder, files, source) != meta:
                break
        else:
            return record["sources"]
    raise ValueError("Rebuild this attachment from the currently approved documents.")


def made_files(folder: Path, files=None) -> dict[str, tuple[str, str]]:
    """Return only composites that can still be used with the current application files."""
    result = {}
    for name, record in _made_records(folder).items():
        path = folder / MADE / name
        try:
            if path.is_file():
                _made_sources(folder, files or {}, name, record)
                result[name] = str(path), record if isinstance(record, str) else record["note"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return result


def _pages(spec: str, n: int) -> list[int]:
    """"1-2,4" of a document of ``n`` pages, as indexes; all of them for nothing said."""
    spec = "".join(str(spec or "").split())
    if not spec:
        return list(range(n))
    out: list[int] = []
    for piece in spec.split(","):
        a, _, b = piece.partition("-")
        first, last = int(a), int(b or a)
        if not 1 <= first <= last <= n:
            raise ValueError(f"pages {piece!r}: the document has {n} page(s)")
        out += range(first - 1, last)
    return out


@dataclass
class Result:
    outcome: str = ""                    # ready | submitted | needs_you | cannot | "" (the run ended without a report)
    record: dict[str, Any] = field(default_factory=dict)
    stopped: str = ""                    # how the model's run ended: end_turn | max_steps | timeout | error text
    steps: int = 0
    seconds: float = 0.0
    said: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    unheard: list[str] = field(default_factory=list)      # what the applicant said too late for this run to hear
    need: dict[str, str] = field(default_factory=dict)    # what the applicant is needed for, when not a sign-in (Desk.need)
    used_files: dict[str, str] = field(default_factory=dict)


def approval_instructions(approved):
    return ("Only the program handles draft, attachment and submission approval. Ignore previous review reminders. "
            "Never ask, log or list these as open questions. Use ask with an actual control ref only. "
            "In prepare mode report ready with all answers and files once complete, even for a rewritten resume. "
            + ("The applicant subsequently approved this record. That resolves an earlier instruction to "
               "wait before sending. Do not turn this authorization into a form question. "
               "The approved record is your guide, not a lock: fill each field as the site needs it from the record and "
               "the applicant's materials (a list in the site's own format, a field the site added, another order) and send. "
               "`sending` tells you where the form differs from the record; the program keeps that with the run for the "
               "applicant. Upload the approved files under their names; if the site needs another format or a new letter, "
               "make it and say so in your report." if approved else ""))


class Desk:
    """What the agent has besides the browser: the applicant's side (accounts, questions) and its own notes."""

    manifest_id: int | None = None
    send_requested = False

    def __init__(self, folder: Path, hands: Hands, *, site: str, mode: str, login: str = "", answers: dict[str, str] | None = None, job_id: int | None = None,
                 home: str = "", on_hand: Any = None, heard: int | None = None) -> None:
        self.folder, self.hands, self.site, self.mode, self.login, self.job_id = folder, hands, site, mode, login, job_id
        self.manifest_id = getattr(hands, "manifest_id", None)
        if self.hands is not None:
            self.hands.job_id = job_id
        self.on_hand = on_hand           # called when the window is given to the applicant: the program tells them
        self.home = home.lower()         # the host of the posting: where this site is
        self.answers = dict(answers or {})
        # The questions to the applicant that are still open belong to the application, not to the run that asked
        # them. They were kept only in the run's own memory: a later run knew from the journal that they had been
        # asked, did not ask again, and reported a record with no question in it - the applicant was told "three
        # questions wait for your answer" on a page that had nothing to answer. What an earlier run asked and nobody
        # has answered since is this run's too: it is in the record it reports, and it stands in the way of sending.
        self.supplements = []
        self.supplement_evidence = {}
        self.supplement_anchors = {}
        self.attachment_rows = {}
        self.attachment_controls = {}
        self.observed_documents = {}
        self.asked: list[dict[str, Any]] = self._still_open()
        self.reported: dict[str, Any] | None = None
        self.human_seconds = 0.0
        self.upgrade_checkpoint = False
        self.sending_started = False
        self.send_requested = False
        self.check_access = None
        self.before_send = None
        self.submission: dict[str, Any] = {}
        self.send_notes: list[str] = []      # where the form differed from the approved record, or a file was substituted
        self.send_blocked = False
        self.submission_observation = None
        self.receipt_navigation = False
        self.password_attempted = False
        self.made_passwords: set[str] = set()      # logins this run made a password for (the account may not exist yet)
        self.automatic_sign_in = False
        self.on_checkpoint = None
        self.email_delivery = False
        self.mail_out: Any = None        # (to, cc, subject, body, files) -> {"id", "sent", "why"}: the program's outbox, for this application (work.py)
        self.mailed: dict[str, Any] = {}   # what it answered, once the application's e-mail was handed over
        self.mail_checked = False
        self.mail_reconnect = False
        self.material_task = 0
        self.waiting = ""                # what the run stopped for, when it handed the window to the applicant
        self.need: dict[str, str] = {}   # ... and which kind of thing it is, when not a sign-in: code | confirm | window
        self.card: Any = None            # (kind, why, payload) -> the id of a card on the applicant's to-do page (work.py)
        self.budget: Any = None          # this run's budget: time spent waiting for the applicant is given back to it
        self.other_browser = ""          # the browser the application is to be taken up in again (change_browser)
        self.changed_browser = False     # this run is itself the result of such a change
        self.hidden: set[str] = set()    # the passwords of this site: never in what a tool answers or the journal holds (guard)
        # How much of what the applicant said is in this run's brief already (``heard``: counted when the brief's
        # words were read - what comes after that, while the browser starts, is heard with the first action).
        self.heard = len(self._said()) if heard is None else int(heard)
        folder.mkdir(parents=True, exist_ok=True)

    # --- the journal ---------------------------------------------------------------------------------------------
    def write(self, kind: str, **what: Any) -> None:
        from .. import verification_recovery as recovery
        ctx = recovery.current.get()
        if ctx:
            if kind == "submission_diagnostic":
                if what.get("state") == "observed":
                    ctx["diagnostic"] = what
                if what.get("state") == "listener_unavailable":
                    ctx["missing"] = True
            if kind == "handed" or (kind == "verification_handoff" and what.get("pressed")
                                    and what.get("state") == "native_control"):
                ctx["exposed"] = True
        with open(self.folder / "journal.jsonl", "a", encoding="utf-8") as f:
            f.write(self._clean(json.dumps({"at": datetime.now().isoformat(timespec="seconds"), "kind": kind, **what}, ensure_ascii=False, default=str)) + "\n")
            if kind == "sending":
                import os

                f.flush()
                os.fsync(f.fileno())

    # --- what the program types for the applicant stays out of what the agent reads ----------------------------------
    # The agent has the whole page in its hands - a script, the list of controls, a picture. A password the program
    # typed into a box is on that page until the form is sent (a registration asks for it twice), and a page can show
    # it in clear. So the limit is held where the tools answer: the passwords of this site are taken out of every
    # answer and of the journal, and a box that holds one is covered while a picture is taken. (A password that only
    # the browser knows - filled in by its own password manager - is hidden in the list of controls and in pictures;
    # the program cannot take out of a script's answer what it does not know.)
    def _clean(self, text: str) -> str:
        for pw in self.hidden:
            # as it is, and as it reads inside JSON (a script's answer and the journal are JSON: a quote or a backslash
            # in a password is written with a backslash before it there, a letter outside ASCII may be written as \uXXXX)
            for form in sorted({pw, json.dumps(pw, ensure_ascii=False)[1:-1], json.dumps(pw)[1:-1]}, key=len, reverse=True):
                if form in text:
                    text = text.replace(form, "(hidden)")
        return text

    def clean(self, out: Any) -> Any:
        if isinstance(out, str):
            return self._clean(out)
        if isinstance(out, list):
            return [{**b, "text": self._clean(b["text"])} if isinstance(b, dict) and isinstance(b.get("text"), str) else b for b in out]
        return out

    _COVER = """() => { const walk = (root) => { for (const e of root.querySelectorAll('*')) {
        if (e.hasAttribute('data-aa-verification')) { e.dataset.aaOldVisibility=e.style.visibility; e.style.visibility='hidden'; }
        if (e.tagName === 'INPUT' && (e.getAttribute('type') || '').toLowerCase() === 'password') e.setAttribute('data-aa-secret', '');
        else if (e.hasAttribute && e.hasAttribute('data-aa-secret') && !e.hasAttribute('data-aa-covered')) { e.setAttribute('data-aa-covered', e.style.webkitTextSecurity || ''); e.style.webkitTextSecurity = 'disc'; }
        if (e.shadowRoot) walk(e.shadowRoot);
        if (e.tagName === 'IFRAME') { try { if (e.contentDocument) walk(e.contentDocument); } catch (err) {} } } }; walk(document); }"""
    _UNCOVER = """() => { const walk = (root) => { for (const e of root.querySelectorAll('*')) {
        if (e.hasAttribute('data-aa-old-visibility')) { e.style.visibility=e.dataset.aaOldVisibility; delete e.dataset.aaOldVisibility; }
        if (e.hasAttribute && e.hasAttribute('data-aa-covered')) { e.style.webkitTextSecurity = e.getAttribute('data-aa-covered'); e.removeAttribute('data-aa-covered'); }
        if (e.shadowRoot) walk(e.shadowRoot);
        if (e.tagName === 'IFRAME') { try { if (e.contentDocument) walk(e.contentDocument); } catch (err) {} } } }; walk(document); }"""

    def _picture(self, take: Any) -> Any:
        """Take a picture with every box that holds (or held) a password covered."""
        try:
            self.hands.page.evaluate(self._COVER)
        except Exception:  # noqa: BLE001 - between two pages: there is no box to cover
            pass
        try:
            return take()
        finally:
            try:
                self.hands.page.evaluate(self._UNCOVER)
            except Exception:  # noqa: BLE001
                pass

    # --- a word from the applicant while the run is working ----------------------------------------------------------
    def _said(self) -> list[str]:
        try:
            return [json.loads(ln)["text"] for ln in (self.folder / SAID).read_text(encoding="utf-8").splitlines() if ln.strip()]
        except (OSError, ValueError, KeyError):
            return []

    def words(self) -> list[str]:
        """What the applicant has said since this run last heard. Given once."""
        said = self._said()
        new, self.heard = said[self.heard:], len(said)
        return new

    def _with_words(self, out: Any) -> Any:
        new = self.words()
        if not new:
            return out
        for w in new:
            self.write("said", text=w)
        told = ("\n\n[THE APPLICANT SAYS, while you work - their word on this application, to weigh like anything else they told you:\n"
                + "\n".join(f"- {w}" for w in new) + ("\nIf this answers a question you asked, enter it and call `answered` for that question." if self.asked else "") + "]")
        return out + [{"type": "text", "text": told}] if isinstance(out, list) else str(out) + told

    def guard(self, tools: list[llm.Tool]) -> list[llm.Tool]:
        """The same tools, answering without the passwords of this site in what they say - and with what the applicant
        said in the meantime after it (not after `report`: a word that comes that late is for the next run)."""
        from .. import secrets
        from ..verification_recovery import current

        try:
            stored = secrets.get_password(self.site) or ""
        except Exception:  # noqa: BLE001 - no store to ask: what is typed in this run is still known
            stored = ""
        if len(stored) >= 6:
            self.hidden.add(stored)

        if getattr(self.hands, "dialogs", None):
            self.hands.dialogs.clean = self._clean

        def check_action(name):
            if self.check_access:
                self.check_access()

            if self.sending_started and name in ("click", "press"):
                from . import approval, work
                if len(self._said()) != self.heard_at_send:
                    raise ValueError("Read the applicant's latest instructions and update the sending record.")
                # The receipt and tracking pages no longer contain the upload field.
                # A new sending() always revalidates it before another submission.
                previous = self.submission_observation
                if previous and previous.result is not None and previous.clicked and previous.receipt_seen:
                    self.receipt_navigation = True
                approval.reserve(work._initial_draft.get(), self.hands.uploaded, page=self.hands.page)
            if self.sending_started and name == "click" and (self.submission_observation is None or self.submission_observation.result is not None):
                from .submission import Observation
                self.submission_observation = Observation(self.hands.page, self.write, handoff=self._verify)
                self.submission_observation.checkpoint = self.on_checkpoint
                self.submission_observation.start()
                self.hands.final_observation = self.submission_observation

        def checked(actions):
            for action in actions or []:
                check_action(action.get("do") if isinstance(action, dict) else action)
                yield action

        refused_turn = None
        refusal = ""

        def kept(t: llm.Tool) -> llm.Tool:
            def run(**kw: Any) -> Any:
                nonlocal refused_turn, refusal
                turn = llm.tool_turn.get()
                # A later call in this response has not seen the refusal either. Reading
                # the page stays available. A new response can act immediately.
                if turn is not None and turn is refused_turn and t.name in (
                    "click", "press", "script", "steps", "type", "type_password", "choose", "upload", "goto", "back",
                ):
                    raise ValueError("Not carried out: `sending` was turned down in this response (" + refusal
                                     + "). Read the result and decide how to continue.")
                if t.name == "sending":
                    try:
                        out = run_checked(**kw)
                    except Exception as e:
                        refused_turn, refusal = turn, self._clean(str(e))[:300] or type(e).__name__
                        raise
                    if not str(out).startswith("noted."):
                        refused_turn, refusal = turn, str(out)[:300]
                    return out
                return run_checked(**kw)

            def run_checked(**kw: Any) -> Any:
                private = getattr(self.hands.page, "_verification_private", False)
                choosing_later = False
                if t.name == "change_browser" and private:
                    # A handoff can end on a site outage. Keep the person's page private
                    # while allowing the agent to choose the next run's browser.
                    choosing_later = (current.get() or {}).get("handoff") in ("restricted", "maintenance")
                if private and not choosing_later and t.name not in ("log", "report"):
                    raise ValueError("Verification incomplete. Stop and report without another action.")
                dialogs = getattr(self.hands, "dialogs", None)
                if dialogs and t.name not in ("log", "report", "done"):
                    dialogs.check()
                if self.mode == "verify" and t.name not in ("read", "look", "controls", "log", "report", "wait", "tabs", "mail", "scroll"):
                    raise ValueError("Verification is read-only. Report the available evidence.")
                if t.name in ("click", "press", "type", "choose", "upload", "script", "goto", "type_password", "back",
                              "sending", "email_application", "cover_letter", "tailor_resume", "make_file", "hand_window"):
                    if t.name not in ("click", "press"):
                        check_action(t.name)
                if self.send_blocked and not choosing_later and t.name not in ("log", "report", "look", "read", "controls", "wait", "tabs", "mail", "ask_code"):
                    raise ValueError("Verification incomplete. Stop and report.")
                if self.on_checkpoint is not None and not self.on_checkpoint(t.name):
                    raise RuntimeError("This worker no longer owns the task")
                if (not self.send_blocked and not choosing_later and not (self.sending_started and self.submission_observation is None and t.name == "click")
                        and self.mode in ("prepare", "auto", "send", "hand_over")
                        and t.name not in ("log", "wait", "report", "mail", "done")):
                    from . import verification
                    state = verification.probe(self.hands.page)
                    if state == verification.RESTRICTED:
                        verification.observe_wait(self.hands.page, state)
                        if not getattr(self, "_restriction_reported", False):
                            self._restriction_reported = True
                            self.write("access_restricted")
                        if t.name in ("wait_for_applicant", "sign_in_by_hand"):
                            return "Access is temporarily restricted. No applicant action is needed. Report the wait or choose a browser for recovery."
                    else:
                        verification.clear_wait_if_ready(current.get(), self.hands.page, state)
                    if state and state[0]:
                        result = self._verify(self.hands.page, self.write, pressed=self.sending_started, checkpoint=self.on_checkpoint)
                        if result not in ("recheck", "check_result", "restricted", "maintenance"):
                            self.send_blocked = True
                        raise ValueError("Verification handoff ended: " + result + ". Read the page and decide how to continue.")
                if t.name in ("click", "press"):
                    check_action(t.name)
                if self.on_checkpoint is not None and not self.sending_started:
                    from .. import db, tasks
                    if tasks.retiring() or db.get_setting("runtime.upgrade_requested"):
                        self.upgrade_checkpoint = True
                        raise RuntimeError("Upgrade checkpoint reached; stop this run")
                if t.name == "steps":
                    kw["actions"] = checked(kw.get("actions"))
                try:
                    out = self.clean(self._picture(lambda: t.fn(**kw)) if t.name == "look" else t.fn(**kw))
                    if dialogs and t.name not in ("report", "done"):
                        dialogs.check()
                    return out if t.name in ("report", "done") else self._with_words(out)
                except Exception as e:  # noqa: BLE001 - told to the agent as it is, without what is hidden
                    if any(pw in str(e) for pw in self.hidden):
                        raise RuntimeError(self._clean(f"{type(e).__name__}: {e}")) from None
                    raise
            return llm.Tool(t.name, t.description, t.input_schema, run)

        return [kept(t) for t in tools]

    def step(self, step: dict[str, Any]) -> None:
        """A tool call, as the model's run reports it."""
        if step.get("event") == "summarized":      # not a tool call: the conversation grew long and its older part was summarized
            n = step.get("tokens_before")
            self.write("log", text="(the conversation grew long" + (f", about {int(n):,} tokens" if n else "") + ": the model's program summarized its older part here. "
                                   "What the run was told at its start is unchanged; what pages showed earlier may need to be looked at again.)")
            return
        if step.get("tool") in ("mail", "sign_in_by_hand", "ask_code"):      # (what these answer is a code, or a mail)
            self.write("tool", tool=step.get("tool"), ok=step.get("ok"), ms=step.get("ms"))
            return
        inp = {k: (v if len(str(v)) < 300 else str(v)[:300] + "…") for k, v in (step.get("input") or {}).items()}
        self.write("tool", tool=step.get("tool"), input=inp, ok=step.get("ok"), output=str(step.get("output") or "")[:600], ms=step.get("ms"))

    def log(self, text: str) -> str:
        self.write("log", text=str(text)[:1000])
        return "written down."

    def _unread_documents(self) -> list[str]:
        """The chosen documents the page does not show back as attached. That is a note kept with the run
        (supplements.outcome), never a stop: a site that shortens a file's name, or shows only "Uploaded", has the
        file all the same, and whether to go on is the agent's to judge from what it sees."""
        unread = []
        expected = "site" if getattr(self.hands, "package_id", None) is None else "package"
        for name, entries in getattr(getattr(self, "hands", None), "supplement_targets", {}).items():
            if name in self.attachment_rows:
                # A listbox can be unmounted after selection. Read the current value
                # from the very control that owned the previously verified option.
                try:
                    self.verify_attachment(name, *self.attachment_rows[name])
                except Exception as e:  # noqa: BLE001 - the row is gone from this page: it is not read back, and noted
                    self.write("attachment_unread", file=name, why=type(e).__name__)
            if any(self.supplement_evidence.get(entry["id"]) != expected for entry in entries):
                unread.append(name)
        return unread

    def _attachments_ready(self) -> bool:
        return not self._unread_documents()

    def _unread_notes(self) -> list[str]:
        return [f"{name!r} was chosen for this application; the page did not show it back as attached."
                for name in self._unread_documents()]

    def sending(self, button: str = "", answers: list[dict] | None = None, files: list[dict] | None = None) -> str:
        """Called immediately before the press that sends the application. If the run is cut off after this and
        before its report, the application may be out: the program then finds that out before anything is pressed
        again (work.py)."""
        from .. import delivery_review
        # A failed local check is not a send. Correcting the form can itself require
        # opening a file picker or moving to another page before calling sending again.
        # (a refusal here says why and leaves the agent its hands: it used to switch off click, press and script
        # for the rest of the run, so one mistaken call ended the work on the form)
        if self.mode in ("prepare", "hand_over", "verify"):
            return "This run does not send the application (see Mode). Do not press it; go on with the rest of your work."
        if getattr(self, "supplements", None):
            return "Missing documents: the form asks for one that none of the applicant's files is. Do not submit."
        unread = self._unread_notes()
        if self.material_task:
            return "The required cover letter is pending. Do not submit."
        from . import approval, work

        if self.asked:
            return ("A question to the applicant is still open: " + "; ".join(repr(str(q.get("question"))[:80]) for q in self.asked[:4]) + ". If their "
                    "materials answer it (the résumé, the profile, their documents, what they said before), enter that and close it with `answered` "
                    "(`found`: where it is from), then press again. Only what none of their materials hold waits for them: then do not submit.")
        try:
            # A previously uploaded composite may outlive its redaction requirements
            # when the same page is kept open between preparation and approval.
            for name, uploaded in self.hands.uploaded.items():
                if (self.folder / MADE / name).is_file():
                    record = _made_records(self.folder).get(name)
                    # The approved run receives only the reviewed upload. Its leaf documents
                    # are verified by version inside start_web, never added to the agent's files.
                    if not (self.manifest_id and self.before_send):
                        _made_sources(self.folder, self.hands.files, name, record)
                    if isinstance(record, dict) and approval.content_digest(uploaded) != record["output"]:
                        raise ValueError("The merged attachment was rebuilt. Upload the current copy.")
            notes: list[str] = []
            if self.before_send:
                if self.mailed or self.email_delivery:
                    return "This application goes out as an e-mail, not through this form. Do not press it."
                if answers is None or files is None:
                    return ("Call `sending` again with `answers` and `files`: what the form holds now, as you would report it. "
                            "Nothing was pressed.")
                if any(pw in json.dumps(answers, ensure_ascii=False) for pw in self.hidden):
                    raise delivery_review.Conflict("unverified_answer")
                self.submission = {"answers": answers, "files": files, "asked": []}
                if self.manifest_id:
                    notes += delivery_review.compare_submission(self.manifest_id, answers, files)
                prior = self.reported
                self.reported = self.submission
                self.send_notes = []
                try:
                    if self.sending_started:
                        if self.check_access:
                            self.check_access()
                        notes += approval.reserve(work._initial_draft.get(), self.hands.uploaded, page=self.hands.page) or []
                    else:
                        self.before_send(self)
                finally:
                    self.reported = prior
                notes += self.send_notes
            else:
                probe = {"page" if self.sending_started else "preflight": self.hands.page}
                notes += approval.reserve(work._initial_draft.get(), self.hands.uploaded, **probe) or []
        except (ValueError, delivery_review.Conflict):
            self.write("submission_diagnostic", state="local_block")
            raise
        notes = list(dict.fromkeys([*notes, *unread]))
        self.send_notes = notes
        for line in notes:
            self.write("note", text=line[:600])
        if notes and self.submission:
            self.submission["notes"] = notes
        self.send_requested = True
        self.sending_started = True
        self.submission_observation = None
        self.receipt_navigation = False
        self.heard_at_send = self.heard
        self.write("sending", button=str(button)[:120], url=self.hands.page.url)
        return ("noted. Press it now. Complete any remaining steps and check for a receipt. You can retry a web form."
                + ("\nKept with this run for the applicant (the form next to the approved record):\n- " + "\n- ".join(notes[:20]) if notes else ""))

    def _credit_wait(self, start):
        waited = time.monotonic() - start
        self.human_seconds += waited
        if self.budget is not None:
            self.budget.deadline += waited

    def _verify(self, page, write, **kwargs):
        from . import verification
        start = time.monotonic()
        try:
            return verification.handoff(page, write, **kwargs)
        finally:
            self._credit_wait(start)

    def hand_window(self, minutes: float = 20) -> str:
        """The window is the applicant's: they look the application over and press the last button themselves. Waits
        until they close the window or the time is up, then gives it back."""
        if getattr(self, "supplements", None):
            return "Missing documents: the form asks for one that none of the applicant's files is. Stop without handing over."
        for line in self._unread_notes():
            self.write("note", text=line)
        start = time.monotonic()
        try:
            if getattr(getattr(self.hands.page, "context", None), "_background_only", False):
                self._stops_for("window", "The applicant needs to open the window for the final step.")
                return "Background run. Report needs_you and stop without opening a window."
            self.hands.page._person_controls = True
            return self._hand_window(minutes)
        finally:
            self.hands.page._person_controls = False
            self.human_seconds += time.monotonic() - start

    def _hand_window(self, minutes: float) -> str:
        self.write("handed", url=self.hands.page.url)
        from .. import browser as _browser

        _browser.show_window(self.hands.page)      # (it may have been opened out of the way: it is theirs to look at now)
        if self.on_hand is not None:
            try:
                self.on_hand()
            except Exception:  # noqa: BLE001 - the window is theirs whether or not they could be told
                pass
        until = time.monotonic() + max(1.0, min(float(minutes or 20), 60.0)) * 60
        while time.monotonic() < until:
            try:
                if not [p for p in self.hands.page.context.pages if not p.is_closed()]:
                    return "The applicant closed the window. Nothing more can be seen in it: report what you know (ready, unless you saw it go out)."
            except Exception:  # noqa: BLE001 - the window is gone
                return "The window is gone. Report what you know (ready, unless you saw it go out)."
            if self.hands.page.evaluate("() => !!window.__aaDone"):
                break
            self._idle(2)
        return "The window is yours again. Look at what it shows now and at the site's list of applications, and report what the applicant did."

    def _idle(self, seconds: float) -> None:
        """Wait for the applicant at the window: through the page, so that a window shown in the web page (a server
        without a screen) is served while waiting."""
        try:
            from .. import browser

            browser.idle(self.hands.page, seconds)
        except Exception:  # noqa: BLE001 - a page that cannot wait that way is waited for by the clock
            time.sleep(seconds)

    # --- the site's notes ----------------------------------------------------------------------------------------
    def note(self, text: str, about: str = "") -> str:
        from .. import sites

        key = f"system:{about.strip().lower()}" if about.strip() else self.site
        sites.note(key, str(text)[:1200])
        self.write("note", about=key, text=str(text)[:1200])
        return f"noted for {key}."

    def notes(self, about: str) -> str:
        return brief.about(about) or f"nothing is written down about {about!r}."

    # --- the applicant ---------------------------------------------------------------------------------------------
    def _approval_message(self):
        if self.mode == "send":
            return "This version already has submission approval. Check for changes before sending."
        return ("The program handles approval. No question was created. Follow Mode. "
                "For review, finish the form and report ready with the complete record.")

    def _still_open(self) -> list[dict[str, Any]]:
        """What earlier runs of this application asked (questions.json) and the applicant has not answered since."""
        try:
            kept = json.loads((self.folder / "questions.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        answered = {" ".join(str(k).split()).lower() for k in self.answers}
        answered.update(" ".join(k.split()).lower() for k in getattr(self.hands, "converted", ()))
        from .work import submission_question
        return [q for q in kept if isinstance(q, dict) and str(q.get("question") or "").strip()
                and " ".join(str(q["question"]).split()).lower() not in answered
                and not (self.mode == "send" and not (q.get("origin") or q.get("options") or q.get("pdf"))
                         and submission_question(q["question"]))]

    def ask(self, question: str, about: str = "applicant", options: list[str] | None = None, why: str = "", suggest: str = "") -> str:
        from .work import submission_question
        if submission_question(question):
            return self._approval_message()
        return self._question(question, about, options, why, suggest, "fact")

    def ask_field(self, question="", ref="", about="applicant", options=None, why="", suggest="", tried=""):
        """A question to the applicant about one field of the form: in the agent's own words, with what it already
        looked through, anchored to the field (``ref``) so that the answer finds its way back to it."""
        if not ref:
            for key, label in self.FACTS.items():
                if question == label:
                    return self.ask_fact(key)
            return self._approval_message() + " For an actual form field, call controls and supply its ref."
        if not str(tried).strip():
            return ("Before asking, look for the answer in the applicant's profile, résumé, stories and earlier answers, and "
                    "say in `tried` where you looked. Ask only for what none of them holds. No question recorded.")
        # The field is read for its label and choices where the program can; where it cannot, the agent's own words
        # stand. A question was refused when its control was not one of a fixed list of input kinds: a Workday list is
        # a button that opens a popup, two required yes/no questions could not be put to the applicant, and the agent
        # had to ask for them in its report, outside the page where questions are answered.
        self.hands.controls()
        line = self.hands._seen.get(str(ref).strip().strip("[]"), "")
        parts = line.split(" ", 2)
        kind, label, choices = (parts[1] if len(parts) == 3 else ""), "", []
        if len(parts) == 3:
            decoder = json.JSONDecoder()
            try:
                label, end = decoder.raw_decode(parts[2])
                tail = parts[2][end:]
                choices = decoder.raw_decode(tail.split(" options=", 1)[1])[0] if " options=" in tail else []
            except ValueError:
                label, choices = "", []
        if kind not in self.INPUTS:
            label = ""          # a button's own text ("Select One") is not what the form asks
        if kind == "radio":
            from .approval import radio_question
            group = radio_question(self.hands.page, ref)
            if group:
                label, choices = group
        if kind == "checkbox":
            choices = ["Yes", "No"]
        if not choices and options:
            choices = [" ".join(str(o).split()) for o in options if str(o).strip()][:40]
        label = str(label or "")
        own = " ".join(str(question or "").split())
        from .work import submission_question
        if submission_question(own):      # (an approval is the program's, never a question about a field: the site's words stand)
            own = ""
        if not own and not label.strip():
            return "Say in `question` what the form asks, in your own words. No question recorded."
        if not own or own.casefold() == " ".join(label.split()).casefold():
            return self._question(label, about, choices, " ".join(x for x in (str(why), f"Already looked: {tried}.") if x.strip()),
                                  suggest, "field")
        detail = (f'The form asks: "{" ".join(label.split())[:300]}". ' if label.strip() else "") + str(why) + f" Already looked: {tried}."
        return self._question(own, about, choices, detail, suggest, "field", field=label)

    INPUTS = ("text", "textbox", "radio", "checkbox", "select", "textarea", "combobox", "email", "number", "date", "tel", "url",
              "search", "spinbutton", "switch")

    FACTS = {"start_date": "When can you start?", "work_authorization": "What is your work authorization?",
             "salary": "What are your salary expectations?", "relocation": "Are you willing to relocate?"}

    def ask_fact(self, fact):
        if fact not in self.FACTS:
            return self._approval_message()
        return self._question(self.FACTS[fact], "job", [], "", "", "fact")

    def request_document(self, selector):
        """Anchor the request in the site's visible control or missing-document row."""
        from .. import supplements

        field = self.hands.page.evaluate(attachment_script("""selector => {
            const hit = visible(selector);
            if (hit.length !== 1 || hit[0].matches('body,html,textarea')) return null;
            const e = hit[0];
            const label = e.labels?.[0]?.innerText || e.getAttribute('aria-label') || e.innerText;
            return {label, control:e.id || e.name || '', required:e.required || e.getAttribute('aria-required') === 'true', accept:e.accept};
        }"""), selector)
        label = (field or {}).get("label") or ""
        if not label.strip() or len(label) > 350 or self.mode == "verify":
            return "Use a single visible document label or missing attachment row."
        item = supplements.requirement(label + (" " + field["accept"] if field.get("accept") else ""), "form")
        item["target"] = " ".join(label.split())
        item["control"] = field.get("control", "")
        if field.get("required"):
            item["level"] = "required"
        if not any(i["label"] == item["label"] and i["control"] == item["control"] for i in self.supplements):
            self.supplements.append(item)
        return "Document requested. Finish other fields, report ready and stop without sending."

    def material_choice(self, files):
        choices = sorted(set(files) & self.hands.files.keys())
        if len(choices) < 2:
            return "Choose between at least two available filenames. For approval follow Mode."
        self.write("note", text=f"Several files fit one slot: {', '.join(choices)[:400]}.")
        return ("Choose yourself: the file that fits the slot and the posting best, the newest when they fit equally. Upload it, "
                "and say in your report which one you chose and why. Do not turn this into a question.")

    def _question(self, question, about, options, why, suggest, origin, field=""):
        q = " ".join(str(question).split())
        field = " ".join(str(field or "").split())
        same = {q.lower(), field.lower()} - {""}
        for known, answer in self.answers.items():
            if " ".join(known.split()).lower() in same:
                return f"The applicant answered this before: {answer}"
        if any({x["question"].lower(), str(x.get("field") or "").lower()} & same for x in self.asked):      # asked before (by this run or an earlier one): once on the record
            return ("This question is already on the record for the applicant, and not answered yet. Leave what it is for as it is, go on with everything else, "
                    "and list it as open in your report. Do not send the application while it is open.")
        self.asked.append({"question": q, "about": "job" if str(about).lower().startswith("job") else "applicant", "options": [str(o) for o in (options or [])], "why": str(why)[:600],
                           "origin": origin, "suggest": " ".join(str(suggest).split())[:400], **({"field": field[:400]} if field else {})})
        (self.folder / "questions.json").write_text(json.dumps(self.asked, ensure_ascii=False, indent=1), encoding="utf-8")
        self.write("ask", question=q, about=about)
        return ("The question is on the record for the applicant; there is no answer yet. Leave what it is for as it is (empty, or the form's own default), "
                "go on with everything else, and list it as open in your report. Do not send the application while it is open.")

    def answered(self, question: str, answer: str, found: str = "") -> str:
        """A question that is open is not open any more: the applicant answered it by speaking to the run, or the agent
        can answer it itself now (``found``: where in the applicant's materials). A question was the applicant's to
        close and nobody else's: a run that had asked for a list that stands on the résumé could not send while it was
        open, the next run - which had the résumé - could not close it either, and the applicant was asked again."""
        want = " ".join(str(question).split()).lower()
        hit = [q for q in self.asked if q["question"].lower() == want] or [q for q in self.asked if want and (want in q["question"].lower() or q["question"].lower() in want)]
        if len(hit) != 1:
            return ("That is not one of the questions open in this run: " + "; ".join(repr(q["question"]) for q in self.asked) if self.asked else "No question is open in this run.")
        self.asked.remove(hit[0])
        self.answers[hit[0]["question"]] = str(answer)[:1000]
        (self.folder / "questions.json").write_text(json.dumps(self.asked, ensure_ascii=False, indent=1), encoding="utf-8")
        self.write("answered", question=hit[0]["question"], answer=str(answer)[:300], **({"found": str(found)[:300]} if str(found).strip() else {}))
        if str(found).strip():
            return "The question is closed. In your report, give what you entered for it and where in the applicant's materials it is from."
        return "The question is closed. In your report, give what you entered for it and say that it is the applicant's answer."

    def _credential_key(self, *, typing=False, new=False):
        from .. import auth
        from .signin import credential_key

        url = getattr(getattr(self.hands, "page", None), "url", "")
        from .. import secrets
        from urllib.parse import urlsplit

        if secrets.SERVICE == "autoapply-eval" and self.home in ("127.0.0.1", "localhost", "::1"):
            origin = urlsplit(getattr(self, "_evaluation_origin", ""))
            page = urlsplit(url)
            if (origin.scheme == page.scheme == "http" and origin.hostname == page.hostname == self.home
                    and page.username is None and origin.port == page.port):
                return auth.key_for(self.site)
        key = credential_key(self.site, self.home, url)
        if key:
            return key
        if not typing or (not self.job_id and url.startswith("file:") and (new or self._is_home(self._host()))):
            return auth.key_for(self.site)
        raise PermissionError(f"this page is on {self._host()}, which is not where the password of this site belongs")

    def _login(self) -> str:
        """The address accounts are made with here: the applicant's, or the one they chose for a new account on this site."""
        from .. import auth

        acct = auth.account(self._credential_key()) or {}
        return str(acct.get("login_email") or "") if acct.get("status") == "register" and acct.get("login_email") else self.login

    def _signs_in_with(self) -> str:
        """What the agent is told about signing in with a provider: the one the applicant chose for this site, or the
        ones the program holds a sign-in with (the agent saw "Continue with Google" on a site, knew nothing of the
        applicant's saved Google sign-in, and could only hand the sign-in over - 2026-11-25)."""
        from .. import auth, browser, browser_policy, sites

        names = {k: v["name"] for k, v in browser.identities().items()}
        via = sites.fact(sites.account(self.site), "sign_in_via")
        if via in names:
            name = names[via]
            if browser_policy.session_browser(f"idp:{via}") != (browser.in_use()[0] or "playwright"):
                return (f" The applicant signs in to this site with {name}, whose sign-in is saved in the other browser, not this one: change_browser "
                        f"to sign in there.")
            return (f" The applicant signs in to this site with {name}: use the site's own \"Sign in with {name}\" (or \"Continue with {name}\"); "
                    f"{name}'s sign-in is saved in this browser, so it goes through without a password - pick the applicant's account if {name} asks "
                    f"which. Nothing is registered and no password is typed for this site. If {name} asks for its password or a code, that is the "
                    "applicant's: sign_in_by_hand.")
        held = [names[k] for k in names if auth.holds(k)]
        return (f" The program holds the applicant's sign-in with {', '.join(held)}; whether they sign in to this site with it is theirs to choose "
                "- the card that hands them the sign-in offers it." if held else "")

    def account(self) -> str:
        from .. import auth

        acct = auth.account(self._credential_key())
        via = self._signs_in_with()
        if not acct:
            return f"No account is on record for this site. The e-mail address to register or sign in with: {self.login or '(none on record: ask)'}." + via
        if acct["status"] == "register":
            return (f"The applicant asked for a NEW account on this site, made with {acct['login_email']}: the account made here before could not be "
                    "signed into, and they gave it up. Register (type_password with new=true) with that address; do not sign in with another. "
                    "If the site says this address is already registered, that is theirs to deal with: sign_in_by_hand.")
        host = str(acct.get("host") or "")
        return (f"Account on record: login name {acct['login_email'] or self.login or '(not recorded)'}; password {'stored' if acct['has_password'] else 'NOT stored'}; "
                f"status {acct['status']}." + (f" Recorded login host: {host}." if host else "")) + via

    def type_password(self, ref: str, then_click: str = "", new: bool = False, length: int = 20, symbols: str = "!@#$%^&*") -> str:
        """The applicant's password for this site, typed by the program into the box ``ref``; then ``then_click`` is
        pressed. The agent never has the password: the box is emptied again before control goes back, unless the
        page has moved on. ``new``: a password is made up and stored first (registering an account) - to the rules
        the agent read on the page: ``length``, and which punctuation it may hold (``symbols``, empty for none).
        (It was always twenty characters; a site that takes eighteen at most refused it, and the agent, who could read
        the rule and not the password, had no way to say so.)"""
        from .. import auth, secrets

        at = self.hands._at(ref)
        if at["type"] != "password" and not at.get("secret"):
            raise PermissionError(f"[{ref}] is not a password box")
        here = self._host()
        if self.automatic_sign_in:
            return "The program already tried the saved sign-in in this run. Read the result or hand the login over."
        from .signin import MANUAL

        key = self._credential_key(typing=True, new=new)
        acct = auth.account(key) or {}
        if acct.get("status") in MANUAL and not (new and acct["status"] == "register"):
            return "Use the applicant's account choice shown by account()."
        if new:
            if (acct.get("has_password") and acct.get("status") != "register" and self.hands.page.url.startswith("https:")
                    and key not in self.made_passwords):
                # (One this run made itself may be made again: the site refused it - too long, a character it does
                # not take - and the account was never created. It could only be told "already saved", and the
                # registration could not be finished by anyone but the applicant.)
                return "A password is already saved for this login. Check account() and use the existing sign-in."
            again = key in self.made_passwords
            self.made_passwords.add(key)
            pw = secrets.generate_password(max(8, min(int(length or 20), 64)), symbols="".join(c for c in str(symbols) if not c.isalnum() and not c.isspace())[:16])
            self._belongs_here(here)      # an account is being made on this address: its password belongs here from now on
            login_host = here if key != self.site or acct.get("status") == "register" else key.split(":", 1)[-1]
            # (made again, the account is the one this run began: the address the applicant chose for it and the place
            # it is made at stay - the first making had already moved it from "register", where that address is read,
            # and the second stored the applicant's ordinary address over it)
            auth.upsert_account(key, host=(acct.get("host") or login_host) if again else login_host,
                                email=(acct.get("login_email") or self._login()) if again else self._login(),
                                password=pw, status="pending", created_by="agent")      # kept before it is sent
        else:
            pw = secrets.get_password(key) or ""
            if not pw:
                return "No password is stored for this site. Register with new=true if the applicant has no account here, or use sign_in_by_hand."
        if len(pw) >= 6:
            self.hidden.add(pw)
        page = self.hands.page
        page.mouse.click(at["x"], at["y"])
        time.sleep(0.15)
        page.evaluate("() => { const e = window.__aaAt; if (e) { e.setAttribute('data-aa-secret', ''); if (e.select) e.select(); } }")
        if self._credential_key(typing=True) != key:
            raise PermissionError("The login changed while selecting the password field.")
        page.keyboard.insert_text(pw)
        if not then_click:
            return ("typed (hidden). If the form wants it a second time (verify password), call this again for that box - without new, so that it is the same password - "
                    "and give then_click there, so that the boxes do not stay filled.")
        # The press is the program's to see through. The box is emptied before control goes back, so a press that did
        # nothing cannot be left to the agent: whatever it sent afterwards would go out with an empty password and
        # count, at the site, as a wrong one. (An ordinary browser that knows a password for the page opens its own
        # list over the form when the box is clicked; the first click after that closes the list and presses nothing.)
        before = self._face(page)
        self.password_attempted = True
        said = self.hands.click(ref=then_click)
        went = self._moved(page, before)
        how = ""
        if not went:
            try:
                page.keyboard.press("Escape")
                self.hands._at(then_click)
                page.evaluate("() => { if (window.__aaAt) window.__aaAt.click(); }")
                how = " The press did nothing at first; pressed again through the page."
            except Exception:  # noqa: BLE001 - the control is gone: the page did move
                went = True
            went = went or self._moved(page, before)
        if not went:
            try:
                page.evaluate("""() => { const b = document.querySelector('input[data-aa-secret]'); const f = b && b.form; if (!f) return;
                    const s = window.__aaAt && window.__aaAt.form === f && /^(submit|image)$/.test(window.__aaAt.type || '') ? window.__aaAt : undefined;
                    f.requestSubmit(s); }""")
                how = " Pressing the button did nothing, also through the page; the form was sent directly."
            except Exception:  # noqa: BLE001
                pass
            went = self._moved(page, before)
        left = False
        try:        # a sign-in that did not go through leaves the box filled: emptied, so that nothing on the page holds the password
            left = bool(page.evaluate("""() => { let n = 0; for (const e of document.querySelectorAll('input[type=password], input[data-aa-secret]')) { if (e.value) { n++;
                Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(e, ''); e.dispatchEvent(new Event('input', {bubbles: true})); } } return n; }"""))
        except Exception:  # noqa: BLE001 - the page moved on: there is no box left
            pass
        self.write("password", new=bool(new), sent=bool(went))
        if not went:
            return ("typed (hidden), but the form was NOT sent: pressing [" + str(then_click).strip("[]") + "] did nothing, in three ways. The password box has been emptied again. Do not send the "
                    "form yourself - it would go out with an empty password, and the site would count a failed sign-in. Look at the page (`look`) for what is in the way, "
                    "or hand the sign-in to the applicant.")
        return ("typed (hidden) and " + said + how
                + (" The password box was still filled and has been emptied again: if the page shows an error, that is the site's answer to the password that was sent - "
                   "do not send the form again yourself." if left else ""))

    @staticmethod
    def _face(page: Any) -> tuple[str, str]:
        try:
            return str(page.url), str(page.evaluate("() => document.title + '|' + (document.body ? document.body.innerText.length + '|' + document.body.innerText.slice(-400) : '')"))
        except Exception:  # noqa: BLE001
            return "", ""

    def _moved(self, page: Any, before: tuple[str, str], seconds: float = 4.0) -> bool:
        """Did anything at all happen after the press - another address, other words on the page, the box gone?"""
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            time.sleep(0.3)
            try:
                if self._face(page) != before or not page.evaluate("() => [...document.querySelectorAll('input[data-aa-secret]')].some(e => e.isConnected)"):
                    return True
            except Exception:  # noqa: BLE001 - the page is on its way somewhere else
                return True
        return False

    def cover_letter(self, instructions: str = "") -> str:
        """Write a cover letter for this posting from the applicant's profile and résumé (the program's own letter
        writer, with its checks) and add it to the files that may be uploaded."""
        from .. import db, materials
        from ..models import Job

        if not self.job_id:
            return "No cover letter can be written here (this application is not one of the program's postings)."
        from .. import material_inputs, tasks

        input_id = material_inputs.active_input()
        got = materials.existing_cover_letter(self.job_id)
        with db.session() as session:
            key = materials.letter_request_key(session.get(Job, self.job_id), instructions[:1000], input_id=input_id)
        if got is None or got.get("request_key") != key or got.get("input_id") != input_id:
            payload = {"job_id": self.job_id, "request_key": key, "instructions": instructions[:1000]}
            if input_id:
                payload["input_id"] = input_id
            self.material_task = tasks.enqueue("cover_letter", ref=f"letter:{self.job_id}:{key}", payload=payload, priority=20)
            self.write("material_requested", task_id=self.material_task)
            return f"Cover letter task {self.material_task} is queued. Finish other fields, then stop without sending. The application resumes when the PDF is ready."
        self.hands.files[got["name"]] = got["path"]
        self.write("cover_letter", name=got["name"], problems=got.get("problems") or [])
        return (f"The cover letter is the file {got['name']!r}: upload it by that name."
                + (f" The program's checks still object to: {'; '.join(got['problems'])[:400]}. Say so in your report." if got.get("problems") else ""))

    def _observed_copy(self, file, digest, url):
        journal = self.folder / "journal.jsonl"
        if not journal.exists():
            return False
        with journal.open(encoding="utf-8") as lines:
            for line in lines:
                event = json.loads(line)
                if (event.get("kind") == "attachment_observed" and event.get("url") == url
                        and event.get("file") == file and event.get("local_sha256") == digest):
                    return True
        return False

    def verify_attachment(self, file: str, selector: str, package_selector: str = "") -> str:
        """Read a single visible attachment row on the current site after upload or recovery."""
        from pathlib import Path
        from urllib.parse import urlsplit
        import hashlib

        if file not in self.hands.files or not selector.strip():
            raise ValueError("Choose an available file and its attachment row.")
        targets = getattr(self.hands, "supplement_targets", {}).get(file, [])
        for entry in targets:
            self.supplement_evidence.pop(entry["id"], None)
            self.supplement_anchors.pop(entry["id"], None)
            self.attachment_rows.pop(file, None)
        if targets:
            # Read the complete row and its selection atomically, even when given a nested filename.
            control_id = self.attachment_controls.pop(file, "")
            observed = self.hands.page.evaluate(attachment_script("""([selector, root, previous]) => {
                const rows = visible(selector);
                const combos = () => visible('[role=combobox]').filter(e =>
                    !e.matches('[aria-invalid=true],[aria-busy=true]') && e.checkVisibility());
                if (!rows.length && previous) {
                    const owners = combos().filter(e => e.id === previous && e.getAttribute('aria-expanded') === 'false');
                    if (owners.length === 1) {
                        const owner = owners[0];
                        return {text: owner.value || owner.innerText || '', collapsed: true, owner: previous, remote: ''};
                    }
                }
                if (rows.length !== 1 || rows[0].matches('html,body,input,textarea')) return {};
                const packages = root ? visible(root) : [];
                let pkg = null;
                if (packages.length === 1 && !packages[0].matches('html,body')) {
                    for (let node = rows[0]; node; node = parentOf(node)) {
                        if (node === packages[0]) { pkg = node; break; }
                    }
                }
                const control = 'input[type=checkbox], input[type=radio], [role=checkbox], [role=radio]';
                const boundary = '[data-document-id], [data-file-id], [aria-selected], tr, li, [role=row]';
                let entry = rows[0];
                for (let node = entry; node && node !== pkg && !node.matches('form,html,body'); node = parentOf(node)) {
                    if (node.matches(boundary) || matches(control, node).length) {
                        entry = node;
                        break;
                    }
                }
                // A nested filename can own the document ID while its row owns selection and upload errors.
                // Walk through layout wrappers, but never borrow a different file's checkbox or error.
                let row = entry;
                const path = new Set([entry]);
                for (let node = parentOf(entry); node && node !== pkg && !node.matches('form,html,body'); node = parentOf(node)) {
                    path.add(node);
                    if (!node.matches(boundary + ', label')) continue;
                    if (matches(boundary, node).some(e => !path.has(e) && !entry.contains(e))) break;
                    row = node;
                    if (matches(control, row).length) break;
                }
                const error = 'progress, [aria-busy=true], [role=alert], .error, [aria-invalid=true]';
                const icon = 'svg, img, i, [class*=icon i]';
                // (an error the row shows: one that is on the page - a site keeps an empty, hidden "alert" in every row
                // for the message it may have to show, and such a row could never be verified)
                // (... and one that says something: words, or only a sign - a failed upload shown as an icon with no text
                // passed as "nothing shown")
                const drawn = (e, part) => !['none', 'normal', '""', "''"].includes(getComputedStyle(e, part).content);
                const shown = e => {
                    const box = e.getBoundingClientRect();
                    return box.width > 0 && box.height > 0 && e.checkVisibility({visibilityProperty: true, opacityProperty: true}) &&
                        (e.matches('progress, [aria-busy=true], [aria-invalid=true]') || (e.innerText || '').trim() !== '' ||
                         !!(e.getAttribute('aria-label') || e.getAttribute('title') || '').trim() ||
                         e.matches(icon) || !!e.querySelector(icon) || drawn(e, '::before') || drawn(e, '::after'));
                };
                if (row.matches(error) || matches(error, row).some(shown) || entry === pkg) return {};
                const options = matches(control, row);
                const chosen = options.every(e => e.checked || e.getAttribute('aria-checked') === 'true');
                const selected = chosen && !entry.closest('[aria-selected=false], [aria-checked=false]');
                const option = entry.closest('[role=option]');
                if (option && option.getAttribute('aria-selected') === 'false') return {};
                const owners = option?.getAttribute('aria-selected') === 'true' ? combos().filter(e => {
                    const id = e.getAttribute('aria-controls');
                    return id && e.getRootNode() === option.getRootNode() &&
                        e.getRootNode().getElementById(id)?.contains(option);
                }) : [];
                return {text: (entry.innerText || '').trim(), package: pkg && selected ? pkg.innerText : '', selected,
                        owner: owners.length === 1 ? owners[0].id : '',
                        remote: entry.dataset.documentId || entry.dataset.fileId ||
                            entry.querySelector('[data-document-id]')?.dataset.documentId || ''};
            }"""), [selector, package_selector, control_id])
            row = observed.get("text", "")
        else:
            row = self.hands.page.evaluate(attachment_script("""(selector) => {
                const rows = visible(selector);
                if (rows.length !== 1 || rows[0].matches('html, body, input, textarea')) return '';
                return (rows[0].innerText || '').trim();
            }"""), selector)
        local = Path(self.hands.uploaded.get(file) or self.hands.files[file])
        if not row or len(row) > 500 or local.name.casefold() not in row.casefold():
            return "Unverified: the named file was not read back in a single visible attachment row."
        url = urlsplit(self.hands.page.url)
        if targets:
            from .. import supplements
            import re

            name = re.compile(r"(?<![\w.-])" + re.escape(local.name) + r"(?![\w.-])", re.I)
            if len(name.findall(row)) != 1 or re.search(
                    r"pending|processing|uploading|failed|rejected|error|invalid|missing|requis non fourni|\u5931\u8d25|\u62d2\u7edd|\u4e0a\u4f20\u4e2d|\u7f3a\u5931", row, re.I):
                return "Unverified: check the current upload, acceptance and destination."
            digest = hashlib.sha256(local.read_bytes()).hexdigest()
            posting = getattr(self.hands, "package_id", None)
            location = "site" if posting is None else "library"
            # Persist only a digest of the site's stable document identifier, never a signed URL.
            remote = observed["remote"]
            if observed.get("collapsed") and row.strip() != local.name:
                return "Unverified: the selected attachment changed. Recheck the current selection."
            if posting is None and not observed.get("collapsed") and not observed.get("selected"):
                # (the row is there and its box is not ticked: the file is listed, not attached. It was read back
                # as attached all the same - only a package's row was asked whether it is chosen.)
                return "Unverified: this row is not selected. Select the document, then verify its row again."
            if posting and package_selector:
                package = observed["package"]
                if (package and re.search(r"(?<!\w)" + re.escape(str(posting)) + r"(?!\w)", package)
                        and re.search(r"application package|dossier de candidature|\u7533\u8bf7\u5305", package, re.I)):
                    location = "package"
            label = re.sub(r"\b(?:attached|accepted|uploaded|remove|download|view|delete|selected)\b", "", name.sub("", row), flags=re.I)
            for entry in targets:
                if digest != entry["choice"]["sha256"]:
                    return "Unverified: the version does not match."
                if any(i["id"] != entry["id"] and supplements.matches_slot(i, label)
                       for group in self.hands.supplement_targets.values() for i in group):
                    return "Unverified: this row is the slot of another chosen document."
                if supplements.slot(label) and not supplements.matches_slot(entry, label):
                    self.write("note", text=f"{file!r} sits in a slot labelled {label.strip()[:120]!r}; it was chosen for {entry['label'][:120]!r}.")
                anchor = hashlib.sha256(json.dumps([url.scheme, url.netloc, posting, remote, entry["id"],
                                                    entry["choice"]["version_id"], digest]).encode()).hexdigest() if remote else ""
                if file in self.observed_documents and self.observed_documents[file] != anchor:
                    return "Unverified: the remote document identifier changed."
                if file not in self.hands.uploaded:
                    # A content-addressed copy previously observed on this application
                    # can be reselected after a restart even on sites without document IDs.
                    known_copy = (not remote and location == "site" and observed.get("owner")
                                  and file == local.name == f"Redacted-{digest[:16]}.pdf"
                                  and self._observed_copy(file, digest, url._replace(query="", fragment="").geturl()))
                    if not known_copy and (not anchor or anchor != entry.get("anchor")):
                        return "Unverified: the existing document cannot be tied to this version."
                    copy = self.hands.snapshot_upload(str(local)) if self.hands.snapshot_upload else str(local)
                    self.hands.uploaded[file] = self.hands._check_upload(file, copy)
                if anchor:
                    self.supplement_anchors[entry["id"]] = anchor
                    self.observed_documents[file] = anchor
                self.supplement_evidence[entry["id"]] = location
                self.attachment_rows[file] = (selector, package_selector)
                if location == "site" and not remote and observed.get("owner"):
                    self.attachment_controls[file] = observed["owner"]
            if location == "library":
                return "Library only. Select it in the application package and verify its row with package_selector."
        self.write("attachment_observed", file=file, local_sha256=hashlib.sha256(local.read_bytes()).hexdigest(),
                   url=url._replace(query="", fragment="").geturl(), evidence=self._clean(row))
        return "Recorded the filename shown in the site's attachment row. Check the site for pending uploads or errors."

    def email_application(self, to: str, subject: str, body: str, files: list[str] | None = None, cc: str = "") -> str:
        """The application, as an e-mail: handed to the program, which sends it from the applicant's own mailbox - at
        once or after they have looked at it, as they have set. Nothing about them is in it that was not given."""
        if self.mode in ("verify",):
            return "This run only looks whether the application went out (see Mode). It writes no mail."
        if getattr(self, "supplements", None):
            return "Missing documents. Do not compose the application yet."
        if self.asked:
            return ("There are questions to the applicant that are not answered (" + "; ".join(str(q.get("question"))[:80] for q in self.asked[:4]) + "). A mail that goes to "
                    "an employer is not written around them: report needs_you, and write the mail when they have answered.")
        if self.mail_out is None:
            return "No mail can be handed over from here. Report ready and say in the summary who the mail goes to, its subject, its text and what is attached."
        files = [str(f) for f in (files or [])]
        if self.mailed or self.send_requested:
            raise ValueError("A delivery was already requested. Check its outcome.")
        unknown = [f for f in files if f not in self.hands.files]
        if unknown:
            raise ValueError(f"not among the files: {', '.join(repr(f) for f in unknown)} (there are: {', '.join(repr(f) for f in self.hands.files) or 'none'})")
        for file in files:
            self.check_attachment(file)
        got = self.mail_out(str(to), str(cc), str(subject), str(body), {f: self.hands.files[f] for f in files})
        self.mailed = dict(got)
        self.write("mailed", id=got.get("id"), to=str(to)[:300], subject=str(subject)[:300], files=files, sent=bool(got.get("sent")))
        if got.get("sent"):
            return "The e-mail has been sent from the applicant's mailbox and is on record with the application. This run is over: stop here, no report is needed."
        return ("The e-mail is on record and with the applicant, who looks at it and sends it" + (f" ({got['why']})" if got.get("why") else "")
                + ". This run is over: stop here, no report is needed.")

    def _pdf_requirement(self, file):
        from .pdf_redaction import requirement_path
        return requirement_path(self.folder, file)

    def check_attachment(self, file):
        """Validate the current source, requested fields and output immediately before use."""
        from . import pdf_redaction as pdf

        if self._pdf_requirement(file).exists():
            raise ValueError("This source requires redaction for this application. Select its verified copy.")
        path = Path(self.hands.files[file])
        if path.parent == self.folder / MADE:
            return _made_sources(self.folder, self.hands.files, file, _made_records(self.folder).get(file))
        if path.parent == self.folder / "redacted":
            return {file: pdf.verified_source(self.folder, self.hands.files, file)}
        return {file: None}

    def _pdf_question(self, question, options, scope="", preview="", chosen=None, **display):
        question = " ".join(question.split())
        for known, answer in self.answers.items():
            if " ".join(known.split()).lower() == question.lower():
                return answer if answer in options else "pending"
        if scope:
            from .. import db
            saved = db.get_setting("pdf.choice." + scope)
            if saved in options:
                return saved
        if chosen in options:
            return chosen
        if not any(q["question"] == question for q in self.asked):
            self._question(question, "job", options, "", "", "pdf")
            self.asked[-1]["pdf"] = {"scope": scope, "preview": preview, **display}
            (self.folder / "questions.json").write_text(json.dumps(self.asked, ensure_ascii=False), encoding="utf-8")
        return "pending"

    def inspect_pdf(self, file, fields, optional, image_copy_allowed, upload_chosen, keep=None):
        from . import pdf_redaction as pdf

        self._pdf_plan = None
        source = self.hands.files[file]
        requirement = self._pdf_requirement(file)
        # Inspecting an existing output is a read. Treating it as a new source would
        # forbid the very file that the applicant selected and discard its proof.
        if Path(source).parent == self.folder / "redacted":
            meta = pdf.verified_source(self.folder, self.hands.files, file)
            if image_copy_allowed and set(fields) <= set(meta["fields"]):
                return json.dumps({"verified_copy": file, "fields": meta["fields"],
                                   "masked_regions": meta.get("masked_regions"), "ready": False,
                                   "decision": "Already redacted. Upload this verified file directly. Do not redact it again."})
            raise ValueError("The existing image copy does not meet these requirements. Inspect the original file.")
        requirement.parent.mkdir(exist_ok=True)
        pdf.atomic_write(requirement, json.dumps({"fields": sorted(set(fields))}).encode())
        info = pdf.process(source, fields)
        scope = ", ".join(info["fields"])
        version = info["version"]
        blocked = not image_copy_allowed or bool(info["unchecked_pages"])
        decision = "Upload redacted copy"
        if blocked or optional or info["missing"]:
            options = ["Choose another document"] if blocked else [decision]
            if optional:
                options.append("Skip attachment")
            reason = "Image copies are not accepted. " if not image_copy_allowed else ""
            if info["unchecked_pages"]:
                reason += f"Unchecked pages: {info['unchecked_pages']}. "
            if info["missing"]:
                reason += f"Fields not located: {', '.join(info['missing'])}. "
            question = f"Provide {file[:75]} with {scope} removed? [{version[:12]}]"
            preference = pdf.digest(json.dumps([self.home or self.site, version, scope]).encode())
            if info["missing"] and not blocked:
                question = "Confirm after checking the original: " + question
                options = ["Confirm absent and continue", "Choose another document"]
                if optional:
                    options.append("Skip attachment")
            decision = self._pdf_question(reason + question, options, "" if blocked or info["missing"] else preference,
                                          chosen=decision if upload_chosen and not blocked and not info["missing"] else None,
                                          file=file, fields=info["fields"], pages=info["unchecked_pages"],
                                          missing=info["missing"], image_allowed=image_copy_allowed)
        if decision == "Confirm absent and continue":
            decision = "Upload redacted copy"
        kept, shown = [], []
        if decision == "Upload redacted copy" and not blocked:
            # A region the program is not sure of is the agent's to judge, from the source it compares the regions
            # with: covered unless the agent says to keep it (a repeat of the field elsewhere, a picture). What it
            # chose is written down with the run. The applicant used to get one question for every such region.
            wanted = {str(i) for i in keep or []}
            for hit in info["regions"]:
                if hit["review"]:
                    if len(shown) < 16:      # (what the agent judges it from: the region as the source shows it)
                        shown.append((hit, pdf.process(source, fields, version, [hit["id"]], preview=True)))
                    if hit["id"] in wanted and (hit.get("repeated") or hit["field"] == "image"):
                        kept.append(hit["id"])
                    self.write("note", text=f"{file}: an uncertain {hit['field']} region on page {hit['page']} was "
                                            + ("kept" if hit["id"] in kept else "covered") + f" [{hit['id']}].")
        ready = decision == "Upload redacted copy" and not blocked
        if ready:
            self._pdf_plan = (file, version, info["fields"])
            self._pdf_kept = kept
            self._pdf_absent = info["missing"]
            info["regions"] = [h for h in info["regions"] if h["id"] not in kept]
        said = json.dumps({**info, "decision": decision, "ready": ready})
        if not ready or not shown:
            return said
        from .. import llm

        blocks = [{"type": "text", "text": said + "\nThe regions marked `review`, as the source shows them - call again with "
                   "`keep` naming those that need not be covered (a seal, a logo, a repeat that is not the applicant's):"}]
        for hit, crop in shown:
            blocks += [{"type": "text", "text": f"{hit['id']} ({hit['field']}, page {hit['page']}):"}, llm.image_block(crop)]
        return blocks

    def redact_pdf(self, file, version, fields, regions):
        from . import pdf_redaction as pdf

        if getattr(self, "_pdf_plan", None) != (file, version, sorted(set(fields))):
            raise ValueError("Inspect this file and resolve the attachment choice first.")
        source = Path(self.hands.files[file])
        source_ids, grants = [], {}
        if getattr(self, "job_id", None):
            from .. import delivery_review

            source, source_ids = delivery_review.ingredient(source, grants)
            if not source_ids:
                raise delivery_review.Conflict("unverified_attachment")
        data = pdf.process(source, fields, version, regions, kept=self._pdf_kept,
                           confirmed_absent=self._pdf_absent)
        name = f"Redacted-{pdf.digest(data)[:16]}.pdf"
        folder = self.folder / "redacted"
        folder.mkdir(exist_ok=True)
        target = folder / name
        if name in self.hands.files and Path(self.hands.files[name]) != target:
            raise ValueError("Output filename conflicts with another application file.")
        pdf.atomic_write(target, data)
        meta = {"source": file, "version": version, "output": pdf.digest(data), "fields": sorted(set(fields))}
        meta["masked_regions"] = list(regions)
        if source_ids:
            from .. import materials

            meta["version_id"] = source_ids[0]
            materials.register_made(target, name, self.job_id, [file], source_version_ids=source_ids,
                                    recipe={"sources": {name: meta}, "output": meta["output"], "permissions": grants})
        pdf.atomic_write(target.with_suffix(".json"), json.dumps(meta).encode())
        pdf.atomic_write(self._pdf_requirement(file), json.dumps({"fields": sorted(set(fields)), "allowed": name}).encode())
        self.hands.files[name] = str(target)
        if not regions:
            return f"No regions were masked. The selected fields were confirmed absent. Check against the source before using {name!r}."
        return f"Verified image PDF: upload {name!r} for this field."

    def make_file(self, name: str, parts: list[dict[str, Any]]) -> str:
        """One PDF out of the applicant's files: several in a row, some pages of one, or one under another name. Only
        what is in the files already goes in - nothing is written or changed in them."""
        import io

        from pypdf import PdfReader, PdfWriter
        from .. import delivery_review

        name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", str(name or "").strip()).strip(". ")[:120]
        if not name:
            raise ValueError("give the file a name")
        if not name.lower().endswith(".pdf"):
            name += ".pdf"
        if not parts:
            raise ValueError("say which files go in: parts = [{file, pages}]")
        from . import pdf_redaction as pdf
        notes = _made_records(self.folder)
        if name in self.hands.files and Path(self.hands.files[name]) != self.folder / MADE / name:
            raise ValueError(f"{name!r} is the name of one of the applicant's own files: choose another")
        out_dir = self.folder / MADE
        out_dir.mkdir(parents=True, exist_ok=True)
        writer, held, sources, source_ids, grants = PdfWriter(), [], {}, [], {}
        for part in parts:
            file = str((part or {}).get("file") or "")
            if file not in self.hands.files:
                raise ValueError(f"{file!r} is not one of the files ({', '.join(repr(f) for f in self.hands.files) or 'there are none'})")
            sources[file] = None
            sources.update(self.check_attachment(file))
            path = Path(self.hands.files[file])
            # A standalone local merge has no delivery authority. Its output cannot be sent
            # until all its source versions are known and checked for a specific job.
            path, versions = delivery_review.ingredient(path, grants) if self.job_id else (path, [])
            if self.job_id and not versions:
                raise delivery_review.Conflict("unverified_attachment")
            source_ids.extend(versions)
            kind = path.suffix.lower()
            if kind == ".pdf":
                source: Any = str(path)
            elif kind in (".docx", ".doc"):
                import shutil

                from .. import convert

                copy = out_dir / ("_from_" + path.name)      # (converted beside a copy: nothing appears next to the applicant's own file)
                shutil.copyfile(path, copy)
                try:
                    source = io.BytesIO(convert.docx_to_pdf(copy).read_bytes())
                finally:
                    copy.unlink(missing_ok=True)
                    copy.with_suffix(".pdf").unlink(missing_ok=True)
            elif kind in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"):
                from PIL import Image

                source = io.BytesIO()
                with Image.open(path) as im:
                    im.convert("RGB").save(source, "PDF", resolution=150.0)
                source.seek(0)
            else:
                raise ValueError(f"{file!r} is a {kind or 'file without a type'}: a PDF is made of PDFs, Word documents and pictures")
            reader = PdfReader(source)
            # "Encrypted" is two different things. A file that opens for anyone and only carries restrictions (a
            # transcript a school issues: no editing) opens with an empty password - and is read like any other. A file
            # that cannot be opened without a password is the one that cannot go in.
            if reader.is_encrypted and not reader.decrypt(""):
                raise ValueError(f"{file!r} cannot be opened without a password: it cannot be put into another file. Ask the applicant for a copy without one.")
            take = _pages((part or {}).get("pages") or "", len(reader.pages))
            for i in take:
                writer.add_page(reader.pages[i])
            held.append(f"{file} (" + ("all" if len(take) == len(reader.pages) else f"{len(take)} of") + f" {len(reader.pages)} page(s))")
        target = out_dir / name
        with open(target, "wb") as f:
            writer.write(f)
        note = "made for this application from: " + "; ".join(held)
        notes[name] = dict(note=note, sources=sources, output=pdf.digest(target.read_bytes()))
        pdf.atomic_write(out_dir / "made.json", json.dumps(notes, ensure_ascii=False, indent=1).encode())
        self.hands.files[name] = str(target)
        self.write("file_made", name=name, of=held, pages=len(writer.pages), bytes=target.stat().st_size)
        try:      # in the library too: what it is, for which posting, made of what
            from .. import materials

            materials.register_made(target, name, self.job_id, held, source_version_ids=source_ids,
                                    recipe={"sources": sources, "output": notes[name]["output"], "permissions": grants})
        except Exception:  # noqa: BLE001 - the file is made and in the run's hands whatever the library says
            import logging

            if self.job_id:
                self.hands.files.pop(name, None)
                raise
            logging.getLogger("autoapply.agent").exception("a made file could not be put in the library")
        return (f"Made {name!r}: {len(writer.pages)} page(s), {max(1, target.stat().st_size // 1024)} KB - {'; '.join(held)}. Upload it by that name, and say in your "
                "report what it holds.")

    def tailor_resume(self, instructions: str = "") -> str:
        """Have the applicant's résumé rewritten for this posting (the program's own writer: within what the applicant's
        settings allow, checked against the original) and add it to the files that may be uploaded."""
        if self.mode == "verify":
            return "This run only looks whether the application went out (see Mode)."
        from .. import db, material_inputs, tailor
        from ..models import Job

        if not self.job_id:
            return "No résumé can be rewritten here (this application is not one of the program's postings): use the résumé as it is."
        if material_inputs.tailoring_locked():
            return "This application has a résumé chosen for it: use that one."
        if self.mode == "send" and db.get_setting("tailor.review"):
            return ("The applicant looks at a résumé written just now before it goes out, and this record is already approved: "
                    "use the approved résumé.")
        if (tailor.settings().get("mode") or "off") == "off":
            return "The applicant has switched off rewriting their résumé for postings: use the résumé as it is."
        if tailor.base_doc() is None:
            return "There is no Word résumé of the applicant's to rewrite (only a Word file can be): use the résumé as it is."
        with db.session() as s:
            job = s.get(Job, self.job_id)
            s.expunge(job)
        try:
            doc = tailor.make(job, instructions=str(instructions)[:1000], automatic=True)
        except Exception as e:  # noqa: BLE001 - told to the agent: the application goes on with the résumé as it is
            self.write("resume", failed=f"{type(e).__name__}: {str(e)[:200]}")
            return f"The résumé could not be rewritten ({type(e).__name__}: {str(e)[:200]}): use the résumé as it is."
        info = doc.get("tailor") or {}
        if not doc.get("current"):
            why = "; ".join(map(str, info.get("problems") or [])) or "it came out the same as the original"
            self.write("resume", failed=why[:300])
            return f"Nothing usable came of rewriting it ({why[:400]}): use the résumé as it is."
        self.hands.files[doc["name"]] = doc["path"]
        self.write("resume", name=doc["name"])
        said = (f"The rewritten résumé is the file {doc['name']!r}: upload it wherever the form takes a résumé, in place of the general one "
                "(also where the general one was uploaded before).")
        if self.mode == "auto" and db.get_setting("tailor.review"):
            # the applicant's setting: a résumé written just now is looked at by them before it goes out
            self.mode = "prepare"
            said += (" The applicant has set that they look at a résumé written just now before it goes out: finish the application with it, "
                     "do not send it in this run, and report `ready`. The program then shows them the application with the résumé and takes their "
                     "approval itself: that is not a question to put to them.")
        return said

    def mail(self, minutes: int = 15, about: str = "") -> str:
        """What arrived in the applicant's mailbox in the last minutes from this site: a code, a confirmation link.
        Only mail that names the site or the employer; the mailbox is read, never written to."""
        from datetime import timedelta, timezone

        from .. import mail, mailbox

        self.mail_checked = True
        self.write("mail_attempt")
        try:
            got = mailbox.fetch(datetime.now(timezone.utc) - timedelta(minutes=max(1, min(int(minutes or 15), 120))), limit=25)
        except mail.GmailReconnect:
            self.mail_reconnect = True
            self.write("mail_unavailable", reason="reconnect")
            return ("The mailbox's authorization has run out; the applicant is told to renew it in the settings. For a code the site waits for now: ask_code. "
                    "For a link to open in a mail: tell them which mail and wait (wait_for_applicant). The employer account does not need registering again.")
        except Exception as e:  # noqa: BLE001 - no mailbox connected: the applicant reads it
            self.write("mail_unavailable", reason=type(e).__name__)
            return (f"The applicant's mailbox cannot be read right now ({type(e).__name__}). It may be a moment's trouble: try once more. If it still cannot be read and "
                    "the site waits for a code from a mail: ask_code. For a link in a mail: tell them which mail to open and wait (wait_for_applicant).")
        host = self.hands.page.url.split("/")[2].lower() if "//" in self.hands.page.url else ""
        words = {w for w in [*host.replace("www.", "").split(".")[:-1], *self.site.split(":", 1)[-1].replace("www.", "").split(".")[:-1], *str(about).lower().split()] if len(w) > 2}
        hits = [m for m in got if any(w in f"{m.sender} {m.subject} {m.body[:3000]}".lower() for w in words)]
        self.write("mail", found=len(hits))
        if not hits:
            return f"No mail about this site has arrived in the last {minutes} minutes (looked for: {', '.join(sorted(words)) or 'nothing to look for'}). It can take a minute: wait and ask again."
        return "\n\n".join(f"From: {m.sender}\nSubject: {m.subject}\nReceived: {m.date}\n{m.body[:2500]}" for m in hits[:3])

    def _host(self) -> str:
        from urllib.parse import urlparse

        try:
            return (urlparse(self.hands.page.url).hostname or "a-local-file").lower()      # (a page that is on no host is still a place)
        except Exception:  # noqa: BLE001
            return "a-local-file"

    def _homes(self) -> set[str]:
        from .. import auth, sites

        acct = auth.account(self.site) or {}
        return {h.lower() for h in [self.home, str(acct.get("host") or ""), *(sites.fact(self.site, "sign_in_hosts") or [])] if h}

    def _is_home(self, host: str) -> bool:
        from .. import auth

        homes = self._homes()
        return host in homes or (bool(host) and any(auth._site(host) == auth._site(h) and host.endswith(auth._site(h)) for h in homes))

    def _belongs_here(self, host: str) -> None:
        from .. import sites

        if not self._is_home(host):
            sites.set_fact(self.site, "sign_in_hosts", sorted({*(sites.fact(self.site, "sign_in_hosts") or []), host}))

    # --- what only the applicant can give, asked for while the run waits -------------------------------------------
    # A code runs out in minutes and an approved sign-in not much later: a run that ends there and is taken up again
    # tomorrow finds neither. So the run stays where it is, in the same window and session, the applicant is asked on
    # their to-do page (and on their phone), and what they give comes back to the agent as the tool's answer.
    def _place_now(self) -> str:
        """Where the window is, without what changes while a page stays the same page (its query, its fragment)."""
        from urllib.parse import urlsplit

        try:      # (asked of the page itself: what the browser's driver last heard may be a moment old)
            u = urlsplit(str(self.hands.page.evaluate("() => location.href")))
            return f"{u.netloc}{u.path}"
        except Exception:  # noqa: BLE001 - a window on its way somewhere is not where it was
            return ""

    def _address_now(self) -> str:
        """The window's address as the page itself gives it (what the browser's driver last heard may be a moment old:
        a page that has just gone on was still reported at the address it left)."""
        try:
            return str(self.hands.page.evaluate("() => location.href"))
        except Exception:  # noqa: BLE001
            return str(self.hands.page.url)

    def _wait_for_card(self, todo_id: int, left: Any = None) -> dict[str, Any] | None:
        """The card's payload once the applicant has dealt with it; None when they closed it, stopped the run, or the
        time is up. ``left``: says whether the page has gone on by itself - then what was waited for has happened,
        whether or not anybody pressed the card ({"went_on": True}). The time waited is theirs, not the run's."""
        from .. import db
        from ..models import Todo

        start = time.monotonic()
        try:
            while time.monotonic() - start < WAIT_MINUTES * 60:
                if (self.folder / STOP).exists():
                    return None
                with db.session() as s:
                    t = s.get(Todo, todo_id)
                    if t is None or t.status == "dismissed":
                        return None
                    if t.status == "done":
                        got = dict(t.payload or {})
                        t.payload = {k: v for k, v in got.items() if k != "code"}      # (a code is used once: not kept)
                        return got
                if left is not None and left():
                    return {"went_on": True}
                self._idle(2)
            return None
        finally:
            self._credit_wait(start)

    def _close_card(self, todo_id: int) -> None:
        from .. import db
        from ..models import Todo, now

        with db.session() as s:
            t = s.get(Todo, todo_id)
            if t is not None and t.status == "open":
                t.status, t.done_at = "dismissed", now()

    def _stops_for(self, kind: str, why: str) -> None:
        self.need, self.waiting = {"kind": kind, "why": str(why)[:600]}, str(why)[:600]

    def ask_code(self, what: str) -> str:
        what = " ".join(str(what).split())[:400]
        self.write("needs_applicant", need="code", why=what, url=self.hands.page.url)
        if self.card is None:
            self._stops_for("code", what)
            return "The applicant cannot be asked from here. This run is over: call report with outcome needs_you."
        todo = self.card("code", what, {})
        got = self._wait_for_card(todo)
        code = "".join(str((got or {}).get("code") or "").split())
        if code:
            self.write("code_given")
            return f"The applicant gives the code: {code}\nType it into the site now - a code runs out within minutes."
        self._close_card(todo)
        self._stops_for("code", what)
        return (f"No code came from the applicant in {WAIT_MINUTES} minutes. This run is over: call report with outcome needs_you, saying what you had done up to "
                "here. When they are back, the application is taken up again at once; have the site send a fresh code then and ask again.")

    def wait_for_applicant(self, why: str, window: bool = False) -> str:
        from .. import browser

        why = " ".join(str(why).split())[:400]
        # A page that stands between a sign-in and the site - a second factor's, a "checking your browser" - asks
        # something of the applicant only some of the time: a device it remembers passes in a second or two. Whether
        # this one asks is seen by whether it stays; nobody is rung up for a page that goes on by itself.
        was, until = self._place_now(), time.monotonic() + STAYS_SECONDS

        from . import verification
        completed = (False, True, "completed")
        already_completed = window and verification.probe(self.hands.page) == completed

        def progressed():
            nonlocal already_completed
            if self._place_now() != was:
                return True
            if not window:
                return False
            was_complete = already_completed
            already_completed = verification.probe(self.hands.page) == completed
            return already_completed and not was_complete

        while time.monotonic() < until:
            if progressed():
                at = self._address_now()
                self.write("went_on", url=at)
                return f"Nothing was asked of the applicant: the page went on by itself within a few seconds. The window is on {at} now. Look at it and go on."
            self._idle(0.5)
        if verification.observe_wait(self.hands.page, verification.probe(self.hands.page)):
            return "The site is temporarily unavailable. No applicant action is needed. Report the wait or choose a browser for recovery."
        self.write("needs_applicant", need="window" if window else "confirm", why=why, url=self.hands.page.url)
        if window and (getattr(getattr(self.hands.page, "context", None), "_background_only", False) or not browser.in_use()[1]):
            self._stops_for("window", why)
            return ("The applicant cannot see this window: it is hidden. This run is over: call report with outcome needs_you. When they are ready, the application is "
                    "taken up again in a window they can see; get back to this point and call wait_for_applicant again.")
        if self.card is None:
            self._stops_for("window" if window else "confirm", why)
            return "The applicant cannot be asked from here. This run is over: call report with outcome needs_you."
        if window:
            browser.show_window(self.hands.page)      # (opened out of the way: what they are asked to do is in it)
        todo = self.card("confirm", why, {"window": bool(window)})
        if window:
            self.hands.page._person_controls = True
        try:
            got = self._wait_for_card(todo, left=progressed)
        finally:
            if window:
                self.hands.page._person_controls = False
        if got is not None and got.get("went_on"):
            self._close_card(todo)      # (they did it; the card has nothing left to ask)
            self.write("applicant_done", went_on=True)
            return f"The page has gone on: the window is on {self._address_now()} now. Look at it and go on."
        if got is not None:
            self.write("applicant_done")
            return "The applicant says it is done. The window is yours again: look at what it shows now and go on."
        self._close_card(todo)
        self._stops_for("window" if window else "confirm", why)
        return (f"The applicant did not answer in {WAIT_MINUTES} minutes. This run is over: call report with outcome needs_you, saying what you had done up to here. "
                "When they are back, the application is taken up again at once" + (", in a window they can see." if window else "."))

    # --- the browser -----------------------------------------------------------------------------------------------
    def change_browser(self, why: str) -> str:
        from .. import browser, db
        from ..verification_recovery import current
        from . import verification

        ctx = current.get()
        waiting = ctx is not None and (ctx.get("handoff") == "restricted" or ctx.get("network") or ctx.get("retry_after"))
        if ctx is not None and not waiting:
            waiting = verification.observe_wait(self.hands.page, verification.probe(self.hands.page))
        now = browser.in_use()[0] or "playwright"
        other = "playwright" if now == "nodriver" else "nodriver"
        if other == "nodriver" and not db.get_setting("browser.nodriver_enabled"):
            return "The ordinary browser is switched off in the applicant's settings. The current browser remains selected."
        if ctx is not None:
            ctx["pinned"] = False
            if waiting:
                ctx["next_browser"] = other
        self.other_browser = other
        self.write("browser", was=now, to=other, why=str(why)[:400])
        if waiting:
            return (f"This run ends here. The application will resume automatically in {BROWSERS[other].split(' (')[0]} "
                    "once the site is available and its requested wait has passed. No further action is needed.")
        return (f"This run ends here. The application is taken up again at once in {BROWSERS[other].split(' (')[0]}; what you wrote down is in that run's "
                "brief. Stop now: no report is needed.")

    # The names of a page's buttons and links, with what their images say ("Sign in with ..." is often a logo with its
    # name as the image's text) - in the page's own frames and open shadow roots too, where a sign-in form often is.
    _NAMES = """() => { const out = [];
        const walk = (root) => { for (const e of root.querySelectorAll('*')) {
            if (e.shadowRoot) walk(e.shadowRoot);
            if (e.tagName === 'IFRAME') { try { if (e.contentDocument) walk(e.contentDocument); } catch (x) {} }
            if (!e.matches('a, button, [role=button], input[type=submit], input[type=button]')) continue;
            const t = [e.innerText || e.textContent, e.value, e.getAttribute('aria-label'), e.getAttribute('title'),
                       ...[...e.querySelectorAll('img[alt], [aria-label]')].map((i) => i.getAttribute('alt') || i.getAttribute('aria-label'))]
                      .filter(Boolean).join(' ').replace(/\\s+/g, ' ').trim();
            if (t && t.length <= 120) out.push(t); } };
        walk(document); return out; }"""

    def _offered_here(self) -> None:
        """Which "Sign in with ..." the page offers, read by the program when the sign-in is handed to the applicant: the
        site's card offers those the program holds a sign-in with (auth.sign_in_options). When the page cannot be read,
        what the site offers stays unknown (the card offers every sign-in held)."""
        from .. import browser, sites

        try:
            names = self.hands.page.evaluate(self._NAMES) or []
        except Exception as e:  # noqa: BLE001 - what the page offers is a help to the card, not the sign-in itself
            tolerated(e)
            return
        offered = [k for k, v in browser.identities().items() if any(re.search(r"\b" + re.escape(v["name"]) + r"\b", str(n), re.I) for n in names)]
        sites.set_fact(sites.account(self.site), "sso_offered", offered)

    def sign_in_by_hand(self, why: str) -> str:
        if self._try_saved_sign_in():
            return "The program tried the saved password on the recorded login host. The window is still yours: read the result and continue if signed in. If it still needs the applicant, hand it over again without another password attempt."
        self._offered_here()
        from ..say import say as T

        self.waiting = (T("server.humanize.couldntSignInAutomatically") if self.automatic_sign_in else str(why))[:600]
        self.write("needs_applicant", why=self.waiting, url=self.hands.page.url)
        return "The window is the applicant's from here. This run is over: call report with outcome needs_you, saying what you had done up to here."

    def _try_saved_sign_in(self) -> bool:
        if (self.mode not in ("auto", "send", "prepare", "hand_over", "status") or self.sending_started
                or self.waiting or self.need or self.password_attempted):
            return False
        from . import signin

        self.automatic_sign_in = signin.try_saved(self)
        return self.automatic_sign_in

    # --- the end ---------------------------------------------------------------------------------------------------
    def report(self, outcome: str, summary: str, answers: list[dict[str, Any]] | None = None, files: list[dict[str, Any]] | None = None,
               open: list[str] | None = None, confirmation: dict[str, Any] | None = None, sent: bool = False, not_sent: str = "") -> str:  # noqa: A002
        if outcome not in OUTCOMES:
            raise ValueError(f"outcome is one of {OUTCOMES}")
        private = getattr(self.hands.page, "_verification_private", False)
        if private:
            outcome, confirmation, sent, not_sent = "needs_you", None, False, ""
            answers, files, open = [], [], []
            from ..say import say as T
            summary = T("server.remote.verifyOnly" if self.sending_started else "server.remote.verifyBefore")
        if not private and not self.send_blocked and outcome == "needs_you" and self._try_saved_sign_in():
            return "The program tried the saved sign-in. Read the page again before reporting or handing it over."
        if outcome == "needs_you" and self.automatic_sign_in and self.waiting:
            summary = self.waiting
        if outcome == "submitted" and not (confirmation and all(str(confirmation.get(k) or "").strip() for k in ("words", "url", "ties_to_posting"))):
            raise ValueError("an application that went out is reported with its confirmation: the page's own words, its address, and what ties it to this posting")
        try:
            at = "" if private else str(self.hands.page.url)
        except Exception:  # noqa: BLE001
            at = ""
        shot = ""
        if outcome == "submitted" and self.job_id and not self.email_delivery:
            from ..verification_recovery import matches
            if not matches(confirmation, at, self.job_id):
                raise ValueError("Check the receipt against this posting. Give the receipt page URL and the posting title or "
                                 "requisition. If you saw this very form become its receipt, describe that link and set "
                                 "same_form. Do not use an application confirmation number as a posting ID. If the receipt "
                                 "names another posting's number, it is that posting's receipt, not this one's.")
        if outcome == "submitted":      # the page as it stands when the agent reports, which can be after a redirect
            try:
                (self.folder / "confirmation.png").write_bytes(self._picture(lambda: self.hands.page.screenshot(full_page=True)))
                shot = str(self.folder / "confirmation.png")
            except Exception:  # noqa: BLE001 - the words and the address are the evidence; the picture is beside them when there is one
                pass
        if outcome == "submitted" and self.submission:
            answers, files = self.submission["answers"], self.submission["files"]
        self.reported = {"outcome": outcome, "summary": str(summary)[:3000], "url": at, "answers": list(answers or []), "files": list(files or []), "open": [str(x) for x in (open or [])],
                         "confirmation": dict(confirmation or {}), "sent": bool(sent or outcome == "submitted"), "asked": list(self.asked),
                         "at": datetime.now().isoformat(timespec="seconds"), "mode": self.mode}
        if self.send_notes:
            self.reported["send_notes"] = list(self.send_notes)
        (self.folder / "record.json").write_text(json.dumps(self.reported, ensure_ascii=False, indent=1), encoding="utf-8")
        self.reported["not_sent"], self.reported["shot"] = str(not_sent)[:600], shot
        if outcome in ("submitted", "ready", "needs_you"):
            self.reported["material_snapshots"] = [
                {"name": str(f.get("file") or ""), "slot": str(f.get("field") or "")[:200],
                 "upload": Path(self.hands.uploaded[f["file"]]).relative_to(self.folder / UPLOADS).as_posix()
                 if f.get("file") in self.hands.uploaded and self.hands.snapshot_upload else ""}
                for f in self.reported["files"] if isinstance(f, dict) and isinstance(f.get("file"), str)
            ]
        self.write("report", outcome=outcome, summary=str(summary)[:600], open=len(open or []), sent=self.reported["sent"], not_sent=str(not_sent)[:600])
        return "recorded. The run is over: stop here."

    def tools(self) -> list[llm.Tool]:
        s, b = {"type": "string"}, {"type": "boolean"}
        arr = {"type": "array", "items": s}
        answer = {"type": "object", "properties": {"question": s, "entered": s, "from": {"type": "string", "description": "where the answer comes from: the profile's own line, the résumé, "
                  "an answer the applicant gave, or 'the form's default, left as it was'. What you asked the applicant with `ask` is not listed here again: it is on the record already"},
                  "sure": {"type": "string", "enum": ["yes", "fairly", "no"]},
                  "complete_history": {"type": "boolean", "description": "True for a field requiring all work history."},
                  "full_context": {"type": "boolean", "description": "True if changes elsewhere in the profile can change this answer."}},
                  "required": ["question", "entered", "from"]}
        gave = {"type": "object", "properties": {"field": s, "file": s}, "required": ["field", "file"]}
        conf = {"type": "object", "properties": {"words": s, "url": s, "ties_to_posting": s,
                "posting_id": {"type": "string", "description": "The site's job or requisition ID if shown, never the application or confirmation number."},
                "same_form": {"type": "boolean", "description": "You saw this posting's form become the receipt. Explain the connection in ties_to_posting."}},
                "required": ["words", "url", "ties_to_posting"]}

        def spec(required: list[str] | None = None, **props: Any) -> dict[str, Any]:
            return {"type": "object", "properties": props, "required": required or [], "additionalProperties": False}

        return [
            llm.Tool("log", "Write a line in this application's journal: a milestone, what you worked around.", spec(["text"], text=s), self.log),
            llm.Tool("sending", "Record the web submission before sending. Read the result before pressing submit. You may update this record during the same attempt. Give the final answers and uploaded files, "
                                "in review order, as in report. Omit credentials. Verify selected uploads on the final page. Reuse an existing attachment only after a verified readback. Resolve any errors and try again. Continue through codes, validation and confirmation. Check for a receipt and retry the form if needed.",
                     spec(["answers", "files"], button=s, answers={"type": "array", "items": answer}, files={"type": "array", "items": gave}), self.sending),
            llm.Tool("hand_window", "Give the window to the applicant, who looks the application over and presses the last button themselves (a run told to stop at the last step). "
                                    "Comes back when they are done.", spec(minutes={"type": "number"}), self.hand_window),
            llm.Tool("note", "Write down something that is true of this site for whoever applies here next. `about`: a recruiting system's name (workday, greenhouse ...) when it is "
                             "true of that system on every employer's site; empty for this site.", spec(["text"], text=s, about=s), self.note),
            llm.Tool("notes", "Read what is written down about a recruiting system.", spec(["about"], about=s), self.notes),
            llm.Tool("ask_applicant_fact", "A missing fact needed to fill this form. Never for review or approval.",
                     spec(["fact"], fact={"type": "string", "enum": list(self.FACTS)}), self.ask_fact),
            llm.Tool("request_document", "Only when no file of the applicant's fits an attachment the form or the posting requires (or it is a document "
                                         "only its issuer can produce and the applicant has none): use the selector of a single visible file control or portal "
                                         "requirement. When one file fits, upload it; when several fit, choose the best (newest when equal) and say so in your "
                                         "report. A slot whose label differs a little from the file's kind is a hint, not a refusal. Never use ask for documents.",
                     spec(["selector"], selector=s), self.request_document),
            llm.Tool("request_material_choice", "Several files fit one slot: the program notes it and you choose. Never ask for approval.",
                     spec(["files"], files=arr), self.material_choice),
            llm.Tool("ask", "Ask the applicant for something the form needs that none of their materials holds (profile, résumé, stories, earlier answers): "
                            "look there first, and write a list or a sentence yourself from what is there - that is not a question. `ref`: the field's "
                            "current ref from controls (the program reads its label and options). `question`: your own words to the applicant, plain and "
                            "specific. `tried`: where you looked and what you found or did not. One call for each thing the form asks - each box, each "
                            "list, each row of a grid: it becomes one line on their page that they answer with one choice or one entry, and an answer is kept under its "
                            "question for the applications after this one. A section with five skills, each with a list for years and a list for level, is ten calls, "
                            "not one question that describes the section. Never ask about internal approval. "
                            "Only suggest a value supported by the applicant's information; "
                            "they see it as your suggestion and can take it with one press. `why`: where the form asks it, and what your suggestion rests on. "
                            "`about`: 'applicant' when it is about them in general, 'job' when it is about this job only. `options`: the choices the form "
                            "offers, when it is a list the program cannot read (one that opens on a press) - open it and give them as written.",
                     spec(["ref", "question", "tried"], ref=s, question=s, tried=s, about=s, why=s, suggest=s, options=arr), self.ask_field),
            llm.Tool("answered", "Close a question that is open - one you asked in this run, or one an earlier run left. Either the applicant answered it by speaking to "
                                 "you while you worked, or you can answer it yourself now from their materials (the résumé, the profile, their documents, an earlier "
                                 "answer): a question the materials answer is not the applicant's to answer. `question`: as it was asked; `answer`: what is entered; "
                                 "`found`: where in their materials it is from - leave it out when the applicant said it.",
                     spec(["question", "answer"], question=s, answer=s, found=s), self.answered),
            llm.Tool("account", "What the program has on record for this site: the login name, whether a password is stored. Check again on the actual login page after a redirect before registering.", spec(), self.account),
            llm.Tool("type_password", "Have the applicant's password for this site typed into the password box `ref` (you do not see it), then press `then_click` (the sign-in or "
                                      "create-account button). `new`: make up and store a password first - for registering an account; a second box that wants the same "
                                      "password again is filled by a second call without `new`. The press is seen through for you: the answer says whether the "
                                      "form was sent, and the box is emptied afterwards - never send a sign-in form yourself after this tool. In the ordinary "
                                      "browser a sign-in form may already be filled in by the browser itself (the box shows 'filled (hidden)'): pressing its "
                                      "button sends what the browser has saved, which is another way in. Read the site's password rules first and pass them on: `length` "
                                      "(default 20) and `symbols`, the punctuation the site allows (default !@#$%^&*; empty for none).",
                     spec(["ref"], ref=s, then_click=s, new=b, length={"type": "number"}, symbols=s), self.type_password),
            llm.Tool("mail", "Read what this site has just sent to the applicant's mailbox: a verification code, a confirmation link (open the link with goto; type the code "
                             "into its box). `minutes`: how far back; `about`: the employer's or the system's name, to find the mail by.", spec(minutes={"type": "number"}, about=s), self.mail),
            llm.Tool("verify_attachment", "Read back the filename from one visible employer attachment row. After upload, wait for completion and call this with the row selector. For a dropdown verify its selected option before closing. On resume check existing attachments before uploading again.", spec(["file", "selector"], file=s, selector=s, package_selector=s), self.verify_attachment),
            llm.Tool("cover_letter", "Have a cover letter written for this posting, when the posting or the form asks for one and none is among the files. It becomes a file you can "
                                     "upload. `instructions`: anything the letter must take into account.", spec(instructions=s), self.cover_letter),
            llm.Tool("email_application", "For a posting that is applied to by e-mail (\"send your résumé to ...\"): hand the mail to the program, which sends it from the "
                                          "applicant's own mailbox - at once, or after they have looked at it, as they have set. `to`: the address the posting gives; "
                                          "`subject`: as the posting asks, else the role and the applicant's name; `body`: the mail's text, plain, in the posting's "
                                          "language, signed with their name; `files`: what to attach, by the names of the files (make_file first when the posting wants "
                                          "one document or a file name of its own). Ends this run. You never open a webmail site for this.",
                     spec(["to", "subject", "body"], to=s, subject=s, body=s, files=arr, cc=s), self.email_application),
            llm.Tool("inspect_pdf", "For a source PDF requiring redaction, inspect before upload. When verified_copy is returned, use that file directly without calling redact_pdf. Supported fields: student_id, birthdate, graduation_date, attendance_years. For resumes include expected graduation and education attendance when requested. Compare the returned regions with the source before upload. Set optional from the form, image_copy_allowed false if searchable or signed originals are required, upload_chosen true only with a matching applicant choice for a redacted copy. Respect pending or skipped decisions. Never substitute the original. A region marked `review` is one the program is not sure of: it is covered, unless you name its id in `keep` (only where it is a repeat of the field that need not be hidden, or a picture) - judge it against the source.", spec(["file","fields","optional","image_copy_allowed","upload_chosen"], file=s, fields=arr, optional=b, image_copy_allowed=b, upload_chosen=b, keep=arr), self.inspect_pdf),
            llm.Tool("redact_pdf", "After inspect_pdf reports ready, provide its file, version, fields and all approved region IDs. Upload the verified output by name.", spec(["file","version","fields","regions"], file=s, version=s, fields=arr, regions=arr), self.redact_pdf),
            llm.Tool("make_file", "Make one PDF out of the applicant's files, when a posting or a form wants them in another shape than you were given them: several "
                                  "put together in the order you give (\"résumé, cover letter and transcript as one document\"), some pages of one, or one under "
                                  "another file name (\"name the file Lastname_Firstname.pdf\"). `parts`: the files in order, each {file, pages} - `pages` like "
                                  "\"1-2,4\", all of them when left out; PDFs, Word documents and pictures go in. The result is a file you can upload, kept with "
                                  "this application. Nothing in the files is changed.",
                     spec(["name", "parts"], name=s, parts={"type": "array", "items": {"type": "object", "properties": {"file": s, "pages": s}, "required": ["file"],
                                                                                           "additionalProperties": False}}), self.make_file),
            llm.Tool("tailor_resume", "Have the applicant's résumé rewritten for this posting - reordered, and reworded where their settings allow, checked against the "
                                      "original. It becomes a file you can upload. Whether this application is better with one is yours to judge, from the posting and from "
                                      "what the brief says the applicant wants. `instructions`: anything the rewriting must take into account.", spec(instructions=s), self.tailor_resume),
            llm.Tool("ask_code", "Ask the applicant for a one-time code that the site sent them and that you cannot read yourself: it went to their phone, or `mail` could "
                                 "not read the mailbox. They type it on their to-do page; you get it back as this tool's answer and type it into the site. Waits up to "
                                 f"{WAIT_MINUTES} minutes, in this window and session. `what`: where the site says it sent the code and what it looks like, in the "
                                 "applicant's language (six digits, to the phone ending in 42).", spec(["what"], what=s), self.ask_code),
            llm.Tool("wait_for_applicant", "Wait while the applicant does something only they can do, then go on in the same window and session. `window` false: it happens "
                                           "away from this window - they approve a sign-in on their phone, tap a number in an authenticator app. `window` true: they must "
                                           "act in this browser window - a CAPTCHA, a puzzle, a passkey prompt. `why`: what they are to do, in their language. Read "
                                           "the page first: call this for what the page says it is waiting for, not for where the window happens to be - the "
                                           "page of a second factor often only passes through. The applicant is asked only if the page is still there after a few "
                                           f"seconds; the tool comes back when the page goes on or they say they are done (up to {WAIT_MINUTES} minutes).",
                     spec(["why"], why=s, window=b), self.wait_for_applicant),
            llm.Tool("change_browser", "Choose the other browser for the next run when it would help, for example with a broken form or a saved login. "
                                       "Ends this run. During a site interruption the choice takes effect after recovery. Respect site restrictions "
                                       "and leave human verification to the applicant.", spec(["why"], why=s), self.change_browser),
            llm.Tool("sign_in_by_hand", "Hand the sign-in to the applicant: a site whose password is not stored and that you cannot register on, a sign-in that is another "
                                        "service's own. If the program tries a saved sign-in first, read the result and continue. Otherwise the applicant signs in once and "
                                        "the next run uses that session. (A code, a CAPTCHA, or phone approval: ask_code, wait_for_applicant.)", spec(["why"], why=s), self.sign_in_by_hand),
            llm.Tool("report", "End the run. outcome: ready (everything is in, one press from sending, not sent) | submitted (it went out: give the confirmation) | "
                               "needs_you (only the applicant can go on) | cannot (say why, and what the page shows) | gone (the posting itself is no longer there: the "
                               "employer has taken it down or closed it - say what the page says and where else on their site you looked; the program takes it "
                               "off the applicant's list. Not for a site that turns the browser away, and not for a deadline you only suspect). `not_sent`: if you called `sending` in this run and the "
                               "application did not go out, what shows that it did not.",
                     spec(["outcome", "summary"], outcome={"type": "string", "enum": list(OUTCOMES)}, summary=s, answers={"type": "array", "items": answer},
                          files={"type": "array", "items": gave}, open=arr, confirmation=conf, sent=b, not_sent=s), self.report),
        ]


def _keep_scene(folder: Path, hands: Any, desk: Any) -> None:
    """Where the run stopped, for the next one: every run after an application's first used to find its way back to
    the form and look at what was filled before doing anything (most of the work of an application, on the record)."""
    try:
        url, title = str(hands.page.url), str(hands.page.title())
        shown = desk.clean(hands.controls())
    except Exception:  # noqa: BLE001 - the window is gone: nothing to say about where it was
        return
    (folder / SCENE).write_text(json.dumps({"at": datetime.now().isoformat(timespec="seconds"), "url": url, "title": title[:200], "controls": str(shown)[:4000]},
                                           ensure_ascii=False), encoding="utf-8")


def scene_text(folder: Path) -> str:
    try:
        sc = json.loads((folder / SCENE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return (f"WHERE THE LAST RUN STOPPED ({sc.get('at')}): {sc.get('title')!r} at {sc.get('url')}. That address may open straight at that step of the form "
            "(or it may have to be reached again from the posting). What the page showed then - check it against what it shows now rather than "
            f"going over every field again:\n{sc.get('controls')}")


def journal_text(folder: Path, files=None) -> str:
    """What earlier runs wrote down, for the next one: the agent's own lines, what it asked, how each run ended."""
    from . import approval

    p = folder / "journal.jsonl"
    if not p.exists():
        return ""
    out: list[str] = []
    tools: list[str] = []        # the tool calls of the run being read, for a run that was cut off without a word
    ended = True

    def cut_off() -> None:
        if not ended:
            out.append("THE RUN WAS CUT OFF HERE WITHOUT A REPORT (the program or the browser stopped). Its last actions were:\n  " + "\n  ".join(tools[-14:]))

    for ln in p.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        kind = e.get("kind")
        if kind == "run":
            cut_off()
            ended, tools = False, []
            out.append(f"{e['at']} A RUN BEGAN (mode: {e.get('mode')})")
        elif kind == "tool":
            tools.append(f"{e.get('tool')} {json.dumps(e.get('input') or {}, ensure_ascii=False)[:160]} -> {str(e.get('output') or '')[:140]}")
        elif kind == "log":
            out.append(f"{e['at']} {e['text']}")
        elif kind == "report":
            ended = True
            out.append(f"{e['at']} RUN ENDED: {e.get('outcome')} - {e.get('summary')}")
        elif kind == "ended":
            ended = True
            out.append(f"{e['at']} RUN ENDED WITHOUT A REPORT ({e.get('why')}), after {e.get('steps')} tool calls")
        elif kind == "file_given":
            name = e.get("file")
            path = (files or {}).get(name)
            match = "version not checked"
            if path and Path(path).is_file():
                match = ("same bytes as current selection" if approval.content_digest(path) == e["digest"]
                         else "different bytes from current selection")
            out.append(f"{e['at']} Gave {name!r} to the browser as {e['alias']!r} ({match}). Check the current site row for acceptance.")
        elif kind == "attachment_observed":
            out.append(f"{e['at']} The site showed attachment {e.get('file')!r} at {e.get('url')}. Check the current row before uploading again.")
        elif kind == "needs_applicant":
            out.append(f"{e['at']} WAITED FOR THE APPLICANT: {e.get('why')}")
        elif kind == "ask":
            out.append(f"{e['at']} asked the applicant: {e.get('question')}")
        elif kind == "said":
            out.append(f"{e['at']} THE APPLICANT SAID, while the run worked: {e.get('text')}")
    cut_off()
    return "\n".join(out)


def _watch_dialogs(fn):
    from functools import wraps
    from .upload_recovery import Dialogs

    @wraps(fn)
    def watched(page, *args, **kwargs):
        dialogs = Dialogs()
        try:
            dialogs.watch(page)
            return fn(page, *args, **kwargs, _dialogs=dialogs)
        finally:
            dialogs.close()
    return watched


@_watch_dialogs
def apply(page: Any, posting: brief.Posting, applicant: brief.Applicant, folder: Path, *, mode: str = "prepare", answers: dict[str, str] | None = None,
          job_id: int | None = None, record: dict[str, Any] | None = None, budget: dict[str, float] | None = None, on_hand: Any = None, heard: int | None = None, on_checkpoint: Any = None, email_delivery: bool = False, card: Any = None,
          changed_browser: bool = False, mail_out: Any = None, manifest_id: int | None = None,
          before_send: Any = None, check_access: Any = None, _dialogs=None) -> Result:      # noqa: PLR0913
    """Run the agent on one application, on ``page``. Everything it leaves behind is in ``folder``."""
    from .. import agentbudget, sites
    from . import approval

    bound_manifest, bound_before, bound_check = _guards.get()
    manifest_id = bound_manifest or manifest_id
    before_send, check_access = bound_before or before_send, bound_check or check_access
    if job_id and not check_access:
        # A standalone run has no application manifest or delivery reservation.
        if mode in ("send", "auto"):
            from ..delivery_review import Conflict
            raise Conflict("approval_required")
        applicant = brief.applicant_on_file(job_id=job_id)
    site = brief.site_key(posting.url)
    hands = Hands(page, files=applicant.files, shots=folder / "shots")
    hands.dialogs = _dialogs
    hands.manifest_id = manifest_id
    previous = getattr(page, "_review_uploads", None)
    if mode == "send" and previous:
        hands.uploaded.update(previous)
    hands.snapshot_upload = lambda path, alias="": snapshot_upload(folder, path, alias)
    from urllib.parse import urlparse as _urlparse

    hands.supplement_targets = getattr(applicant, "supplement_targets", {})
    hands.package_id = getattr(applicant, "package_id", None)
    hands.converted = getattr(applicant, "converted", [])
    desk = Desk(folder, hands, site=site, mode=mode, login=applicant.login, answers=answers, job_id=job_id, home=_urlparse(posting.url).hostname or "", on_hand=on_hand, heard=heard)
    desk._evaluation_origin = posting.url
    hands.on_upload = lambda name, path: desk.write("file_given", file=name, alias=Path(path).name, digest=approval.content_digest(path))
    hands.check_attachment = desk.check_attachment
    desk.on_checkpoint = on_checkpoint
    desk.before_send, desk.check_access = before_send, check_access
    desk.card, desk.changed_browser, desk.mail_out = card, changed_browser, mail_out
    desk.email_delivery = email_delivery
    if record is None and (folder / "record.json").exists():
        try:
            record = json.loads((folder / "record.json").read_text(encoding="utf-8"))
        except ValueError:
            record = None
    per_run = agentbudget.for_kind("apply")
    left = budget or {"steps": per_run.steps, "seconds": per_run.seconds}      # what this application has left over all its runs, when that is less than a run's share
    if not check_access:  # Standalone runs have no worker to consume the previous run's stop.
        (folder / STOP).unlink(missing_ok=True)
    elif (folder / STOP).exists():
        return Result(stopped="stopped")
    budget = _Budget(int(max(1, min(per_run.steps, left["steps"]))), max(60.0, min(per_run.seconds, left["seconds"])), folder)
    desk.budget = budget
    system, book = brief.playbook_for(posting.url)
    systems = sorted({*brief.playbooks(), *(k.split(":", 1)[1] for k in _keys_with_notes() if k.startswith("system:"))} - {system})
    known = "\n\n".join(x for x in ((f"About {system} (the system this site runs on):\n" + brief.about(system)) if system else "", sites.notes(site)) if x)
    from .. import browser as _browser

    used, seen = _browser.in_use()
    where = (f"This run works in {BROWSERS.get(used or 'playwright', used)}. Its window is "
             + ("on the applicant's screen." if seen else "hidden from the applicant.")
             + (" The application was moved here from the other browser by the run before this one." if changed_browser else ""))
    goal = brief.goal(posting, applicant, mode=mode, site_notes=known, systems=systems, journal="\n\n".join(x for x in (journal_text(folder, applicant.files), scene_text(folder)) if x),
                      record=record, answers=answers, browser=where,
                      account=desk.account(), budget=f"About {budget.steps} tool calls and {int(budget.seconds // 60)} minutes for this run. Log where you are before it runs out.")
    if desk.asked:
        goal += ("\n\nQuestions earlier runs left open for the applicant, not answered since:\n" + "\n".join(f"- {q['question']}" for q in desk.asked)
                 + "\nLook at each again with what you have now. One their materials answer is yours: enter it and close it with `answered` (`found`: where it is "
                   "from). Only one that nothing of theirs answers stays open.")
    goal += "\n" + approval_instructions(mode == "send" and record and record.get("approved_by_the_applicant"))
    (folder / "brief.md").write_text(goal, encoding="utf-8")
    desk.write("run", mode=mode, url=posting.url)
    began, res = time.monotonic(), Result()
    navigation_limit = min(60.0, budget.seconds)
    try:
        if previous is None or mode != "send":
            response = page.goto(posting.url, wait_until="domcontentloaded", timeout=int(navigation_limit * 1000))
            from .. import verification_recovery as recovery
            ctx = recovery.current.get()
            if ctx and mode != "verify" and recovery.navigation(ctx, response, page):
                desk.write("site_unavailable", maintenance=ctx["maintenance"], retry_after=ctx["retry_after"])
                return res
    except Exception as e:  # noqa: BLE001 - the agent sees what the window shows and decides
        from ..errors import SiteDown, unreachable
        if (unreachable(e) or type(e).__name__ == "TimeoutError") and str(page.url or "") in ("", "about:blank", "chrome-error://chromewebdata/"):
            from ..verification_recovery import current
            if current.get():
                current.get().update(network=True, blocked_url=posting.url)
            raise SiteDown(f"{posting.url}: {type(e).__name__}") from e
        desk.write("log", text=f"(the program could not open the posting's address by itself: {type(e).__name__})")
    navigation = time.monotonic() - began
    from . import site_wait
    stop_observing = site_wait.observe_documents(page) if mode != "verify" else None
    try:
        out = llm.agent(goal, desk.guard(hands.tools() + desk.tools()), system=brief.manual(), kind="apply", on_step=desk.step, budget=budget)
        res.stopped, res.steps, res.said = out.stopped or "end_turn", len(out.steps), (out.final_text or "")[:2000]
        res.usage = dict(out.budget or {})
    except llm.LLMError as e:
        res.stopped = f"{type(e).__name__}: {str(e)[:300]}"
        res.usage = budget.summary()
    finally:
        if stop_observing:
            stop_observing()
        if desk.submission_observation:
            desk.submission_observation.finish()
    # A fallback provider returns only its own steps. The budget spans all providers.
    res.steps = max(res.steps, budget.used)
    if mode != "verify" and not getattr(hands.page, "_verification_private", False):
        from .. import verification_recovery as recovery
        from . import verification
        ctx = recovery.current.get()
        # The final click may have redirected to a restriction immediately before
        # report, without a subsequent read or another guarded tool call.
        if ctx:
            state = verification.probe(hands.page)
            if reason := verification.observe_wait(hands.page, state):
                if desk.other_browser:
                    ctx["next_browser"] = desk.other_browser
                desk.write("site_unavailable", maintenance=reason == "maintenance", restricted=reason == "restricted")
            else:
                verification.clear_wait_if_ready(ctx, hands.page, state)
    if res.steps and not getattr(hands.page, "_verification_private", False):
        _keep_scene(folder, hands, desk)
    res.need = dict(desk.need)
    res.used_files = dict(hands.files)
    if desk.mailed:
        res.outcome, res.record = "mailed", {"outcome": "mailed", "mail": dict(desk.mailed), "asked": []}
    elif desk.other_browser and (desk.reported is None or desk.reported["outcome"] != "submitted"):
        res.outcome, res.record = "other_browser", {"outcome": "other_browser", "browser": desk.other_browser, "asked": list(desk.asked)}
    elif desk.reported is not None:
        res.outcome, res.record = desk.reported["outcome"], desk.reported
    elif desk.waiting:
        res.outcome, res.record = "needs_you", {"outcome": "needs_you", "summary": desk.waiting, "asked": list(desk.asked)}
    else:
        desk.write("ended", why=res.stopped, steps=res.steps)
    if desk.supplement_evidence:
        res.record["supplement_evidence"] = desk.supplement_evidence
        res.record["supplement_anchors"] = desk.supplement_anchors
    if desk.supplements and res.outcome in ("", "needs_you", "cannot", "ready") and not desk.waiting:
        res.record.update(supplements=desk.supplements, asked=list(desk.asked), mode="prepare")
        res.outcome = "ready"
    elif desk.material_task and not desk.waiting and not desk.asked and res.outcome != "submitted":
        res.outcome = "material_pending"
        res.record["material_task"] = desk.material_task
    if desk.mail_reconnect and res.outcome in ("needs_you", "cannot", ""):
        res.outcome = "mail_reconnect"
    if desk.upgrade_checkpoint and res.outcome not in ("submitted", "material_pending", "mail_reconnect", "needs_you", "ready"):
        res.outcome = "upgrade_checkpoint"
    res.unheard = desk.words()
    for w in res.unheard:      # said too late for this run: on the journal all the same, for the applicant and for the next run
        desk.write("said", text=w, late=True)
    elapsed = time.monotonic() - began
    active = max(0, elapsed - desk.human_seconds - max(0, navigation - navigation_limit))
    res.seconds = round(min(budget.seconds, active), 1)
    res.usage.update(navigation_seconds=round(navigation, 1), human_seconds=round(desk.human_seconds, 1), elapsed_seconds=round(time.monotonic() - began, 1))
    if mode == "prepare" and res.outcome == "ready" and hands.page is page:
        page._review_uploads = dict(hands.uploaded)
    return res


def _keys_with_notes() -> list[str]:
    from .. import db
    from ..models import Site

    try:
        with db.session() as s:
            return [r.key for r in s.query(Site) if r.notes]
    except Exception as e:  # noqa: BLE001 - a brief without the list of systems is still a brief
        tolerated(e)
        return []
