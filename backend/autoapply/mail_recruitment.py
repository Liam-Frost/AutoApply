"""Extract evidence from recruiting mail and route decisions to an application or a single round."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text

from . import db, llm, mail_outcomes
from .models import Application, MailEvent, RecruitmentRound, Todo


KINDS = (
    "", "invitation", "reminder", "scheduling_request", "schedule_confirmation", "reschedule", "cancellation",
    "completion", "outcome", "next_round", "additional_information", "background_check", "reference_check", "offer",
    "assessment_expired", "assessment_extended",
)
ROUND_TYPES = (
    "", "online_assessment", "video_assessment", "recruiter_screening", "interview", "technical_interview",
    "behavioral_interview", "hiring_manager_interview", "system_design_interview", "case_interview",
    "panel_interview", "portfolio_review", "final_interview", "team_matching", "background_check",
    "reference_check", "offer_discussion", "other",
)
OUTCOMES = ("", "pending_feedback", "passed", "failed", "not_applicable")
CANCELLATIONS = ("", "event", "round")
TIMING = ("", "appointment", "deadline")
OPENING = {"invitation", "next_round", "scheduling_request", "background_check", "reference_check"}
SCHEDULING = {"invitation", "next_round", "scheduling_request", "schedule_confirmation", "reschedule"}
ASSESSMENTS = {"online_assessment", "video_assessment"}
CLOSED = {"completed", "cancelled", "missed"}
AVAILABILITY_SIGNALS = {"assessment_expired", "assessment_extended"}
# What says the process goes on after a rejection (mail.reopen_after_rejection): a new invitation, a booking, a confirmed
# renewal or an offer. An expiry notice, a reminder, a cancellation or a completion receipt says nothing of the kind.
CONTINUES = OPENING | {"schedule_confirmation", "reschedule", "assessment_extended", "offer"}
_EXPIRED_WORDS = re.compile(r"(?:^|[.!。]\s*)(?:(?:your|the) )?(?:assessment(?: link| invitation)?|test link) (?:has |had |is |was |already )*expired(?=[.!。]|$)|"
                            r"(?:^|[。！])(?:您的|你的)?(?:测评|测试)(?:链接|邀请)?(?:已|已经)过期(?=[。！]|$)|"
                            r"(?:^|[.!]\s*)(?:votre |l’)?(?:évaluation|lien d’évaluation) (?:a|est) expiré[e]?(?=[.!]|$)", re.I)
_PAUSE_WORDS = re.compile(r"\bapplication (?:is |has become )?(?:temporarily inactive|currently inactive|no longer active|no longer valid)\b|"
                          r"申请(?:目前|当前|暂时)?(?:已)?(?:失效|无效)", re.I)
_EXTENSION_WORDS = re.compile(r"\b(?:you may|you can|you are able to) (?:request an extension|extend|reactivate|restore)\b|"
                              r"(?:你|您)?可以(?:申请)?(?:续期|延期|恢复)", re.I)
_CANCELLATION_WORDS = re.compile(r"\bcancell?ed\b|取消|annulé", re.I)
_INVITATION_REFERENCE = re.compile(r"\b(?:original|first|initial|assessment) invitation\b|\b(?:the|your) invitation\b|"
                                   r"\binvitation initiale\b|原(?:始)?邀请|首次邀请", re.I)

SCHEMA = llm.obj({
    "kind": {"type": "string", "enum": KINDS,
             "description": "The recruitment fact stated by the sender, or empty. next_round is an explicitly NEW round. "
                            "outcome concerns one round. Only use completion when the sender confirms actual completion. "
                            "Use assessment_expired when the sender states assessment access has expired, even if the "
                            "application is temporarily inactive. Use assessment_extended only for a confirmed renewal "
                            "of the same assessment, never when it is merely offered or requested."},
    "round_type": {"type": "string", "enum": ROUND_TYPES},
    "timing": {"type": "string", "enum": TIMING,
               "description": "appointment for a booked meeting; deadline for work to complete or time to respond."},
    "assessment_link": {"type": "string", "description": "The exact personalized launch URL for this assessment only, "
                                                         "never a generic login, booking or guide URL. Empty if absent."},
    "round_number": {"type": "integer", "description": "The explicitly written ordinal, or 0. Never guess."},
    "round_name": {"type": "string", "description": "Exact employer wording for the recruiting activity, or empty."},
    "external_id": {"type": "string", "description": "Exact provider round/assessment identifier as written in the mail, "
                                                  "not a job reference, URL or access code. Empty if absent."},
    "schedule_id": {"type": "string", "description": "Exact calendar invitation UID or explicit session identifier, "
                                                  "distinct from the round id. Empty if absent."},
    "cancellation_scope": {"type": "string", "enum": CANCELLATIONS,
                           "description": "event if one appointment is called off, round only when the whole activity is "
                                          "explicitly cancelled, otherwise empty."},
    "outcome": {"type": "string", "enum": OUTCOMES,
                "description": "An explicit outcome for only this round. Empty if none or if only a later invitation."},
    "application_pause": {"type": "string", "description": "Exact quote explicitly stating this application is temporarily inactive "
                                                                "or invalid because the assessment expired. Empty otherwise."},
    "extension_evidence": {"type": "string", "description": "Exact quote stating the applicant may extend or restore an expired "
                                                                 "assessment. Empty if no recovery is offered."},
    "extension_link": {"type": "string", "description": "Exact URL for the user to review the offered assessment extension. "
                                                             "Not an assessment launch URL. Empty if absent."},
    "evidence": {"type": "string",
                 "description": "One contiguous quote stating the fact. Use the latest message, or a forwarded "
                                "invitation for its own details. Never a quoted reply or a forwarded refusal. Empty if no fact."},
})


DECISION_SCHEMA = llm.obj({
    "scope": {"type": "string", "enum": ["", "application", "round", "posting", "unknown"],
              "description": "Whose result is stated? Empty if none. A decision not to interview the applicant for "
                             "this position ends the application. A failed test alone concerns only the round."},
    "result": {"type": "string", "enum": ["", "rejected", "passed", "failed", "closed", "paused", "withdrawn", "unclear"],
               "description": "An actual employer decision about this applicant or posting. Empty if none. A waitlist, "
                              "conditional notice, survey, slot cancellation or talent pool mention is not a rejection."},
    "sentence": {"type": "integer", "description": "Number of the sentence stating that decision in the current message. "
                                                   "Use 0 if absent. Do not select a polite introduction, quoted history or translation of your own."},
    "conflict": {"type": "boolean", "description": "Conflicting outcomes, different jobs or contradictory language versions."},
})


_HISTORY = re.compile(
    r"^\s*(?:>|\| |(?:From|De|发件人|寄件者)[:：]\s*.+@|--\s*$)|"
    r"(?<!\S)(?:(?:From|De|发件人|寄件者)[:：]\s*.{1,180}?@.{1,100}?(?:Sent|Date|Envoyé|发送时间)[:：]|"
    r"On .{1,350}? wrote\s*:|Le .{1,350}? a écrit\s*:|在.{1,350}?写道[:：]|[-_]{2,}\s*"
    r"(?:Original Message|Forwarded message|Message transféré|原始邮件|转发邮件)|Begin forwarded message:)", re.I)


def current_body(body: str) -> str:
    """Use the same boundary for the job identifier and the decision it identifies."""
    current = []
    for line in body[:8000].splitlines():
        # Some HTML-to-text readers flatten the author's reply and the quoted text into one line.
        boundary = _HISTORY.search(line)
        if boundary:
            if line[:boundary.start()].strip():
                current.append(line[:boundary.start()].strip())
            break
        current.append(line.strip())
    return "\n".join(current)


def earlier(body: str) -> str:
    """What stands below the sender's own words: the mail they forward, the mail they answer. It is not theirs to be
    quoted as a decision (sentences), and it is what their own words are about: "please see below" above a forwarded
    invitation, "confirmed" above the date being confirmed."""
    rest, below = [], False
    for line in body[:8000].splitlines():
        if not below and (boundary := _HISTORY.search(line)):
            below, line = True, line[boundary.start():]
        if below:
            rest.append(re.sub(r"^\s*(?:>\s?)+", "", line).strip())
    return "\n".join(line for line in rest if line)


_FORWARD = re.compile(r"^\s*(?:fwd?|tr|wg|转发|轉寄)\s*[:：]", re.I)
_FORWARD_MARK = re.compile(r"[-_]{2,}\s*(?:Forwarded message|Message transféré|转发邮件)|Begin forwarded message:", re.I)


def forwarded(subject: str, body: str) -> str:
    """The mail this one passes on, when it is a forward: that mail is what is being told - its date, its round, its
    link are this mail's. (An answered mail quoted below a reply is not: it was told before.)"""
    if _FORWARD.match(subject or ""):
        return earlier(body)
    # Match the original boundary. Removing a reply's ">" first would promote a quoted
    # "Forwarded message" banner to a new forward.
    for line in body[:8000].splitlines():
        if boundary := _HISTORY.search(line):
            return earlier(body) if _FORWARD_MARK.match(line, boundary.start()) else ""
    return ""


