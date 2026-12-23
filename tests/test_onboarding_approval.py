"""Approval always refers to what the reviewer saw, including on a phone and after correcting facts."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from autoapply import actions, db, delivery_review as review, drafts, facts, knowledge, tasks
from autoapply.agent import work
from autoapply.models import Application, ApplicationManifest, Draft, Job, ManifestReview, Task, Todo
from test_agent_work import SENT, agent  # noqa: F401


def _make(index="one"):
    with db.session() as s:
        j = Job(source="manual", source_id=index, title="Role", apply_url="https://example.invalid/form", online=1)
        s.add(j)
        s.flush()
        app = Application(job_id=j.id, status="draft_ready")
        s.add(app)
        s.flush()
        aid = app.id
    record = {"answers": [{"question": "Start", "entered": "2027-06-01", "from": "profile: start"}]}
    return aid, work.keep_record(aid, record, {}, "https://example.invalid/form")


def _seen(did, key):
    row = drafts.get(did)
    return {"expected_revision": row["revision"], "manifest_id": row["manifest_id"], "digest": row["digest"], "request_id": key}


def test_stale_tab_and_batch_do_not_sign_the_current_row(app_env):
    from autoapply.api.main import app

    c = TestClient(app)
    aid, did = _make()
    other, another = _make("other")
    url = f"/api/drafts/{did}"
    stale = _seen(did, "old-tab")
    assert c.post(url + "/approve", json={}).status_code == 428
    assert c.post("/api/drafts/approve", json={"ids": [did]}).status_code == 428
    assert c.post("/api/applications/bulk", json={"action": "approve", "ids": [aid]}).status_code == 428
    assert actions.for_record(did)
    body = {**stale, "value": "2027-06-02"}
    first = c.patch(url + "/answers/a1", json=body)
    assert first.status_code == 200 and first.json()["revision"] == stale["expected_revision"] + 1
    assert c.patch(url + "/answers/a1", json=body).json()["revision"] == first.json()["revision"]
    assert c.patch(url + "/answers/a1", json={**body, "value": "2027-06-03"}).status_code == 409
    assert c.post(url + "/approve", json=stale).status_code == 409
    with pytest.raises(actions.Done):
        actions.run(f"d:{did}:approve")
    batch = {"action": "approve", "request_id": "several", "items": [
        {"id": aid, "draft_id": did, **stale}, {"id": other, "draft_id": another, **_seen(another, "ok")}]}
    result = c.post("/api/applications/bulk", json=batch).json()
    assert result["done"] == result["skipped"] == 1 and result["errors"] == {str(aid): "version_changed"}
    assert [r["status"] for r in result["results"]] == [409, 200]
    assert c.post("/api/applications/bulk", json=batch).json() == result
    with db.session() as s:
        assert s.query(Task).filter_by(status="queued", kind="apply").count() == 1
        assert s.get(Draft, did).review_status == "pending"
        assert s.get(ApplicationManifest, stale["manifest_id"]).body_json["answers"][0]["value"] == "2027-06-01"


def test_keep_restores_the_approval_and_the_run_sends_what_was_approved(agent):  # noqa: F811
    """Owner-visible: "keep as is" after a profile change gives the earlier approval back when the record is unchanged."""
    profile = "- Start: 2027-06-01\n"
    knowledge.write("profile", profile)
    agent.ends.append({"outcome": "ready", "record": {"answers": [{"question": "Start", "entered": "2027-06-01", "from": "profile: Start"}]}})
    tasks.enqueue("apply", ref=f"job:{agent.job}", payload={"job_id": agent.job})
    tasks.drain()
    with db.session() as s:
        app = s.get(Job, agent.job).application
        did, aid = app.drafts[-1].id, app.id
    original = _seen(did, "original")
    drafts.approve(did, seen=original)
    knowledge.write("profile", "- Start: 2027-06-15\n")
    with db.session() as s:
        card = s.query(Todo).filter_by(kind="facts_changed").one()
        row = card.payload["applications"][0]
        assert s.get(Draft, did).review_status == "pending"
    assert facts.decide(card.id, "keep", [aid], seen={"request_id": "keep", "items": [row]})["decided"] == 1
    assert facts.decide(card.id, "keep", [aid], seen={"request_id": "keep", "items": [row]})["decided"] == 1   # replayed
    with db.session() as s:
        assert s.get(Draft, did).review_status == "approved"
    agent.ends.append(SENT)
    assert tasks.drain() == 1
    assert agent.seen[-1]["mode"] == "send" and agent.seen[-1]["record"]["answers"][0]["entered"] == "2027-06-01"
    with db.session() as s:
        assert s.get(Application, aid).status == "submitted"
        assert s.query(ManifestReview).filter_by(manifest_id=original["manifest_id"], action="approved").count() == 1


@pytest.mark.parametrize("action", ["edit", "comment", "resume", "reanswer"])
def test_the_applicants_own_change_keeps_their_approval(app_env, action):
    """An answer, a note, another résumé: the applicant's own word on an approved record does not take the approval
    back (as in 2.2.0) - the new version is approved by them, and the run that follows sends it. Asking for the record
    to be made again ("reanswer") is asking for a new one to approve."""
    _, did = _make()
    drafts.approve(did, seen=_seen(did, "approve"))
    seen = _seen(did, "change")
    if action == "edit":
        drafts.edit_answer(did, "a1", "2027-07-01", seen=seen)
    elif action == "comment":
        drafts.comment(did, "Revise the date.", seen=seen)
    elif action == "resume":
        drafts.use_resume(did, "base", seen=seen)
    else:
        drafts.reanswer(did, seen=seen)
    row = drafts.get(did)
    assert row["manifest_id"] != seen["manifest_id"]
    with pytest.raises(review.Conflict, match="version_changed"):
        drafts.execute(did, seen=seen)
    with db.session() as s:
        approved = s.query(ManifestReview).filter_by(manifest_id=row["manifest_id"], action="approved", actor="user").count()
        queued = s.query(Task).filter_by(kind="apply", status="queued").all()
        assert not any(t.payload.get("manifest_id") == seen["manifest_id"] for t in queued)
        if action == "reanswer":
            assert row["review_status"] == "pending" and approved == 0
            assert queued[-1].payload["review_only"]
        else:
            assert row["review_status"] == "approved" and approved == 1
            if action != "edit":      # (a note, another résumé: the agent works the record again - and sends it)
                assert queued[-1].payload["manifest_id"] == row["manifest_id"] and queued[-1].payload["approved_draft"] == did
                assert work.mode_for("approved", s.get(Draft, did)) == "send"


def test_new_unrelated_profile_item_leaves_a_fixed_answer_available(app_env):
    knowledge.write("profile", "- Start: 2027-06-01\n")
    _, did = _make()
    seen = _seen(did, "approve")
    knowledge.write("profile", "- Start: 2027-06-01\n- Extra project: static analysis\n")
    assert drafts.get(did)["can_act"]
    drafts.approve(did, seen=seen)
    with db.session() as s:
        assert review.require_approved(s, s.get(Draft, did)).id == seen["manifest_id"]


def _selected_plan(agent, path):
    from docx import Document as Word
    from autoapply import material_plans, material_versions
    from autoapply.models import Document

    with db.session() as s:
        for name in ("default", "selected"):
            target = path / f"{name}.docx"
            doc = Word()
            doc.add_paragraph(f"{name} project experience")
            doc.save(target)
            row = Document(name=target.name, path=str(target), active=1, kind="resume_site")
            s.add(row)
            version = material_versions.ensure(s, row)
            if name == "default":
                material_versions.update(s, row, {"default": True})
        job = s.get(Job, agent.job)
        return material_plans.create(s, job, {"expected_revision": material_plans.job_revision(job),
                                               "method": "direct", "version_id": version.id}).id


@pytest.mark.parametrize("answer", ["complete", "drop"])
def test_last_answer_carries_selection_and_auto_goes_on(agent, tmp_path, answer):  # noqa: F811
    """The last open question answered in "auto": the agent goes on by itself (as in 2.2.0), with the selection the
    application was made with - whatever version of the record this is."""
    db.set_setting("submit.policy", "auto")
    chosen = _selected_plan(agent, tmp_path)
    agent.ends.append({"outcome": "needs_you", "record": {"asked": [{"question": "Start date?"}]}})
    first = tasks.enqueue("apply", ref=f"job:{agent.job}", payload={"job_id": agent.job, "input_id": chosen})
    assert tasks.drain() == 1
    with db.session() as s:
        d = s.get(Job, agent.job).application.drafts[-1]
        did, qid = d.id, d.unresolved[0]["id"]
        grants = s.get(Task, first).payload["consent_ids"]
    request = _seen(did, "final")
    for _ in range(2):
        if answer == "complete":
            drafts.edit_answer(did, qid, "June", seen=request)
        else:
            drafts.drop_question(did, qid, seen=request)
    with db.session() as s:
        current = review.latest(s, s.get(Draft, did))
        queued = s.query(Task).filter_by(kind="apply", status="queued").one()
        assert queued.payload["manifest_id"] == current.id != request["manifest_id"]
        assert queued.payload["input_id"] == review.plan_id(s, current) == chosen
        assert queued.payload["consent_ids"] == grants and queued.payload["continuation"] and not queued.payload.get("review_only")
    agent.ends.append({"outcome": "ready", "record": {"answers": []}})
    assert tasks.drain() == 1
    assert [item["mode"] for item in agent.seen] == ["auto", "auto"]
    assert all(list(item["files"]) == ["selected.docx"] for item in agent.seen)
    with db.session() as s:
        draft = s.get(Job, agent.job).application.drafts[-1]
        assert draft.review_status == "pending" and review.plan_id(s, review.latest(s, draft)) == chosen


@pytest.mark.parametrize("outcome", ["other_browser", "timeout"])
def test_retry_preserves_original_plan_and_a_resaved_setting_keeps_auto(agent, tmp_path, outcome):  # noqa: F811
    """The setting saved again with the same choice while a run worked (its revision changed, "auto" did not): the
    retry is still made in "auto" - a revision number is not a change of the applicant's mind."""
    db.set_setting("submit.policy", "auto")
    db.set_setting("browser.nodriver_enabled", True)
    chosen = _selected_plan(agent, tmp_path)
    end = ({"outcome": "other_browser", "record": {"browser": "nodriver"}} if outcome == "other_browser" else
           {"outcome": "", "stopped": "timeout"})
    agent.ends.append({**end, "during": lambda: db.set_setting("submit.policy", "auto")})
    first = tasks.enqueue("apply", ref=f"job:{agent.job}", payload={"job_id": agent.job, "input_id": chosen})
    assert tasks.drain(1) == 1
    with db.session() as s:
        task = s.query(Task).filter_by(kind="apply", status="queued").one()
        task.due_at = None
        assert task.payload["input_id"] == chosen
        assert task.payload["consent_ids"] == s.get(Task, first).payload["consent_ids"]
    agent.ends.append({"outcome": "ready", "record": {"answers": []}})
    assert tasks.drain() == 1
    assert [item["mode"] for item in agent.seen] == ["auto", "auto"]
    assert all(list(item["files"]) == ["selected.docx"] for item in agent.seen)


