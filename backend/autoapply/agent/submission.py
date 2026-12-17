"""Bounded, passive observations of a final application click. No raw payloads in the journal."""
import json
import re
import time
from urllib.parse import urlsplit


_RULES = (
    ("verification", r"captcha|turnstile|bot detection|challenge required|human verification|verification failed|invalid input response|timeout or duplicate"),
    ("server_error", r"internal server error|bad gateway|gateway timeout"),
    ("duplicate", r"already (?:been )?(?:applied|submitted)|duplicate (?:candidate|application)|application already exists|already have an application"),
    ("application_limit", r"application limit|too many applications|maximum number of applications|cooldown period"),
    ("session", r"csrf|session expired|invalid token|expired token|token expired|authentication credentials were not provided|not authenticated|authentication required|login required"),
    ("required", r"this field is required|missing required|field required"),
    ("file_format", r"file type|file format|mime type|pdf parsing"),
    ("file_size", r"file too large|file size|payload too large"),
    ("timeout", r"timed? out|timeout"),
    ("rate_limit", r"rate limit|too many requests|throttl"),
    ("closed", r"job (?:is )?(?:closed|expired)|no longer accepting"),
    ("attachment", r"invalid file|file size|file too large|unsupported file|attachment error"),
    ("validation", r"invalid (?:input|field|email|phone|location)|required field|validation error|not a valid|bad request|invalid data"),
    ("denied", r"access denied|forbidden|unauthorized|permission denied|not authorized|not permitted|not allowed"),
    ("generic_failure", r"unable to apply"),
    ("temporary", r"try again later|temporarily unavailable"),
)


def classify(message):
    # Emit only stable categories. Even a server's 'code' may be a personal identifier.
    text = re.sub(r"[_-]+", " ", str(message)[:65536].casefold())
    return next((category for category, pattern in _RULES if re.search(pattern, text)), "")


_ERROR_CODES = frozenset("""
    UNAUTHORIZED FORBIDDEN AUTHENTICATION_REQUIRED NOT_AUTHENTICATED PERMISSION_DENIED
    INVALID_TOKEN TOKEN_EXPIRED SESSION_EXPIRED CSRF_FAILED INVALID_CAPTCHA CAPTCHA_REQUIRED
    CAPTCHA_FAILED CAPTCHA_VALIDATION_FAILED VERIFICATION_FAILED INVALID_TURNSTILE_TOKEN
    DUPLICATE_APPLICATION ALREADY_APPLIED VALIDATION_ERROR RATE_LIMITED INVALID_INPUT_RESPONSE
    TIMEOUT_OR_DUPLICATE INVALID_INPUT_SECRET MISSING_INPUT_RESPONSE
""".split())

# Only literal route vocabulary, never user-defined slugs, identifiers or query parameters.
_SEGMENTS = frozenset("""
    api v1 v2 v3 v4 public private external internal graphql rest recruiting recruitment
    ats job jobs job-board job-boards job-board-postings postings posting job-postings
    job-posting job-post job-posts job-listings careers career career-page careers-page
    board boards job-board-posting job-listing job-application-form apply-job apply-for-job
    submit-application-form job-application-submission submit-candidate submit-application-data
    public-job-posting public-job-postings public-job-application public-job-applications
    candidate-application application-submission submissions submit-form apply-form application-data
    forms-api candidate-portal careers-site career-site apply-to-job-posting apply-to-posting
    jobs-board job-portal postings-api job-openings opening openings job-opening
    submit-job-application-form check-application application-submissions new save send
    candidate candidates candidate-applications application applications apply submit create
    job-applications job-application submit-application submit-job-application apply-to-job
    application-form application-forms form forms answers fields custom-fields questions
    token tokens refresh auth login session sessions authenticate authentication oauth
    csrf csrf-token upload uploads attachment attachments file files resume document documents
    challenge challenges challenge-platform captcha recaptcha turnstile verify verification
    validate validation cdn-cgi platform flow analytics telemetry events track collect
    logs metrics status check data web backend user users me account accounts company companies
""".split())


def route_evidence(path):
    parts = [re.sub(r"([a-z])([A-Z])", r"\1-\2", s).replace("_", "-").lower() for s in path.split("/") if s][:20]
    safe = [s if s in _SEGMENTS else ":id" for s in parts]
    words = set(safe)
    if words.intersection({"challenge", "challenges", "challenge-platform", "captcha", "recaptcha", "turnstile"}):
        role = "verification"
    elif words.intersection({"upload", "uploads", "attachment", "attachments", "analytics", "telemetry", "events", "track", "collect", "logs", "metrics"}):
        role = "auxiliary"
    elif words.intersection({"token", "tokens", "refresh", "auth", "login", "session", "sessions", "authenticate", "authentication", "oauth", "csrf", "csrf-token"}):
        role = "session"
    elif any(re.search(r"(?:^|-)(?:apply|applications?|submit|submissions?)(?:-|$)", word) for word in words):
        role = "possible_submission"
    else:
        role = "unknown"
    return {"route": "/" + "/".join(safe), "role": role}