def stated(subject: str, body: str) -> str:
    """What a time, a name or a number copied from the mail is checked against: the sender's own words and, in a
    forward, the mail passed on. (Checked against the sender's words alone, a forwarded invitation kept its kind
    and lost its time: "the time is not quoted".)"""
    return " ".join((latest_text(subject, current_body(body)) + " " + forwarded(subject, body)).split())


def sentences(subject: str, body: str) -> list[str]:
    """Stable sentence references shared by the prompt and the evidence check."""
    text = current_body(body)
    # A reply's inherited subject is not evidence of a fresh decision.
    title = "" if re.match(r"^\s*(?:re|fw[d]?|tr|回复|转发)\s*[:：]", subject, re.I) else subject
    parts = re.split(r"(?<=[.!?])\s+|(?<=[。！？])\s*|\n\s*\n", text)
    return [" ".join(p.split()) for p in [title, *parts] if p.strip()]


# High precision forms also recover the scope of a legacy verified quotation. The model supplies
# the scope of less formulaic decisions, but must still point at an actual decision about the applicant.
_DECLINE = re.compile(
    r"\b(?:not(?: to)?|no longer|unable to|won't|cannot|can't) (?:be )?(?:moving|move|proceed(?:ing)?|continu(?:e|ing)|"
    r"progress(?:ing)?|going|go) (?:forward |ahead )?(?:with )?your (?:application|candidacy)\b|"
    r"\b(?:not(?: to)?|won't|cannot) (?:be )?(?:moving|move|proceed(?:ing)?) forward with you\b|"
    r"\b(?:not (?:been )?selected|not (?:be )?invited) (?:for (?:an? )?interview|to interview|for (?:this|the) (?:role|position)|"
    r"for further consideration|to (?:move (?:forward|on)|advance|proceed|progress) "
    r"(?:to the next (?:stage|step|round|phase)|in (?:the|our) (?:hiring|recruitment|selection) process))\b|"
    r"\b(?:your application|your candidacy) (?:has |was |is |will |did )*(?:been )?(?:unsuccessful|declined|rejected|"
    r"not (?:been )?(?:selected|successful|shortlisted|retained|proceed|progress|advance|move forward))\b|"
    r"\b(?:decided|chosen|elected|opted) to (?:pursue|move (?:forward|ahead) with|proceed with|continue with|advance|select) "
    r"(?:other|another) (?:\w+ ){0,3}(?:candidates?|applicants?)\b|"
    r"\bvotre candidature (?:n'a (?:malheureusement )?pas été|ne sera pas|n'est pas) (?:retenue|sélectionnée|acceptée)|"
    r"\bvous n'avez pas été (?:retenu|sélectionné)e? pour (?:passer à l'étape suivante|un entretien)|"
    r"\b(?:ne pas (?:retenir|sélectionner) votre candidature|ne (?:pas )?donner(?:ons)? (?:pas de )?suite à votre candidature|retenu d'autres candidats)|"
    r"(?:申请|应聘|应徵)(?:已|最终|很遗憾)?(?:未被?选中|未获选|被拒|未入选|未能进入下一(?:轮|阶段)|不再推进|"
    r"未(?:能)?通过(?=[，。！；、,\s.!]|$))|"
    r"(?:不再|无法|不会)(?:继续)?(?:推进|考虑|处理)(?:您|你)的申请|(?:您|你)(?:未能|未被选中|未获邀)参加面试|"
    r"(?:您|你)(?:本次)?未能进入下一(?:轮|阶段)")
_ROUND = re.compile(r"\b(?:interview|assessment|test|screening|round|entretien|évaluation|épreuve)\b|面试|测评|测试|轮次")
# A sentence may quote a possible outcome as advice, or describe the consequence of a missing
# document. Check the entire sentence, keeping every negation outside the selected words too.
_CONDITIONAL = re.compile(r"\b(?:if|unless|in case|should (?:you|we)|might|(?:may|could|would|can) (?:not |have )?be|"
                          r"may not|not yet|not been decided|not (?:fail|failed)|without|assume|presume|"
                          r"(?:not|never|doesn't|don't|didn't|isn't) (?:necessarily )?(?:mean|imply|indicate|suggest|signal|"
                          r"(?:an? )?(?:indication|sign|confirmation|proof) (?:that|of))|ne (?:signifie pas|veut pas dire)|"
                          r"(?:do not|don't) (?:think|believe|conclude)|please consider your application|"
                          r"(?:not|never|haven't|hasn't|wasn't|isn't)(?: been| be)? (?:decided|rejected|declined|unsuccessful)|"
                          r"not (?:to )?(?:reject|decline)|until|pending|yet|si|au cas où|pas encore|pourrait|"
                          r"veuillez considérer|sans réponse)\b|"
                          r"[?？]|如果|若|尚未|假如|可能|并未拒绝|并非|不(?:意味|代表|表示|说明|等于)|没有被拒|请勿|如未|视为|没有决定|可以选择")