def test_manual_company_removed_after_approval_cannot_lift_the_queued_restriction(agent):  # noqa: F811
    db.set_setting("policy.manual_companies", ["acme"])
    agent.ends.append({"outcome": "ready", "record": {"answers": []}})
    tasks.enqueue("apply", ref=f"job:{agent.job}", payload={"job_id": agent.job})
    assert tasks.drain() == 1
    with db.session() as s:
        did = s.get(Job, agent.job).application.drafts[-1].id
    drafts.approve(did, seen=_seen(did, "manual-approval"))
    db.set_setting("policy.manual_companies", [])
    agent.ends.append({"outcome": "ready", "record": {"answers": []}})
    assert tasks.drain() == 1
    assert [r["mode"] for r in agent.seen] == ["hand_over", "hand_over"]


@pytest.mark.parametrize("action,operation", [("approve", "approve"), ("withdraw", "reject"), ("rebuild", "reanswer")])
def test_draft_batch_returns_only_public_error_codes(app_env, monkeypatch, action, operation):
    from autoapply.api.main import app

    def fail(did, **kwargs):
        if did == 4:
            raise review.Conflict("version_changed")
        raise {1: ValueError, 2: TypeError, 3: KeyError}[did]("private-attachment-detail")

    monkeypatch.setattr(drafts, operation, fail)
    endpoint = "/api/drafts/approve" if action == "approve" else "/api/drafts/batch"
    batch = {"action": action, "request_id": "check-error-codes", "items": [{"draft_id": i} for i in range(1, 5)]}
    response = TestClient(app).post(endpoint, json=batch)
    assert response.status_code == 200 and "private-attachment-detail" not in response.text
    result = response.json()
    assert result["errors"] == {"1": "invalid_draft", "2": "invalid_draft", "3": "invalid_draft", "4": "version_changed"}
    assert [(r["status"], r["reason"]) for r in result["results"]] == [
        (400, "invalid_draft"), (400, "invalid_draft"), (400, "invalid_draft"), (409, "version_changed")]