def summarize(status, body):
    result = {"status": int(status)}
    if not body or len(body) > 65536:
        return result
    try:
        value = json.loads(body)
    except (ValueError, TypeError, RecursionError):
        value = None
    if isinstance(value, dict):
        if status >= 400 or value.get("error") or value.get("errors"):
            fields = set()
            def identify(obj, depth=0):
                if depth > 6:
                    return
                if isinstance(obj, list):
                    for item in obj[:30]:
                        identify(item, depth + 1)
                if isinstance(obj, dict):
                    for key, item in obj.items():
                        if key in ("email", "phone", "phoneNumber", "location", "resume", "coverLetter",
                                   "customQuestions", "firstName", "lastName", "pronouns", "attachments"):
                            fields.add(key)
                        identify(item, depth + 1)
            identify(value.get("errors") or value.get("error") or value.get("detail"))
            if fields:
                result["fields_present"] = sorted(fields)
        errors = [value[k] for k in ("error", "errors", "errorCode", "detail", "message", "code", "non_field_errors")
                  if value.get(k)]
        if errors:
            result["reason"] = classify(errors) or "unclassified"
            for obj in (value, value.get("error"), value.get("detail")):
                if isinstance(obj, dict):
                    code = obj.get("errorCode") or obj.get("code")
                    if isinstance(code, str) and code.upper().replace("-", "_") in _ERROR_CODES:
                        result["error_code"] = code.upper().replace("-", "_")
                        break
        elif status >= 400:
            result["reason"] = classify(body) or "unclassified"
    elif status >= 400:
        result["reason"] = classify(body) or "unclassified"
    return result


def candidate(method, url, origin):
    target = urlsplit(url)
    if method not in ("POST", "PUT", "PATCH") or target.scheme not in ("http", "https"):
        return False
    path = target.path.lower()
    if re.search(r"analytics|telemetry|/track\b|/logs?\b|/metrics|/events?\b|/collect\b|/upload", path):
        return False
    return target.netloc == origin or bool(re.search(r"appl(?:y|ication)|candidate|/jobs?/|graphql|/submit", path))


# Only the hit element and its ancestors are inspected. No form values leave the page.
_ARM = """([x,y,known]) => {
 let doc=document, hit, target=known?window.__aaAt:null;
 while(doc){
   hit=doc.elementFromPoint(x,y);
   while(hit?.shadowRoot?.elementFromPoint(x,y) && hit.shadowRoot.elementFromPoint(x,y)!==hit)
     hit=hit.shadowRoot.elementFromPoint(x,y);
   if(!hit || hit===target || !hit.contentDocument) break;
   let rect=hit.getBoundingClientRect(); x-=rect.left; y-=rect.top; doc=hit.contentDocument;
 }
 if(!hit || (known && !target?.contains(hit)) || doc.readyState==='loading'
    || hit.closest(':disabled,[aria-disabled=true],[inert]')) return false;
 const button=hit.closest('button,input,[role=button]')||target||hit;
 const inputs=new Set([...doc.querySelectorAll('input,select,textarea')].filter(e=>!e.disabled && e.getClientRects().length));
 const state=window.__aaTrace={button,inputs,clicked:false};
 state.listener=e=>{if(e.composedPath().includes(button)) state.clicked=true};
 doc.addEventListener('click',state.listener,true);
 return true;
}"""
_STATE = """() => {
 const s=window.__aaTrace, b=s?.button;
 return [s?.clicked??null,!!(b?.isConnected && (b.matches(':disabled,[aria-disabled=true],[aria-busy=true]')
   || b.form?.matches('[aria-busy=true]'))),
   (document.body?.innerText||'').slice(-6000),
   !!s?.inputs && [...b.ownerDocument.querySelectorAll('input,select,textarea')].some(
      e=>!s.inputs.has(e) && !e.disabled && e.getClientRects().length)];
}"""
_CLEAR = """()=>{const s=window.__aaTrace;if(s){
 s.button.ownerDocument.removeEventListener('click',s.listener,true);delete window.__aaTrace}}"""


_TERMINAL = re.compile(r"unable to apply|application received|thank you for applying|application has been submitted|already applied(?!\s*[?？])", re.I)
_STALL_SECONDS = 30


class NotPressed(ValueError):
    """The press was refused before anything reached the page."""


