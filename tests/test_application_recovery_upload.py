import hashlib
from urllib.parse import quote

import pytest

from autoapply import browser, db
from autoapply.agent.hands import Hands
from autoapply.agent.run import snapshot_upload


@pytest.mark.parametrize("backend", ["nodriver", "playwright"])
@pytest.mark.parametrize("length", [44, 45])
def test_resume_filename_alert(app_env, tmp_path, backend, length):
    db.set_setting("browser.nodriver_enabled", True)
    form = """<form><fieldset><input id="resume" type="file"><output></output></fieldset><button>Submit</button></form>
    <script>
    window.received = []; window.submits = 0;
    document.addEventListener('submit', e => { e.preventDefault(); window.submits++ });
    resume.onchange = async () => {
        const f = resume.files[0];
        if (f.name.length >= 45) {
            alert('Resume File Name must be less than 45 characters');
            resume.value = ''; return;
        }
        received.push([f.name, Array.from(new Uint8Array(await f.arrayBuffer()))]);
        document.querySelector('output').innerText = f.name;
    };
    </script>"""
    file = tmp_path / ("Resume".ljust(length - 4, "a") + ".pdf")
    file.write_bytes(b"%PDF-1.4 synthetic resume")
    with browser.open_page(None, backend=backend, headless=True) as page:
        page.goto("data:text/html," + quote(form))
        hands = Hands(page, files={file.name: str(file)})
        hands.snapshot_upload = lambda path, alias="": snapshot_upload(tmp_path, path, alias)
        hands.upload(file.name, selector="#resume")
        received = page.evaluate("() => window.received")
        assert len(received) == 1
        name, content = received[0]
        assert name == (file.name if length == 44 else "Resume.pdf")
        assert hashlib.sha256(bytes(content)).digest() == hashlib.sha256(file.read_bytes()).digest()
        assert page.evaluate("() => window.submits") == 0


@pytest.mark.parametrize("scenario,attempts", [("inline", 2), ("repeat", 2), ("occupied", 1), ("confirm", 1)])
def test_retry_is_limited_to_an_empty_slot(app_env, tmp_path, scenario, attempts):
    file = tmp_path / ("Resume" + "a" * 38 + ".pdf")
    file.write_bytes(b"demo")
    with browser.open_page(None, backend="playwright", headless=True) as page:
        page.set_content("""<form><fieldset><input type=file id=resume><output></output><div role=alert></div></fieldset>
        <button>Submit</button></form>
        <script>
        window.tries = 0; window.sent = 0;
        document.forms[0].onsubmit = e => { e.preventDefault(); window.sent++; };
        resume.onchange = () => {
            window.tries++;
            const message = 'Resume File Name must be less than 45 characters';
            if (window.reason === 'confirm') {
                if (confirm('Submit application?')) document.forms[0].requestSubmit();
            } else if (window.reason === 'inline') {
                document.querySelector('[role=alert]').innerText = tries === 1 ? message : '';
                if (tries === 2) document.querySelector('output').innerText = resume.files[0].name;
            } else alert(message);
        };
        </script>""")
        page.evaluate("reason => window.reason = reason", scenario)
        if scenario == "occupied":
            page.evaluate("() => document.querySelector('output').innerText = 'Previous.pdf'")
        hands = Hands(page, files={file.name: str(file)})
        hands.snapshot_upload = lambda path, alias="": snapshot_upload(tmp_path, path, alias)
        if scenario == "inline":
            hands.upload(file.name, selector="#resume")
            assert page.inner_text("output") == "Resume.pdf"
        else:
            with pytest.raises(ValueError):
                hands.upload(file.name, selector="#resume")
        assert page.evaluate("() => [tries, sent]") == [attempts, 0]