def test_batch_prompts_for_unanswered_questions_without_queueing_delivery(app_env):
    from autoapply.api.main import app

    aid, _ = _make()
    record = {"asked": [{"question": "Available date?", "about": "job", "why": "required"}]}
    did = work.keep_record(aid, record, {}, "https://example.invalid/form")
    item = {"draft_id": did, **_seen(did, "open-question")}
    response = TestClient(app).post("/api/drafts/approve", json={"request_id": "pending", "items": [item]})
    assert response.json()["approved"] == []
    assert response.json()["results"] == [{"id": did, "status": 400, "reason": "unanswered"}]
    body = {"action": "approve", "request_id": "review-apps",
            "items": [{**item, "application_id": aid}, {"application_id": aid + 1, "draft_id": "private-detail"}]}
    bulk = TestClient(app).post("/api/applications/bulk", json=body)
    assert "private-detail" not in bulk.text
    assert "1" in bulk.json()["errors"][str(aid)]
    assert [r["reason"] for r in bulk.json()["results"]] == ["unanswered", "invalid_draft"]
    with db.session() as s:
        assert s.get(Draft, did).review_status == "pending"
        assert not s.query(Task).filter_by(status="queued", kind="apply").count()


@pytest.mark.parametrize("intervene", [False, True])
def test_chat_answers_advance_only_the_revision_written_in_this_turn(app_env, monkeypatch, intervene):
    from autoapply import chat, llm
    from autoapply.models import RequestReceipt

    aid, _ = _make()
    questions = [{"question": "Start date?"}, {"question": "Length?", "options": ["Four", "Eight"]},
                 {"question": "Location?"}]
    did = work.keep_record(aid, {"asked": questions}, {}, "https://example.invalid/form")
    first = _seen(did, "before-turn")
    if intervene:
        # A web edit commits between the first chat write and its return to the caller.
        save = drafts.edit_answer

        def interrupted(*args, **kwargs):
            result = save(*args, **kwargs)
            if args[1] == "q1":
                save(did, "q3", "Local", seen=_seen(did, "other-tab"))
            return result

        monkeypatch.setattr(drafts, "edit_answer", interrupted)

    def agent(goal, tools, **kwargs):
        answer = next(tool.fn for tool in tools if tool.name == "answer")
        messages = [answer(did, "q1", "June"), answer(did, "q2", "four")]
        if not intervene:
            messages.append(answer(did, "q3", "Remote"))
        return llm.AgentResult(final_text=" | ".join(messages))

    monkeypatch.setattr(llm, "agent", agent)
    message, _ = chat.reply("June, four" if intervene else "June, four, remote")
    result = drafts.get(did)
    values = [row["value"] for row in result["answers"]]
    if intervene:
        assert "record changed" in message
        assert values == ["June", "", "Local"]
        assert [q["id"] for q in result["unresolved"]] == ["q2"]
    else:
        assert values == ["June", "Four", "Remote"]
        assert message.count("entered:") == 3 and not result["unresolved"]
    assert result["revision"] == first["expected_revision"] + (2 if intervene else 3)
    with db.session() as s:
        receipts = s.query(RequestReceipt).filter_by(scope=f"draft:{did}:edit").all()
        assert len({r.request_id for r in receipts}) == (2 if intervene else 3)
        assert s.get(Draft, did).review_status == "pending"
        assert not s.query(Task).filter_by(status="queued", kind="apply").count()