class Observation:
    def __init__(self, page, write, *, handoff=None):
        self.page = page
        self.handoff = handoff
        self.write = write
        self.events = []
        self.stop = None
        self.origin = urlsplit(page.url).netloc
        self.pending = {}
        self.writes = []
        self.dropped = 0
        self.started = time.monotonic()
        self.clicked = None
        self.outcome = "unobserved"
        self.reason = ""
        self.baseline = ""
        self.prior_signals = set()
        self.challenge_activity = False
        self.decision = "not_checked"
        self.probes = 0
        self.failure_ms = None
        self.page_failure_ms = None
        self.checkpoint = None
        self.handed = False
        self.receipt_seen = False
        self.result = None

    def elapsed(self):
        return int((time.monotonic() - self.started) * 1000)

    def begin(self, key, method, url):
        if re.search(r"captcha|turnstile|/challenge[-_/]", urlsplit(url).path, re.I):
            self.challenge_activity = True
        if method not in ("POST", "PUT", "PATCH", "DELETE"):
            return
        if len(self.writes) >= 128:
            self.dropped += 1
            return
        row = dict(sequence=len(self.writes) + 1, **route_evidence(urlsplit(url).path),
                   method=method, same_host=urlsplit(url).netloc == self.origin,
                   candidate=candidate(method, url, self.origin), start_ms=self.elapsed(), state="pending")
        self.writes.append(row)
        self.pending[key] = row

    def headers(self, key, status, headers=None):
        if key in self.pending:
            self.pending[key]["status"] = int(status)
            from ..verification_recovery import retry_seconds
            delay = retry_seconds(headers)
            if delay:
                self.pending[key]["retry_after"] = delay

    def complete(self, key, body="", failure=None):
        row = self.pending.pop(key, None)
        if row is None:
            return
        row["end_ms"] = self.elapsed()
        if failure is not None:
            text = str(failure).lower()
            row["state"] = "cancelled" if "abort" in text or "cancel" in text else "failed"
            row["failure"] = next((k for k in ("timed_out", "connection_reset", "refused", "blocked",
                                               "name_not_resolved", "empty_response", "disconnected", "cors")
                                   if k in text), "transport")
        elif "status" in row:
            row["state"] = "finished"
            summary = summarize(row["status"], body)
            row.update(summary)
            if row["candidate"] and len(self.events) < 12:
                self.events.append(summary)
        else:
            row["state"] = "no_status"

    def start(self):
        try:
            if hasattr(self.page, "observe_submission"):
                self.stop = self.page.observe_submission(self)
            else:
                handlers = {"request": lambda r: self.begin(r, r.method, r.url),
                            "response": lambda r: self.headers(r.request, r.status),
                            "requestfailed": lambda r: self.complete(r, failure=r.failure or "failed"),
                            "requestfinished": self.finished}
                self.stop = lambda: [self.page.remove_listener(k, fn) for k, fn in handlers.items()]
                for event, handler in handlers.items():
                    self.page.on(event, handler)
        except Exception:
            self.write("submission_diagnostic", state="listener_unavailable")

    def finished(self, request):
        if request not in self.pending:
            return
        body = ""
        try:
            response = request.response()
            headers = response.headers
            self.headers(request, response.status, headers)
            if ("json" in headers.get("content-type", "") or response.status >= 400) and int(headers.get("content-length") or 0) <= 65536:
                body = response.text()
        except Exception:
            pass
        self.complete(request, body)

    def arm(self, x, y, known):
        from . import verification

        self.outcome = "not_ready"
        before = self.page.evaluate("() => document.body.innerText.slice(-6000)")
        self.baseline = classify(before)
        self.prior_signals = set(_TERMINAL.findall(before.lower()))
        for _ in range(12):
            state = verification.probe(self.page)
            if state is None:
                # Navigation can detach the document between locating and pressing the control.
                self.decision = "probe_unavailable"
                self.page.wait_for_timeout(150)
                continue
            if state[0]:
                self.decision = "before_click"
                self.outcome = (self.handoff or verification.handoff)(self.page, self.write, pressed=False, checkpoint=self.checkpoint)
                raise ValueError("Verification interrupted submission. Recheck the page and decide how to continue.")
            if self.page.evaluate(_ARM, [x, y, known]):
                self.decision = "precheck_clear"
                self.outcome = "armed"
                return
            self.page.wait_for_timeout(150)
        raise NotPressed("Final button disabled, covered or moved. Nothing was pressed.")

    def wait(self, timeout=120):
        from . import verification
        start = time.monotonic()
        next_probe = start
        visible_since = None
        busy_seen = False
        quiet = None
        self.outcome = "timeout"
        while time.monotonic() - start < timeout:
            try:
                self.page.wait_for_timeout(250)
                clicked, busy, text, *changed = self.page.evaluate(_STATE)
            except Exception:
                if self.page.is_closed():
                    self.outcome = "closed"
                    break
                continue
            if clicked is not None:
                self.clicked = clicked
            # A new form step needs the agent, even while a background challenge is active.
            if changed and changed[0]:
                self.outcome = "input_requested"
                break
            busy_seen |= busy
            reason = classify(text)
            if reason and reason != self.baseline:
                self.reason = reason
            signals = set(_TERMINAL.findall(text.lower())) - self.prior_signals
            receipt = bool(signals - {"unable to apply"})
            self.receipt_seen |= receipt
            if "unable to apply" in signals and self.page_failure_ms is None:
                self.page_failure_ms = self.elapsed()
                next_probe = time.monotonic()
            terminal = bool(signals)
            if self.reason and self.reason != "verification" and any(w["candidate"] and w.get("status", 0) >= 400 for w in self.writes):
                terminal = True
            now = time.monotonic()
            denied = any(w.get("status") in (401, 403) for w in self.writes)
            if ((terminal and not receipt) or denied) and self.failure_ms is None:
                self.failure_ms = self.elapsed()
                next_probe = now
            if receipt and not self.handed:
                if self.decision != "receipt_signal":
                    verification.probe(self.page)
                self.decision = "receipt_signal"
                visible_since = None
            if not receipt and not self.handed and now >= next_probe:
                from ..verification_recovery import evidence
                _, rejected, _ = evidence(dict(writes=self.writes, click_seen=self.clicked,
                                               dropped=self.dropped, receipt_seen=self.receipt_seen,
                                               page_reason=self.reason))
                if rejected:
                    self.decision = "verification_rejected"
                    terminal = True
                next_probe = now + 1
                state = verification.probe(self.page)
                self.probes += 1
                active = bool(state and state[0])
                self.decision = "visible" if active else "clear" if state else "probe_unavailable"
                visible_since = (visible_since or now) if active else None
                stalled = not terminal and self.challenge_activity and now - start >= _STALL_SECONDS and clicked is True
                if stalled and state and not active and not self.reason and not self.dropped:
                    # A background challenge can finish after the application POST. A 2xx
                    # calls for a receipt check, never proof of delivery or another click.
                    writes = [w for w in self.writes if w["role"] in ("possible_submission", "unknown")]
                    if (any(w["candidate"] and w["route"].endswith(("/apply", "/submit")) for w in writes)
                            and all(w["state"] == "finished" and 200 <= w["status"] < 300
                                    and not w.get("reason") for w in writes)):
                        self.decision = "awaiting_receipt"
                        self.outcome = "settled"
                        break
                if stalled and not active and not rejected:
                    self.decision = "inspect_page"
                    self.outcome = "settled"
                    break
                if not rejected and active and (terminal or denied or now - visible_since >= 2 or stalled):
                    self.decision = "visible_challenge"
                    self.handed = True
                    handoff = self.handoff or verification.handoff
                    result = handoff(self.page, self.write, pressed=True, stalled=not active, checkpoint=self.checkpoint)
                    if result != "check_result":
                        self.outcome = result
                        break
                    start = time.monotonic()
                    quiet = None
                    continue
            if (visible_since or (self.challenge_activity and clicked is True)) and not self.handed and not terminal:
                continue
            if not self.pending and (terminal or (not busy and (busy_seen or clicked is None or clicked is True))):
                quiet = quiet or now
                if now - quiet >= 1:
                    self.outcome = "page_signal" if terminal else "settled"
                    break
            else:
                quiet = None
            if clicked is False and not self.writes and now - start >= 4:
                self.outcome = "click_not_seen"
                break
        self.finish()

    def finish(self):
        if self.result is not None:
            return self.result
        if self.stop:
            try:
                self.stop()
            except Exception:
                pass
            self.stop = None
        try:
            reason = classify(self.page.evaluate("() => document.body.innerText.slice(-6000)"))
            if reason != self.baseline:
                self.reason = self.reason or reason
            self.page.evaluate(_CLEAR)
        except Exception:
            pass
        self.result = {"responses": list(self.events), "page_reason": self.reason}
        self.write("submission_diagnostic", state="observed", **self.result, writes=list(self.writes),
                   handoff_decision=self.decision, probe_count=self.probes, challenge_activity=self.challenge_activity,
                   first_failure_ms=self.failure_ms, page_failure_ms=self.page_failure_ms, receipt_seen=self.receipt_seen,
                   dropped=self.dropped, click_seen=self.clicked, outcome=self.outcome, elapsed_ms=self.elapsed())
        return self.result