# These signals apply to the whole current message. A correction can be in another sentence or language.
_CORRECTION = re.compile(
    r"\b(?:(?:previous|earlier) (?:decision|message|email)|(?:in|by) (?:error|mistake)|sent accidentally|correction|"
    r"disregard|ignore (?:our|the) (?:last|prior|previous)|(?:was|is) (?:an? )?(?:mistake|error)|"
    r"(?:decision|rejection) (?:has (?:now )?been |was |is )?(?:now )?(?:reversed|rescinded|withdrawn|overturned)|"
    r"reconsidered (?:our|the) decision|(?:une|par) erreur|ne pas tenir compte|rectificatif)\b|"
    r"请忽略|(?:邮件|消息|通知|结果)有误|(?:系统|发送)错误|更正通知")
_REMEDY = re.compile(
    r"\b(?:(?:please |may |can )(?:re-?submit|re-?upload|supply|provide|upload) (?:\w+ ){0,4}(?:documents?|transcript|materials?)|"
    r"missing (?:your |the )?(?:documents?|transcript|materials?)|(?:documents?|transcript|materials?) (?:is|are) missing|"
    r"retry|retake|(?:may|can) try again|réessayer|repasser|documents? manquants?)\b|重考|重试|再次参加|补交|补齐|补充材料")
_CONTINUATION = re.compile(
    r"\b(?:(?:invite you (?:for|to)|you (?:have been|are) invited to|schedule|book|confirm) (?:\w+ ){0,4}"
    r"(?:interviews?|next (?:stage|round|step)|assessment)|"
    r"(?:move|advance|moving|advancing) (?:you )?to the next (?:stage|round|step)|"
    r"(?:pleased|happy|delighted) to offer you|make you an offer|"
    r"your (?:interview|assessment) (?:is|has been) (?:now )?(?:scheduled|confirmed)|"
    r"(?:moving|move|proceed(?:ing)?) forward with (?:you|your application)|you (?:have been|are) (?:selected|shortlisted)|"
    r"(?:still|currently) considering your application|you are (?:still )?(?:being considered|under consideration)|"
    r"your application (?:remains|is still) (?:active|under (?:consideration|review))|"
    r"votre candidature (?:a été|est) retenue|(?:vous êtes invité[e]? à|nous vous (?:invitons à|proposons)) "
    r"(?:passer )?un entretien|nous souhaitons vous rencontrer|vous faire une offre)\b|"
    r"邀请(?:您|你)(?:参加|预约)面试|(?:您|你)(?:已|将)?进入(?:下一轮|面试)|申请仍在审核|仍在评估")
_NON_REJECTION = re.compile(
    r"\b(?:position|posting|vacancy|role|job|interview|offer|recruitment|hiring) (?:is |was |has been |has )*"
    r"(?:(?:currently|temporarily) )?(?:cancelled|canceled|closed|withdrawn|on hold|rescinded|filled|paused|no longer available)|"
    r"\b(?:no (?:interview )?slots|hiring (?:freeze|pause)|application for (?:the )?(?:other|another) (?:position|role)|"
    r"you (?:withdrew|(?:have )?withdrawn)|(?:request to withdraw|withdrawal of) your application|"
    r"(?:webinar|workshop|training event|scholarship)|poste (?:est |a été )?(?:actuellement )?(?:supprimé|annulé|pourvu|suspendu))\b|"
    r"(?:岗位|职位|面试|招聘|录用)(?:已|暂时)?(?:取消|关闭|暂停|撤销)|撤回申请|说明会|未通过(?:自动检查|格式检查|验证)")
# In less formulaic language the model also has to identify a whole-application decision.
# Keep the object attached to the verb: an applicant can decline an offer too.
_NEGATIVE = re.compile(
    r"\b(?:(?:declin(?:e|ed|ing)|reject(?:ed|ing)?|not (?:be )?(?:advancing|taking)) your (?:application|candidacy)|"
    r"unable to (?:consider (?:you|your application)|offer you (?:this|the) (?:position|role))|"
    r"(?:you|your application) (?:are |is |will )?no longer (?:be )?(?:under consideration|considered)|"
    r"ne (?:pouvons|pourrons) pas donner suite à votre candidature)\b|无法继续考虑您的申请|(?:您|你)未获录用|决定不予录用")
_ROUND_FAILED = re.compile(
    r"\b(?:failed|unsuccessful|not (?:successful|passed|pass|meet (?:the|our) (?:threshold|standard))|"
    r"échoué|pas réussi)\b|未(?:能)?通过|不合格|未达标|失败")
_ROUND_PASSED = re.compile(r"\b(?:passed|successful|réussi|validé)\b|通过|合格|达标")


def _round_result(sentence: str) -> str:
    failed = _ROUND_FAILED.search(sentence)
    passed = _ROUND_PASSED.search(_ROUND_FAILED.sub("", sentence))
    if bool(failed) == bool(passed):
        return ""
    return "failed" if failed else "passed"


# A sentence can join two statements: "we were impressed, yet we have decided not to proceed with your application".
# The condition that matters is the one in the statement that holds the decision, not a word in the other statement.
_CLAUSE = re.compile(r"[;:；：]|,\s*(?:yet|but|however|and|so|mais|et)\b|，\s*(?:但|而且|所以)?")
# What ends the application anyway: a filled or closed posting is the reason given for the decision, not a contradiction.
_ENDED = re.compile(
    r"\b(?:position|posting|vacancy|role|job) (?:is |was |has been |has )*(?:(?:currently|temporarily|now) )?"
    r"(?:cancelled|canceled|closed|filled|no longer available)\b|\bposte (?:est |a été )?(?:actuellement )?(?:supprimé|annulé|pourvu)\b|"
    r"(?:岗位|职位)(?:已)?(?:取消|关闭)")
# Words about something else the mail mentions (an event of the employer): only a contradiction in the decision's own
# sentence ("not selected for this training event"), not in a footer that announces one.
_OTHER_OBJECT = re.compile(r"\b(?:webinar|workshop|training event|scholarship)\b|说明会")


def _clauses(sentence: str) -> list[str]:
    return [part for part in _CLAUSE.split(sentence) if part.strip()]


