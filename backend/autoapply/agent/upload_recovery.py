"""Browser dialogs during application runs and uploads."""
import re


class Dialogs:
    """Route each dialog once, across all tabs controlled by the agent."""
    def __init__(self):
        self.queue = []
        self.clean = lambda text: text
        self.listeners = {}
        self.uploads = {}

    def watch(self, page):
        if id(page) in self.listeners:
            return
        def record(kind, message):
            if getattr(page, "_verification_private", False) or getattr(page, "_person_controls", False):
                return False
            active = self.uploads.get(id(page))
            if active is None:
                self.queue.append((kind, message))
            else:
                active.append((kind, self.clean(message)[:500]))
            return True

        if hasattr(page, "listen_upload_dialog"):
            stop = page.listen_upload_dialog(record)
        elif hasattr(page, "on"):
            def opened(dialog):
                if record(dialog.type, dialog.message):
                    dialog.accept() if dialog.type == "alert" else dialog.dismiss()
            page.on("dialog", opened)
            stop = lambda: page.remove_listener("dialog", opened)
        else:
            return
        self.listeners[id(page)] = stop

    def check(self):
        if self.queue:
            kind, message = self.queue.pop(0)
            message = self.clean(message)[:500]
            raise ValueError(f"Site {kind}: {message}. Check the form before continuing. Do not repeat submission.")

    def close(self):
        for stop in self.listeners.values():
            stop()
        self.listeners.clear()


def listen(page, messages, dialogs=None):
    if dialogs is None:
        dialogs = Dialogs()
        stop = dialogs.close
    else:
        stop = lambda: dialogs.uploads.pop(id(page), None)
    dialogs.watch(page)
    dialogs.uploads[id(page)] = messages
    return stop


def attachment_state(page, *, start=False):
    state = page.evaluate("""(start) => {
        const e = window.__aaAt;
        if (start) window.__aaUploadGroup = null;
        let box = !start && window.__aaUploadGroup?.isConnected ? window.__aaUploadGroup :
            e?.isConnected && (e.closest('[role="group"], .form-group, fieldset') || e.parentElement);
        while (box && box.parentElement && !box.parentElement.matches('body,main,form,html')
               && box.parentElement.querySelectorAll('input[type=file]').length === 1)
            box = box.parentElement;
        if (!box || (start && box.querySelectorAll('input[type=file]').length !== 1)) return null;
        window.__aaUploadGroup = box;
        const text = (box.innerText || '').trim().slice(0, 2000);
        return {text, occupied: /[\\w)-]+\\.(pdf|docx?|txt)\\b/i.test(text) || !!box.querySelector('a[download]'),
                pending: !!box.querySelector('[aria-busy=true],progress'),
                error: box.querySelector('[role=alert], .error')?.innerText || ''};
    }""", start)
    return state if isinstance(state, dict) and "occupied" in state else None


def upload_errors(messages):
    # An informational alert does not prove the site accepted the file. Still verify its row.
    return [(kind, text) for kind, text in messages
            if kind != "alert" or text.strip().casefold() != "your file has been successfully attached."]


def name_limit(messages, state, previous):
    errors = upload_errors(messages)
    if state and state["error"] and state["error"] != (previous or {}).get("error"):
        errors.append(("alert", state["error"]))
    if not errors:
        return None
    kind, message = errors[0]
    match = re.search(r"file\s*name.{0,40}?less than\s+(\d+)\s+characters", message, re.I)
    if len(errors) == 1 and kind == "alert" and match:
        return int(match[1]) - 1
    raise ValueError(f"Upload interrupted by {kind}: {message}")
