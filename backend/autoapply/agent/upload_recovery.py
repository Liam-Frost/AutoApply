"""Browser validation around a single file chooser."""
import re


def listen(page, messages):
    def record(kind, message):
        messages.append((kind, message[:500]))

    if hasattr(page, "listen_upload_dialog"):
        return page.listen_upload_dialog(record)
    if not hasattr(page, "on"):
        return lambda: None

    def opened(dialog):
        record(dialog.type, dialog.message)
        if dialog.type == "alert":
            dialog.accept()
        else:
            dialog.dismiss()

    page.on("dialog", opened)
    return lambda: page.remove_listener("dialog", opened)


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


def name_limit(messages, state, previous):
    errors = list(messages)
    if state and state["error"] and state["error"] != (previous or {}).get("error"):
        errors.append(("alert", state["error"]))
    if not errors:
        return None
    kind, message = errors[0]
    match = re.search(r"file\s*name.{0,40}?less than\s+(\d+)\s+characters", message, re.I)
    if len(errors) == 1 and kind == "alert" and match:
        return int(match[1]) - 1
    raise ValueError(f"Upload interrupted by {kind}: {message}")