def _conditional(sentence: str) -> bool:
    """Is the decision in this sentence conditional, a question or denied? Only the statement holding the decision is
    read; a sentence without a recognised decision is read whole."""
    held = [part for part in _clauses(sentence) if _DECLINE.search(part)]
    return any(_CONDITIONAL.search(part) for part in held) if held else bool(_CONDITIONAL.search(sentence))


def _declines(sentence: str) -> bool:
    return bool(_DECLINE.search(sentence) and not _conditional(sentence))


def _conflict(text: str, evidence: str = "") -> bool:
    """Something in the current mail that contradicts a decision about the whole application. A filled or closed
    posting does not; an employer event named elsewhere in the mail does not."""
    rest = _NON_REJECTION.sub(lambda m: "" if _ENDED.fullmatch(m.group(0)) or _OTHER_OBJECT.fullmatch(m.group(0)) else m.group(0), text)
    # Exclude the negative statement itself when looking for an invitation to continue.
    return bool(_NON_REJECTION.search(rest) or _OTHER_OBJECT.search(evidence) or _CORRECTION.search(text) or _REMEDY.search(text)
                or _CONTINUATION.search(_DECLINE.sub("", text)))


def extract_result(facts: dict, subject: str, body: str) -> dict | None:
    """Turn either classifier representation into one evidence-bearing result."""
    raw = facts["recruitment"] if isinstance(facts.get("recruitment"), dict) else {}
    decision = facts["decision"] if isinstance(facts.get("decision"), dict) else {}
    category = facts.get("category")
    result = decision.get("result")
    kind = raw.get("kind")
    if category != "rejection" and kind != "outcome" and result not in {"rejected", "failed", "passed", "closed", "withdrawn", "unclear"}:
        return None
    if category != "rejection" and result != "rejected" and kind and kind != "outcome":
        return None  # Keep the actual invitation, completion, or cancellation and its schedule.
    # A notice about a cancelled appointment or a receipt belongs to the existing activity.
    if facts.get("receipt"):
        return None
    lines = sentences(subject, body)
    keys = [mail_outcomes.normalized(line) for line in lines]
    index = decision.get("sentence")
    quote = mail_outcomes.normalized(str(raw.get("evidence") or ""))
    selected = index - 1 if type(index) is int and 0 < index <= len(lines) else None
    if selected is None and quote:
        selected = next((i for i, text in enumerate(keys) if quote in text), None)
        if selected is None and quote in " ".join(keys):
            # A legacy quote can span a result sentence and the next sentence about a retake.
            selected = next((i for i, text in enumerate(keys) if text in quote and _ROUND.search(text)), None)
    declines = [i for i, text in enumerate(keys) if _declines(text)]
    if declines and selected not in declines:
        selected = declines[0]
    evidence = lines[selected] if selected is not None else ""
    text = mail_outcomes.normalized(evidence)
    scope = decision.get("scope")
    outcome = raw.get("outcome")
    issue = ""
    if not evidence:
        issue = "unverified_quote" if quote or index else "insufficient_evidence"
    elif len(body) > 8000 and selected == len(lines) - 1:
        issue = "incomplete_quote"      # (the body was cut at 8000 characters: its last sentence may be cut too)
    elif decision.get("conflict") or _conditional(text):
        issue = "decision_conflict"
    elif declines and scope in {"round", "posting"}:
        # An explicit disagreement about the object is not resolved by a matching phrase.
        scope, issue = "unknown", "decision_conflict"
    elif declines or result == "rejected" and scope == "application":
        scope = "application"
        if _conflict(" ".join(keys), text) or result in {"withdrawn", "paused", "passed"}:
            issue = "decision_conflict"
        elif not declines and not (_NEGATIVE.search(text) and not _ROUND.search(text)):
            issue = "unclear_scope"
    elif scope == "posting" or result in {"closed", "paused", "withdrawn"} or _NON_REJECTION.search(text):
        scope, issue = "posting", "other_decision"
    elif scope == "round" or _ROUND.search(text):
        stated = _round_result(text)
        claims = {v for v in (outcome, result) if v in {"failed", "passed"}}
        if stated and claims == {stated}:
            scope, outcome = "round", stated
        else:
            scope, issue = "unknown", "decision_conflict" if stated and claims else "unclear_scope"
    else:
        scope, issue = "unknown", "unclear_scope"
    verified = "rejected" if scope == "application" else outcome if scope == "round" else result
    identity = facts.get("facts") if isinstance(facts.get("facts"), dict) else {}
    titles = [facts.get("job_title") or raw.get("job_title"), *(identity.get("job_titles") or [])]
    return {"kind": "outcome", "scope": scope or "unknown", "outcome_version": mail_outcomes.VERSION, "outcome_issue": issue,
            "qualified_titles": mail_outcomes.qualified_titles(titles, " ".join(keys)),
            "result": (verified or "") if not issue else "unclear",
            "evidence": evidence[:600], "outcome": outcome if scope == "round" and not issue else "",
            "sentence": selected + 1 if selected is not None else 0, "basis": "current" if evidence else "missing"}


def _choice(value: Any, valid: tuple[str, ...]) -> str:
    return value if isinstance(value, str) and value in valid else ""


def _literal(value: Any, text: str, limit: int = 300) -> str:
    value = " ".join(str(value or "").split())
    return value[:limit] if value and value in text else ""


def _explicit_number(number: Any, text: str) -> int | None:
    if type(number) is not int or not 0 < number < 100:
        return None
    markers = rf"(?:round|stage|étape|entretien|assessment|évaluation)\s*(?:(?:no\.?|n°|#)\s*)?{number}\b|\b{number}(?:st|nd|rd|th|e|ème)[ -]+(?:round|assessment|interview|entretien|étape)|第\s*{number}\s*(?:轮|輪|次)|\b(?:oa|va)\s*{number}\b"
    return number if re.search(markers, text, re.I) else None


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest() if value else ""


def latest_text(subject: str, body: str) -> str:
    latest = []
    for line in body[:8000].splitlines():
        if re.match(r"^\s*(?:On .+ wrote:|Le .+ a écrit\s*:|[-_ ]{4,}\s*Original Message\s*[-_ ]{4,}|Begin forwarded message:)", line, re.I):
            break
        if not line.lstrip().startswith(">"):
            latest.append(line)
    return " ".join((subject + " " + " ".join(latest)).split())


def legacy_expiry(evidence: str) -> dict[str, str]:
    """Recover an old cancellation only from the stored source quote."""
    if not _EXPIRED_WORDS.search(evidence) or _CANCELLATION_WORDS.search(evidence):
        return {}
    return {"kind": "assessment_expired", "application_pause": evidence if _PAUSE_WORDS.search(evidence) else "",
            "extension_evidence": evidence if _EXTENSION_WORDS.search(evidence) else "", "extension_link": "", "cancellation_scope": ""}