def test_one_record_says_a_draft_is_approved_and_one_what_was_approved(app_env):
    """Whether the applicant approved a record is on the draft; what they approved is its version. Nothing is sent
    before the draft is approved; an approval stands without a review row beside its version (a build before there
    were versions wrote none); a change the program makes to the record takes the approval back; the applicant's own
    change keeps it, for the version it made."""
    from autoapply import db, delivery_review as review, drafts
    from autoapply.agent import approval, work
    from autoapply.models import Draft, ManifestReview
    from test_onboarding_delivery import _app

    aid = _app()
    did = work.keep_record(aid, {"answers": [{"question": "Start date", "entered": "May"}]}, {}, "https://example.invalid/job")
    with db.session() as s:
        d = s.get(Draft, did)
        mid = review.current(s, d).id
        with pytest.raises(review.Conflict, match="approval_required"):
            review.require_approved(s, d)
    with pytest.raises(review.Conflict, match="approval_required"):
        review.start_web(aid, mid)
    drafts.approve(did)
    with db.session() as s:
        d = s.get(Draft, did)
        assert review.require_approved(s, d).id == mid and approval.unchanged(d)
        s.query(ManifestReview).delete()      # (as an approval of a build before: the status alone)
        assert review.require_approved(s, d).id == mid
        qid = d.answers[0]["id"]
    drafts.edit_answer(did, qid, "June")      # their own word: the approval is of the version it made
    with db.session() as s:
        d = s.get(Draft, did)
        newer = review.require_approved(s, d)
        assert newer.id != mid and approval.unchanged(d)
        with pytest.raises(review.Conflict, match="version_changed"):
            review.require_approved(s, d, mid)      # (the version before is not what is approved)
        review.record(s, d, reason="facts_changed")      # the program's change: the approval is taken back
        assert d.review_status == "pending" and not approval.unchanged(d)
        with pytest.raises(review.Conflict, match="approval_required"):
            review.require_approved(s, d)
