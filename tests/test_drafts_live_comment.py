"""A note left on an approved record while the run that sends it is at work."""
from __future__ import annotations

from autoapply import db, delivery_review as review, drafts
from autoapply.agent import run
from autoapply.models import Draft
from test_onboarding_delivery import delivery_flow  # noqa: F401


def test_a_note_during_the_sending_run_keeps_the_approval_valid(delivery_flow):
    """The note reaches the agent and is kept with the record; it is an instruction, not a change of the approved
    content. The run's next browser action and a restart of the task still find the approval valid."""
    flow = delivery_flow
    heard = []

    def site(page, *args, **kwargs):
        assert kwargs["mode"] == "send"
        _, _, check = run._guards.get()
        check()
        drafts.comment(flow.did, "Please mention the May start.", seen=flow.seen)
        heard.append(True)
        check()         # the next click / type / upload after the note
        return run.Result("needs_you", {"summary": "Stopped before the last step."})

    flow.perform(site)
    assert heard
    with db.session() as s:
        draft = s.get(Draft, flow.did)
        assert draft.review_status == "approved"
        assert [c.comment for c in draft.comments] == ["Please mention the May start."]
        assert review.require_approved(s, draft).id == flow.mid      # a restart of the task holds the same approval