def extract(facts: dict[str, Any], subject: str, body: str, links: list[dict[str, str]]) -> dict[str, Any] | None:
    """Validate copied identifiers and evidence against text supplied to triage."""
    result = extract_result(facts, subject, body)
    raw = facts.get("recruitment")
    if result:
        raw = {**(raw if isinstance(raw, dict) else {}), "kind": "outcome"}
    if not isinstance(raw, dict):
        return None
    kind = _choice(raw.get("kind"), KINDS)
    round_type = _choice(raw.get("round_type"), ROUND_TYPES)
    category = facts.get("category")
    round_type = {"background_check": "background_check", "reference_check": "reference_check"}.get(kind, round_type)
    # (a decision is the sender's own sentence; what an invitation says may stand in the mail a forward passes on)
    text = latest_text(subject, current_body(body)) if result else stated(subject, body)
    evidence = _literal(raw.get("evidence"), text)
    expiry = legacy_expiry(evidence) if category == "assessment" and kind == "cancellation" else {}
    kind = expiry.get("kind", kind)
    if kind in AVAILABILITY_SIGNALS:
        round_type = round_type if round_type in ASSESSMENTS else "online_assessment"
    elif not result and (kind == "offer" or category in {"offer", "confirmation", "other", "rejection"}):
        return None
    if not round_type and category in {"interview", "assessment"}:
        round_type = "interview" if category == "interview" else ""
    if not kind and category not in {"assessment", "interview"}:
        return None
    if kind == "additional_information" and not round_type:
        return None
    personalized = raw.get("assessment_link") if round_type in ASSESSMENTS else None
    launch_key = next((_digest(link["url"]) for link in links if link["url"] == personalized), "")
    recovery = _literal(raw.get("extension_evidence"), text) if kind == "assessment_expired" else ""
    return {
        "kind": kind,
        "round_type": round_type,
        "round_number": _explicit_number(raw.get("round_number"), text) if evidence else None,
        "round_name": _literal(raw.get("round_name"), text, 120),
        "job_title": _literal(facts.get("job_title"), text, 200),
        "external_id": _digest(_literal(raw.get("external_id"), text)),
        "schedule_id": _digest(_literal(raw.get("schedule_id"), text)),
        "link_keys": [launch_key] if launch_key else [],
        "timing": _choice(raw.get("timing"), TIMING),
        "time_quoted": bool(_literal(facts.get("due_text"), text)),
        "cancellation_scope": _choice(raw.get("cancellation_scope"), CANCELLATIONS),
        "outcome": _choice(raw.get("outcome"), OUTCOMES),
        "application_pause": _literal(raw.get("application_pause"), text) if kind == "assessment_expired" else "",
        "extension_evidence": recovery,
        "extension_link": next((link["url"] for link in links if link["url"] == raw.get("extension_link")), "") if recovery else "",
        "evidence": evidence,
        "disposition": "unplaced",
        **expiry,
        **(result or {}),
    }


def dated_asks(asks: dict[str, Any], subject: str, body: str, received: datetime | None, *,
               invitation: datetime | None = None) -> dict[str, Any]:
    """Resolve an explicitly stated relative deadline with the sender's original wording as evidence."""
    if asks.get("due_from") != "period":
        return asks
    from . import clock

    result = dict(asks)
    result.pop("due", None)
    result.pop("due_end", None)
    # ("within 7 days of this e-mail" in a mail passed on counts from that mail, whose time is not known here: no date
    # is made from the day the forward came)
    sender = latest_text("" if forwarded(subject, body) else subject, current_body(body))
    phrase = _literal(asks.get("due_text"), sender).lower()
    found = re.search(r"(\d{1,3}|one|a|an|un|une|一|两)\s*(business[ -]+)?(days?|jours?|weeks?|semaines?|hours?|heures?|天|周|週|小时)", phrase)
    if not found or found.group(2):
        return result
    if _INVITATION_REFERENCE.search(phrase):
        result["due_anchor"] = "invitation"
        received = invitation
    if received is None:
        return result
    amount, _, units = found.groups()
    quantity = int(amount) if amount.isdigit() else 2 if amount == "两" else 1
    if not 0 < quantity <= 90:
        return result
    result["due_reference_at"] = received.isoformat()
    if units.startswith(("hour", "heure", "小时")):
        deadline = clock.to_local(_time(received) + timedelta(hours=quantity))
        result["due"] = deadline.isoformat(timespec="minutes")
        result["due_zone"] = "applicant"
        result["due_offset"] = {"hours": quantity}
    else:
        days = quantity * (7 if units.startswith(("week", "semaine", "周", "週")) else 1)
        zone = str(asks.get("due_zone") or "")
        if clock.valid(zone):
            reference_day = _time(received).astimezone(ZoneInfo(zone)).date()
        elif zone == clock.APPLICANT or received.tzinfo is None:
            reference_day = clock.to_local(received).date()
        else:
            reference_day = received.date()
        result["due"] = (reference_day + timedelta(days=days)).isoformat()
        result["due_offset"] = {"days": days}
    return result


def _time(value: datetime | None) -> datetime:
    if value is None:
        return datetime.min.replace(tzinfo=timezone.utc)
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _compatible(round_type: str, row: RecruitmentRound, *, availability_notice: bool = False) -> bool:
    return not round_type or row.type == round_type or (
        availability_notice and round_type in ASSESSMENTS and row.type in ASSESSMENTS
    ) or (
        "interview" in {round_type, row.type}
        and all(value == "interview" or value.endswith("_interview") for value in (round_type, row.type))
    )


def _identifiers(signal: dict[str, Any]) -> set[tuple[str, str]]:
    keys = {(key, signal[key]) for key in ("external_id", "schedule_id") if signal.get(key)}
    keys.update(("launch", value) for value in signal.get("link_keys") or [])
    return keys


def _external_ids(linked: list[MailEvent], round_id: int) -> set[str]:
    return {(event.recruitment_signal or {})["external_id"] for event in linked
            if event.round_id == round_id and (event.recruitment_signal or {}).get("external_id")}


