"""Preparation for a hiring round: an online assessment, a recorded video assessment, an interview.

An employer's mail that invites the applicant to a round is already a date on the calendar (a ``followup`` Todo of
category interview / assessment, reminders.py). Preparation turns that round into a **session**:

- what is publicly known about the round - the invitation itself first, then what the employer, the assessment
  platform and earlier candidates say - as *claims*, each with its status (confirmed / reported / inferred / unknown)
  and the source it came from; the program checks a quote against the page it read itself and says when it could not.
  "Unknown" is the common outcome and is said plainly, not treated as a failure (research.py, search.py);
- preparation material written from those claims, the posting and the applicant's own profile, stories and résumé:
  a short plan that fits the time they have, and pieces that can each be opened and learned from on their own, with
  the answers kept apart until asked for (materials.py);
- practice: text answers, optionally timed, with feedback that quotes the answer it judges (practice.py);
- after the real round, a private debrief the applicant confirms, given to the next similar round - same company
  first, then the same kind of round (experience.py).

Nothing of the applicant's (name, mail, résumé, the invitation's text) goes into a web search: queries are made from the
company, the role title, the stage and topic words. Practising or writing a debrief never moves the application's
real stage - that stays with checkin.py and the mail.

The modules: sessions.py (the sessions themselves, the hub, the guess of what a round is), search.py, research.py,
materials.py, practice.py, experience.py. The tables are in models.py (PrepSession, PrepSource, PrepClaim,
PrepArtifact, PrepAttempt, PrepExperience); the queue runs the four kinds of preparation work (prep_research,
prep_generate, prep_evaluate, prep_reflect) in a lane of their own (tasks.PREPARATION), so that they never hold up the
filling of an application nor wait behind one.
"""
from __future__ import annotations

# --- what a round is -----------------------------------------------------------------------------------------------
# The kind of round. oa: an online assessment (a test on a platform); va: a recorded (one-way) video assessment.
STAGES = ("oa", "va", "screen", "manager", "technical", "behavioral", "system_design", "case", "portfolio", "final", "other")
# What a round tests. A session keeps a list of them ([] when nothing says).
COMPONENTS = ("coding", "sql", "system_design", "tech_knowledge", "project_deep_dive", "behavioral", "motivation", "situational", "case", "domain",
              "communication", "other")
ROLE_FAMILIES = ("software", "data_engineering", "data_science", "ml_ai", "devops_sre", "embedded", "security", "product", "business_analysis", "finance",
                 "healthcare", "general")
LEVELS = ("intern", "entry", "junior", "mid", "senior", "staff", "manager", "unknown")

# --- the values of the other columns (models.py) -------------------------------------------------------------------
SESSION_STATUSES = ("active", "to_review", "done", "archived")
# what the hub shows for a row (sessions.prep_status): one of these
PREP_STATUSES = ("to_research", "researching", "in_progress", "to_review", "done", "archived")
RESEARCH_STATES = ("none", "queued", "running", "done", "failed", "cancelled")
RESEARCH_MODES = ("quick", "standard")
SOURCE_KINDS = ("employer", "platform", "candidate", "guide", "other")
READ_STATES = ("ok", "blocked", "search_only", "error")
CLAIM_STATUSES = ("confirmed", "reported", "inferred", "unknown")
ARTIFACT_KINDS = ("brief", "review", "questions", "deep_dive", "va_guide", "ask_back", "checklist")
ATTEMPT_MODES = ("text", "timed", "va")
REFLECTION_MODES = ("quick", "deep")
GENERATE_WHAT = ("plan", "artifact", "regenerate")      # payload["what"] of a prep_generate task
SEARCH_PROVIDERS = ("auto", "model", "browser", "brave", "searxng")      # the setting prep.search.provider
SEARCH_ENGINES = ("bing", "google")                                     # the setting prep.search.engine


# --- what a task is filed under (Task.ref) -------------------------------------------------------------------------
# The queue does not queue the same work (kind and ref) twice, and merges what a second request asks into the one that
# waits: so each piece of work has a ref of its own - a plan and an artifact of the same session are two pieces.
def ref_research(session_id: int) -> str:
    return f"prep:{int(session_id)}"


def ref_plan(session_id: int) -> str:
    return f"prep:{int(session_id)}:plan"


def ref_artifact(session_id: int, kind: str) -> str:
    return f"prep:{int(session_id)}:artifact:{kind}"


def ref_regenerate(artifact_id: int) -> str:
    return f"prep_artifact:{int(artifact_id)}"


def ref_attempt(attempt_id: int) -> str:
    return f"prep_attempt:{int(attempt_id)}"


def ref_experience(experience_id: int) -> str:
    return f"prep_experience:{int(experience_id)}"
