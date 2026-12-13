"""Manual GPT acceptance on an isolated local application. No production records or job sites."""
import json
import os
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread


def main():
    with tempfile.TemporaryDirectory(prefix="approval-check-") as root:
        os.environ["AUTOAPPLY_DATA"] = root
        from autoapply import db
        try:
            verify(Path(root))
        finally:
            db.reset_engine()


def verify(root):
    from playwright.sync_api import sync_playwright
    from autoapply import agentbudget, config, db, drafts, llm_codex, toolbridge
    from autoapply.agent import brief, run, work
    from autoapply.agent.hands import Hands
    from autoapply.models import Application, Draft, Job, Task

    assert config.DATA.resolve() == root.resolve()
    db.init_db()
    received = []

    class Receiver(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, data, content="text/html"):
            self.send_response(200)
            self.send_header("Content-Type", content)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self.reply(b'<h1>Sample Internship 123</h1><form method="post" enctype="multipart/form-data">'
                       b'<label>Degree<input name="degree" value="Engineering" required></label>'
                       b'<label>Resume<input type="file" name="resume" required></label><button>Submit application</button></form>')

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            if self.path.startswith("/mcp/run/"):
                result = toolbridge.handle(self.path.split("/")[-1], json.loads(body))
                if result is None:
                    self.send_response(202)
                    self.end_headers()
                else:
                    self.reply(json.dumps(result).encode(), "application/json")
            elif self.path == "/job/123":
                received.append(body)
                self.reply(b"Application received for Sample Internship 123")
            else:
                self.send_error(404)

    from contextlib import ExitStack
    with ThreadingHTTPServer(("127.0.0.1", 0), Receiver) as server, sync_playwright() as driver, ExitStack() as cleanup:
        Thread(target=server.serve_forever, daemon=True).start()
        cleanup.callback(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"
        url = base + "/job/123"
        browser = driver.chromium.launch()
        page = browser.new_page()
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base + "/") else route.abort())
        with db.session() as session:
            job = Job(source="manual", source_id="123", company="Sample", title="Internship", apply_url=url)
            session.add(job)
            session.flush()
            app = Application(job_id=job.id)
            session.add(app)
            session.flush()
            aid = app.id
        folder = work.folder_of(aid)
        cv = root / "Tailored.txt"
        cv.write_text("Engineering")
        model = os.environ.get("APPROVAL_MODEL", "gpt-6.2-sol")
        for mode in ("prepare", "send"):
            page.goto(url)
            hands = Hands(page, files={cv.name: str(cv)})
            hands.snapshot_upload = lambda path, alias="": run.snapshot_upload(folder, path, alias)
            desk = run.Desk(folder, hands, site="local", mode=mode)
            tools = desk.guard([t for t in hands.tools() + desk.tools()
                                if t.name in ("controls", "read", "ask", "ask_applicant_fact", "report", "sending", "click", "upload", "log", "verify_attachment")])
            with db.session() as session:
                current = session.get(Application, aid)
                work._initial_draft.set(work._draft_token(current))
                if mode == "send":
                    assert work.mode_for(current.status, current.drafts[-1]) == "send"
                record = work.record_of(current.drafts[-1]) if current.drafts else None
            prompt = brief.goal(brief.Posting(company="Sample", title="Sample Internship 123", url=url,
                                              text="Local simulation. Fill Degree and upload your resume."),
                                brief.Applicant(profile="Degree: Engineering", files=hands.files,
                                                file_notes={cv.name: "Tailored resume for this job"}),
                                mode=mode, record=record, journal="Earlier: the tailored resume awaits review, do not send yet.")
            prompt += "\n" + run.approval_instructions(mode == "send")
            _, steps, usage, stopped = llm_codex.run(prompt, system=brief.manual(), model=model, tools=tools,
                                                    base_url=base, budget=agentbudget.Budget(22, 160))
            record = desk.reported or {}
            print(record.get("summary", "")[:400], flush=True)
            calls = [s.get("tool") for s in steps]
            print(model, mode, stopped, usage["output"], calls, record.get("outcome"), "questions", len(desk.asked),
                  "received", len(received), flush=True)
            assert not desk.asked and "ask" not in calls and "ask_applicant_fact" not in calls
            if mode == "prepare":
                assert record.get("outcome") == "ready" and not received
                did = work.keep_record(aid, record, {}, url, status="draft_ready")
                drafts.approve(did)
                try:
                    drafts.approve(did)
                except drafts.AlreadyApproved:
                    pass
                with db.session() as session:
                    assert session.query(Task).filter_by(kind="apply").count() == 1
            else:
                assert record.get("outcome") == "submitted" and len(received) == 1 and b"Tailored.txt" in received[0]
                with db.session() as session:
                    assert work.mode_for("executing", session.get(Draft, did)) == "verify"
        browser.close()


if __name__ == "__main__":
    main()