def _identity(rows: list[RecruitmentRound], linked: list[MailEvent], mail: MailEvent, signal: dict[str, Any]) -> tuple[RecruitmentRound | None, str]:
    compatible = [row for row in rows if _compatible(signal["round_type"], row, availability_notice=signal["kind"] in AVAILABILITY_SIGNALS)]
    ids, number, opening = _identifiers(signal), signal.get("round_number"), signal["kind"] in OPENING
    by_id = {event.round_id for event in linked if ids & _identifiers(event.recruitment_signal or {})}
    if by_id:
        direct = [row for row in compatible if row.id in by_id and (not number or row.round_number in (None, number))]
        return (direct[0], "") if len(direct) == len(by_id) == 1 else (None, "conflicting_identity")

    if number and signal["round_type"]:
        numbered = [row for row in compatible if row.round_number == number]
        if len(numbered) > 1:
            return None, "ambiguous_round"
        if numbered:
            other_ids = _external_ids(linked, numbered[0].id)
            if signal.get("external_id") and other_ids and signal["external_id"] not in other_ids:
                return None, "conflicting_identity"
            return numbered[0], ""

    if not opening and mail.thread_id:
        threaded = {event.round_id for event in linked if event.thread_id == mail.thread_id}
        matches = [row for row in compatible if row.id in threaded and (not number or row.round_number in (None, number))]
        if len(matches) == 1:
            other_ids = _external_ids(linked, matches[0].id)
            if signal.get("external_id") and other_ids and signal["external_id"] not in other_ids:
                return None, "conflicting_identity"
            return matches[0], ""
        if matches:
            return None, "ambiguous_round"

    if not opening and signal.get("via_party"):
        # A third party the application's file names writes about the step it does, in a conversation of its own: the
        # one open round of that step is the one. None yet: its own mail says the step is under way - the round is made.
        # (Only when nothing above ties it to a round: in the conversation of a finished round, it is that round's.)
        open_ = [row for row in compatible if row.execution_status not in CLOSED]
        if len(open_) == 1:
            return open_[0], ""
        if not compatible and signal.get("round_type"):
            return None, ""

    if not opening:
        return (None, "") if not compatible and signal["kind"] == "schedule_confirmation" else (None, "unidentified_round")
    if not compatible or signal["kind"] == "next_round":
        return None, ""
    if number and all(row.round_number and row.round_number != number for row in compatible):
        return None, ""
    external = signal.get("external_id")
    if external and all(_external_ids(linked, row.id) for row in compatible):
        return None, ""
    return None, "ambiguous_round"


_POSTING_ID = re.compile(r"\s*[\[(](?:job\s+|posting\s+)?(?:id|req(?:uisition)?)\s*[:#]?\s*([\w-]+)[\])]\s*$", re.I)


def _same_invitation(job: Any, invitation: MailEvent, confirmation: MailEvent) -> bool:
    """An address and the actual role must agree. A posting number alone cannot identify a round."""
    from . import mail_cases

    address = mail_cases.address_of(confirmation.sender)
    if (address != mail_cases.address_of(invitation.sender)
            or (mail_cases.ADDRESS, address) not in mail_cases.sender_keys(confirmation.sender)):
        return False
    requisitions, applications = set(), set()
    titles = [job.title]
    for event in (invitation, confirmation):
        titles.append((event.recruitment_signal or {}).get("job_title") or "")
        for ident in (event.facts or {}).get("identifiers", []):
            if ident["kind"] in {"requisition", "application"}:
                target = requisitions if ident["kind"] == "requisition" else applications
                target.add(mail_cases.identifier_key(ident["value"]))
    roles = set()
    for title in titles:
        suffix = _POSTING_ID.search(title)
        if suffix:
            requisitions.add(mail_cases.identifier_key(suffix[1]))
            title = title[:suffix.start()]
        # Preserve meaningful punctuation (C++ and C#) and the hiring term.
        roles.add(" ".join(title.casefold().split()))
    return len(roles) == 1 and "" not in roles and len(requisitions) <= 1 and len(applications) <= 1


def _quoted_zone(asks: dict[str, Any]) -> bool:
    """Check the appointment quote independently of the zone inferred by triage."""
    from . import clock

    quote = asks.get("due_text", "")
    stamp = asks["due"]
    wall = datetime.fromisoformat(stamp)
    if wall.tzinfo is not None:
        return stamp in quote
    name = asks.get("due_zone")
    if name == clock.APPLICANT:
        name = clock.zone_name()
    if not name or not clock.valid(name):
        return False
    local = wall.replace(tzinfo=ZoneInfo(name))
    if local.utcoffset() != local.replace(fold=1).utcoffset():
        return False  # A repeated or nonexistent local time needs review.
    offsets = re.findall(r"(?:GMT|UTC)\s*([+-])(\d{1,2})(?::?(\d{2}))?\b", quote, re.I)
    if offsets:
        return all(f"{sign}{hours.zfill(2)}{minutes or '00'}" == local.strftime("%z")
                   for sign, hours, minutes in offsets)
    # Abbreviations like CST are shared by places with different clocks.
    if local.utcoffset() == timedelta(0) and re.search(r"\b(?:UTC|GMT)\b", quote, re.I):
        return True
    return "/" in name and bool(re.search(rf"(?<![\w/]){re.escape(name)}(?![\w/])", quote))


def _first_booking(s, application, rows, linked, mail, signal):
    """Only fill a vacant interview slot. Never infer a move, a second session or a new round."""
    from . import clock, recruitment, reminders

    if recruitment.lifecycle_for_rounds(application, rows) != "in_process":
        return None, "closed_round"
    compatible = [r for r in rows if _compatible(signal["round_type"], r)
                  and r.execution_status not in CLOSED and r.outcome not in recruitment.FINAL_OUTCOMES]
    if len(compatible) != 1:
        return None, "ambiguous_round" if compatible else "closed_round"
    row = compatible[0]
    if row.execution_status not in {"invited", "awaiting_scheduling"} or row.outcome != "unknown":
        return None, "ambiguous_schedule"
    if (signal.get("round_number") or (signal.get("round_name") and row.name and signal["round_name"] != row.name)
            or any(e.thread_id and e.thread_id == mail.thread_id for e in linked)):
        return None, "conflicting_identity"
    prior = [e for e in linked if e.round_id == row.id]
    for key in ("external_id", "schedule_id", "round_name"):
        if signal.get(key) and any((e.recruitment_signal or {}).get(key) not in (None, "", signal[key]) for e in prior):
            return None, "conflicting_identity"
    invitations = [e for e in prior if (e.recruitment_signal or {}).get("kind") in OPENING
                   and e.recruitment_signal.get("disposition") == "applied"]
    if not invitations:
        return None, "unidentified_round"
    invitation = max(invitations, key=lambda e: _time(e.received_at))
    if not _same_invitation(application.job, invitation, mail):
        return None, "unidentified_round"
    if not invitation.received_at or not mail.received_at:
        return None, "uncertain_chronology"
    asks = mail.asks or {}
    due, facts = reminders.due_of(asks)
    if (signal.get("timing") != "appointment" or not signal.get("time_quoted") or asks.get("due_from") != "stated"
            or not due or facts["date_only"] or facts["zone_assumed"] or due <= clock.now() or not _quoted_zone(asks)):
        return None, "insufficient_evidence"
    slots = 0
    for item in s.query(Todo).filter_by(round_id=row.id):
        payload = item.payload or {}
        if item.kind in {"followup", "note"} and not payload.get("tracking_only") and not payload.get("round_review"):
            slots += 1
            if slots > 1 or item.due_at or item.status != "open" or payload.get("event_key"):
                return None, "ambiguous_schedule"
    return row, ""


def _fact_fields(signal: dict[str, Any], asks: dict[str, Any]) -> dict[str, str]:
    kind = signal["kind"]
    if kind == "completion":
        return {"execution_status": "completed", "outcome": signal.get("outcome") or "pending_feedback"}
    if kind == "assessment_expired":
        fields = {"assessment_availability": "expired"}
        if signal.get("application_pause"):
            fields["application_inactive"] = True
        return fields
    if kind == "assessment_extended":
        return {"assessment_availability": "available", "application_inactive": False}
    if kind == "outcome":
        return {"outcome": signal["outcome"]} if signal.get("outcome") else {}
    if kind == "cancellation":
        if signal.get("cancellation_scope") == "round":
            return {"execution_status": "cancelled", "outcome": "not_applicable"}
        return {}
    if kind in {"background_check", "reference_check"}:
        return {"execution_status": "pending"}
    if kind in SCHEDULING:
        from .reminders import due_of

        due, facts = due_of(asks)
        if signal["round_type"] in ASSESSMENTS:
            return {"execution_status": "pending", "assessment_availability": "available"} if kind in OPENING else {"execution_status": "pending"}
        if kind == "scheduling_request":
            return {"execution_status": "awaiting_scheduling"}
        if signal.get("timing") != "deadline" and due is not None and not facts["date_only"]:
            return {"execution_status": "scheduled"}
        return {"execution_status": "invited"} if kind in OPENING else {}
    return {}


def _record(mail: MailEvent, signal: dict[str, Any], disposition: str, reason: str = "") -> str:
    mail.recruitment_signal = {**signal, "disposition": disposition, "reason": reason}
    return disposition


def apply(s: Any, application: Application, mail: MailEvent, *, decision: str = "", target: RecruitmentRound | None = None) -> str:
    """Associate one source mail and apply only attributable facts. All writes belong to the caller's transaction."""
    from . import recruitment

    signal = dict(mail.recruitment_signal or {})
    if not signal:
        return "legacy"
    if signal.get("disposition") in {"applied", "associated", "ignored", "stale"} and not decision:
        return str(signal["disposition"])
    if decision == "ignore":
        mail.round_id = None
        return _record(mail, {**signal, "source": "user"}, "ignored")
    if mail_outcomes.is_result(mail):
        signal = mail_outcomes.prepare(mail)
        choice = mail_outcomes.evaluate(s, application, mail, signal, manual=decision == "reject")
        if choice.action == "applied" and decision in {"", "reject"}:
            mail_outcomes.reject(s, application, mail, signal, source="user" if decision else "mail")
            return "applied"
        if choice.action != "round":
            return _record(mail, signal, "review" if decision else choice.action, choice.reason)
        if decision:
            signal["source"] = "user"
    if not decision and (not signal.get("kind") or not signal.get("evidence")):
        return _record(mail, signal, "review", "insufficient_evidence")
    if not decision and not mail_outcomes.is_result(mail) and application.status == "rejected":
        # An interview, assessment or offer after the rejection opens the application again (mail.reopen_after_rejection).
        from .mail import reopen_after_rejection

        reopen_after_rejection(s, application, mail.category, mail.received_at, mail.event or "new", kind=signal.get("kind") or "")
    booking = signal["kind"] in {"schedule_confirmation", "reschedule"} and mail.category == "interview"
    if booking and recruitment.lifecycle_of(application) in recruitment.TERMINAL:
        return _record(mail, signal, "review", "closed_round")

    rows = s.query(RecruitmentRound).filter_by(application_id=application.id).all()
    linked = [event for event in s.query(MailEvent).filter(MailEvent.application_id == application.id,
                                                           MailEvent.round_id.isnot(None), MailEvent.id != mail.id)
              if not event.recruitment_signal or event.recruitment_signal.get("disposition") in {"applied", "associated"}]
    if decision:
        row, doubt = target, ""
    else:
        row, doubt = _identity(rows, linked, mail, signal)
        if (doubt == "unidentified_round" and signal["kind"] == "schedule_confirmation"
                and mail.category == "interview" and (signal["round_type"] == "interview"
                or signal["round_type"].endswith("_interview") or signal["round_type"] == "recruiter_screening")):
            row, doubt = _first_booking(s, application, rows, linked, mail, signal)
    if doubt:
        return _record(mail, signal, "review", doubt)
    if signal["kind"] == "outcome" and row is None and not decision:
        return _record(mail, signal, "review", "unidentified_round")
    if signal.get("acknowledged_only") and not decision:
        # (mail.receipt_completes_step: a third party's receipt only joins the round of its step, which stays as it was)
        if row is None:
            return _record(mail, signal, "review", "unidentified_round")
        mail.round_id = row.id
        return _record(mail, signal, "associated")

    kind, received = signal["kind"], mail.received_at
    asks = dict(mail.asks or {})
    if asks.get("due_anchor") == "invitation":
        invitation = row.invited_at if row is not None else received if kind in OPENING else None
        if invitation is not None:
            asks = dated_asks(asks, "", asks.get("due_text") or "", received, invitation=_time(invitation))
            mail.asks = asks
    fields = _fact_fields(signal, asks)
    source = {"source": "user" if decision else "mail", "at": None if decision else received, "source_mail_id": mail.message_id}
    if not decision and kind == "outcome" and not signal.get("outcome"):
        return _record(mail, signal, "review", "insufficient_evidence")
    if row is None:
        if not signal.get("round_type"):
            return _record(mail, signal, "review", "unknown_round_type")
        row = recruitment.create(s, application, **source, **fields, type=signal["round_type"], name=signal.get("round_name") or "",
                                 round_number=signal.get("round_number"), number_source="employer" if signal.get("round_number") else None,
                                 invited_at=received if kind in OPENING else None)
        mail.round_id = row.id
        return _record(mail, signal, "applied")

    mail.round_id = row.id
    if kind == "reminder" and (row.type not in ASSESSMENTS or not asks.get("due") or row.assessment_availability == "expired"
                               or row.execution_status in CLOSED or row.outcome in recruitment.FINAL_OUTCOMES):
        return _record(mail, signal, "associated")
    newer = [event for event in linked if event.round_id == row.id
             and (event.recruitment_signal or {}).get("disposition") == "applied"]
    # Dates and execution are ordered against newer execution notices. Outcome notices can arrive independently.
    relevant = [event for event in newer if ((event.recruitment_signal or {}).get("kind") == "outcome") == (kind == "outcome")]
    chronology = [event for event in relevant if (event.recruitment_signal or {}).get("kind") != "reminder"]
    superseded = any(_time(event.received_at) > _time(received) for event in chronology)
    if booking and decision and (superseded or row.execution_status in CLOSED or row.outcome in recruitment.FINAL_OUTCOMES):
        # Confirming which round a message belongs to does not undo a later booking or reopen a finished round.
        return _record(mail, signal, "associated", "newer_fact" if superseded else "closed_round")
    if not decision and (superseded or (row.user_edited_at and _time(row.user_edited_at) >= _time(received))):
        return _record(mail, signal, "stale", "newer_fact")
    if not decision and kind in {"reschedule", "cancellation", "schedule_confirmation"} | AVAILABILITY_SIGNALS and chronology and (
        received is None or any(event.received_at is not None and _time(event.received_at) == _time(received)
                                for event in chronology)
    ):
        return _record(mail, signal, "review", "uncertain_chronology")
    if not decision and row.user_edited_at and (kind in SCHEDULING | {"cancellation"} | AVAILABILITY_SIGNALS or
                                                any(getattr(row, key) != value for key, value in fields.items())):
        return _record(mail, signal, "review", "manual_conflict")
    active_events = [event for event in s.query(Todo).filter_by(round_id=row.id, kind="followup", status="open")
                     if event.due_at is not None and not (event.payload or {}).get("tracking_only")]
    if not decision and kind in SCHEDULING | {"cancellation"} | AVAILABILITY_SIGNALS and any(
        (event.payload or {}).get("date_by") == "user" for event in active_events
    ):
        return _record(mail, signal, "review", "manual_conflict")
    if not decision and row.assessment_availability == "expired" and kind in SCHEDULING:
        return _record(mail, signal, "review", "closed_round")
    if row.execution_status in CLOSED and kind in SCHEDULING and not decision:
        if kind != "reschedule" or row.execution_status != "cancelled":
            return _record(mail, signal, "review", "closed_round")
        fields["outcome"] = "unknown"
    if kind in AVAILABILITY_SIGNALS:
        if row.execution_status in CLOSED or row.outcome in recruitment.FINAL_OUTCOMES:
            return _record(mail, signal, "associated")
        if kind == "assessment_extended":
            from .reminders import due_of

            due, facts = due_of(asks)
            if due is None or facts.get("zone_assumed"):
                return _record(mail, signal, "review", "insufficient_evidence")
    if kind == "completion" and not signal.get("outcome") and row.outcome in {"passed", "failed"}:
        fields.pop("outcome", None)

    if kind == "cancellation":
        if not signal.get("cancellation_scope"):
            return _record(mail, signal, "review", "unknown_cancellation_scope")
        if signal["cancellation_scope"] == "event":
            if signal.get("schedule_id"):
                # A cancellation carrying an identifier for an unrelated event changes nothing.
                if not any((event.recruitment_signal or {}).get("schedule_id") == signal["schedule_id"] for event in newer):
                    return _record(mail, signal, "review", "unidentified_schedule")
            else:
                if len(active_events) > 1:
                    return _record(mail, signal, "review", "ambiguous_schedule")
            if len(active_events) <= 1 and row.execution_status == "scheduled":
                fields["execution_status"] = "awaiting_scheduling"
    if kind in {"reschedule", "schedule_confirmation"} and not signal.get("schedule_id"):
        if len(active_events) > 1:
            return _record(mail, signal, "review", "ambiguous_schedule")
    try:
        if fields and any(getattr(row, field) != value for field, value in fields.items()):
            recruitment.update(s, row, **source, **fields)
    except ValueError:
        if decision:
            raise
        return _record(mail, signal, "review", "conflicting_state")
    return _record(mail, signal, "applied")


def _row(mail: MailEvent, s=None, application=None) -> dict[str, Any]:
    signal = mail.recruitment_signal or {}
    public = {key: signal.get(key) for key in ("kind", "round_type", "round_number", "round_name", "reason", "evidence", "disposition")}
    if application is not None and mail_outcomes.is_result(mail):
        public.update(mail_outcomes.review_fields(s, application, mail))
    return {"id": mail.id, "subject": mail.subject, "received_at": _time(mail.received_at).isoformat() if mail.received_at else None,
            "category": mail.category, "round_id": mail.round_id, "signal": public}


def pending(application_id: int) -> list[dict[str, Any]]:
    with db.session() as s:
        application = s.get(Application, application_id)
        if application is None:
            raise LookupError(application_id)
        mails = s.query(MailEvent).filter_by(application_id=application_id).order_by(MailEvent.received_at.desc(), MailEvent.id.desc())
        return [_row(mail, s, application) for mail in mails if (mail.recruitment_signal or {}).get("disposition") == "review"]


def resolve(application_id: int, mail_id: int, body: dict[str, Any]) -> dict[str, Any]:
    from . import mail as reader

    decision = body.get("decision")
    if decision not in ("link", "create", "ignore", "reject", "undo_rejection"):
        raise ValueError("Unknown recruitment mail decision")
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        application, mail = s.get(Application, application_id), s.get(MailEvent, mail_id)
        if application is None or mail is None or mail.application_id != application_id:
            raise LookupError(mail_id)
        signal = dict(mail.recruitment_signal or {})
        if decision == "undo_rejection":
            mail_outcomes.undo(s, application, mail, body.get("revision"))
            return _row(mail)
        if not signal or signal.get("disposition") != "review":
            raise ValueError("This mail signal no longer needs review")
        if mail_outcomes.is_result(mail):
            if body.get("revision") != mail_outcomes.revision(s, application, mail):
                raise ValueError("Review the current application first")
            signal = mail_outcomes.prepare(mail)
            if decision in ("create", "link") and signal["scope"] != "round":
                raise ValueError("The mail does not establish a round result")
        elif decision == "reject":
            raise ValueError("This is not a rejection")
        for key in ("round_type", "round_number", "round_name"):
            if key in body:
                signal[key] = body[key]
        if signal.get("round_type") and signal["round_type"] not in ROUND_TYPES:
            raise ValueError("Unknown recruitment round type")
        mail.recruitment_signal = signal
        row = None
        if decision == "link":
            target_id = body.get("round_id")
            row = s.get(RecruitmentRound, target_id) if type(target_id) is int else None
            if row is None or row.application_id != application_id:
                raise LookupError(target_id)
        if decision == "create" and not signal.get("round_type"):
            raise ValueError("Choose a recruitment round type")
        disposition = apply(s, application, mail, decision=decision, target=row)
        if disposition == "review":
            raise ValueError("This operation needs a clearer recruitment signal")
        _, _, effect = reader._store_recruitment_followup(s, application, mail, disposition, confirmed=True)
        result = _row(mail)

    reader._deliver_recruitment_followup(effect)
    return result
