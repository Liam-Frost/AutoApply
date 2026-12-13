"""Search preferences, editable defaults, and job-specific matches. No permission writes here."""

from __future__ import annotations

import asyncio
import json

from fastapi import HTTPException
from sqlalchemy import text

from . import db, employers, intake, knowledge, onboarding_preview
from .models import Job, JobDirectionMatch, PreferenceRevision, ProfileVersion, RequestReceipt, Setting
from .onboarding_preview import digest


def _suggestion_service():
    """A search-rule suggestion may use an explicitly chosen subscription. Personal trials stay stateless."""
    from . import llm

    provider = llm.primary()
    if provider == "claude_subscription":
        return {"provider": provider, "model": db.get_setting("llm.model"), "endpoint": "Claude"}
    if provider == "chatgpt":
        cfg = (db.get_setting("llm.providers") or {}).get(provider) or {}
        return {"provider": provider, "model": cfg.get("model") or "ChatGPT", "endpoint": "ChatGPT"}
    return onboarding_preview.service()


async def _ask(chosen, prompt, instruction):
    from . import llm_codex, llm_sdk, secrets

    data = json.dumps(prompt, ensure_ascii=False)
    if chosen["provider"] == "claude_subscription":
        answer = await asyncio.to_thread(llm_sdk.call, data, system=instruction, model=chosen["model"], timeout=27,
                                         token=secrets.get(secrets.CLAUDE_OAUTH_TOKEN))
        return answer.text
    if chosen["provider"] == "chatgpt":
        model = chosen["model"] if chosen["model"] != "ChatGPT" else ""
        answer, _, _, _ = await asyncio.to_thread(llm_codex.run, data, system=instruction, model=model, timeout=27)
        return answer
    return await onboarding_preview.direct_request(chosen, prompt, instruction, 2500)


def _words(values):
    if not isinstance(values, list) or any(not isinstance(v, str) for v in values):
        raise HTTPException(422, "invalid_words")
    return list(dict.fromkeys(v.strip() for v in values if v.strip()))


def clean_groups(groups):
    from . import persona

    if not isinstance(groups, list) or not groups:
        raise HTTPException(422, "missing_groups")
    out, seen = [], set()
    for group in groups:
        field = group.get("field") if isinstance(group, dict) else None
        if not isinstance(field, str) or field not in persona.FIELDS or field in seen or group.get("id", field) != field:
            raise HTTPException(422, "invalid_group")
        seen.add(field)
        targets = _words(group.get("targets", []))
        if field == "other" and not targets:
            raise HTTPException(422, "missing_target")
        base = persona.FIELDS[field]
        roles = persona.template({"field": field, "targets": targets})["intake.title_role_any"]
        origins = group.get("origins") or {}
        out.append({"id": field, "field": field, "targets": targets, "title_role_any": _words(group.get("title_role_any", roles)),
                    "title_none": _words(group.get("title_none", base["not"])),
                    "origins": {k: origins[k] for k in ("targets", "title_role_any", "title_none")
                                if isinstance(origins, dict) and origins.get(k) in ("template", "user", "empty", "ai", "legacy")}})
    return out


def _revision(st):
    return digest([st.get("persona"), intake.rules(st), knowledge.read("scoring"), st.get("sources.search_terms")])


def editor(p):
    from . import persona

    st = db.all_settings()
    current = intake.rules(st)
    groups = p.get("groups") or []
    legacy = p.get("field") and not groups
    if legacy:
        groups = [{"field": p["field"], "id": p["field"], "targets": p.get("targets") or [],
                   "title_role_any": current["title_role_any"], "title_none": current["title_none"],
                   "origins": {k: "legacy" for k in ("targets", "title_role_any", "title_none")}}]
        # Historical exclusions mixed several kinds of words. Preserve every word in the original group.
        current = {**current, "title_none": [], "title_role_any": []}
    return {
        "stages": [{"key": key, "name": v["name"], "kind_words": v["kind_words"], "exclude": v["exclude"]} for key, v in persona.STAGES.items()],
        "fields": [{"key": key, **v} for key, v in persona.FIELDS.items()],
        "revision": _revision(st), "rules": current, "groups": groups, "legacy_group": bool(legacy),
        "scoring_md": knowledge.read("scoring"), "profile_revision": digest(knowledge.read("profile")),
        "scoring_saved": knowledge.DOCS["scoring"].exists(), "suggest_service": _suggestion_service(),
        "search_terms": st.get("sources.search_terms") or [],
        "following": [e["name"] for e in employers.listing() if e.get("enabled", True)],
    }


async def suggest_groups(body):
    """A single, timed request for all groups. Results are proposals, never applied by a callback."""
    from . import persona

    if not isinstance(body.get("persona", {}), dict):
        raise HTTPException(400, "invalid_persona")
    p = {**persona.EMPTY, **body.get("persona", {})}
    if not isinstance(p.get("stage"), str) or not isinstance(p.get("field"), str):
        raise HTTPException(400, "invalid_persona")
    if not p.get("groups") and "groups" not in body:
        return {"settings": persona.template(p), "scoring_md": persona.default_scoring(p), "examples": [], "by": "template"}
    groups = clean_groups(body.get("groups", p.get("groups")))
    chosen = _suggestion_service()
    if not chosen or chosen != body.get("service"):
        raise HTTPException(409, "service_changed")
    instruction = ("Propose job title filters for each field and one shared scoring rubric. "
                   "Return JSON only, with keys groups, scoring_md (Markdown rubric), examples (realistic titles). "
                   "Each group must retain its field, with title_role_any and title_none arrays of short words. "
                   "Group exclusions concern only that field. Never infer personal facts or permission.")
    prompt = {"stage": p["stage"], "countries": p["countries"], "groups": groups, "common": body.get("rules", {})}
    try:
        raw = await asyncio.wait_for(_ask(chosen, prompt, instruction), timeout=30)
        result = json.loads(raw)
        if chosen != _suggestion_service():
            raise HTTPException(409, "service_changed")
        proposed = []
        for g in groups:
            new = next(a for a in result["groups"] if a["field"] == g["field"])
            roles = _words(new["title_role_any"])
            exclusions = _words(new["title_none"])
            if not roles or any(len(w) > 80 for w in roles + exclusions):
                raise ValueError
            proposed.append({"id": g["id"], "title_role_any": roles, "title_none": exclusions})
        scoring = result["scoring_md"]
        if not isinstance(scoring, str) or not scoring.strip():
            raise ValueError
        return {"by": "ai", "input_id": body.get("input_id"), "groups": proposed, "scoring_md": scoring, "examples": _words(result["examples"])}
    except Exception:
        raise HTTPException(503, "suggest_failed") from None


def _write(s, key, value):
    row = s.get(Setting, key)
    if row is None:
        s.add(Setting(key=key, value=db._dumps(value)))
    else:
        row.value = db._dumps(value)


def set_scan(enabled: bool) -> None:
    """Serialize the portal switch with a change of school preference."""
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        row = s.get(Setting, "persona")
        if enabled and (not row or db._loads(row.value).get("portal") != "ubc"):
            raise HTTPException(409, "portal_disabled")
        _write(s, "sources.pdportal", enabled)


def rule_version(s, rules):
    """Freeze the *effective* conditions, including common filters edited on a different settings page."""
    previous = s.query(PreferenceRevision).filter_by(scope="directions").order_by(PreferenceRevision.revision.desc()).first()
    if previous and previous.values_json == rules:
        return previous.id
    row = PreferenceRevision(scope="directions", revision=previous.revision + 1 if previous else 1,
                             values_json=rules, previous_id=previous.id if previous else None,
                             origins_json={g["id"]: g.get("origins", {}) for g in rules["groups"]})
    s.add(row)
    s.flush()
    return row.id


def save(body, *, finish):
    """Save the selection the editor actually showed. A replay has no side effects."""
    from . import persona

    scope = "persona.apply" if finish else "persona.edit"
    request_id = body.get("request_id")
    incoming = body.get("persona") or {}
    if not isinstance(incoming, dict):
        raise HTTPException(400, "invalid_persona")
    if finish and (not isinstance(incoming.get("stage"), str) or incoming["stage"] not in persona.STAGES):
        raise HTTPException(400, "invalid_stage")
    if not finish and "job_id" in body:
        scope = "direction.select"
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        st = db.all_settings()
        old = st.get("persona") or {}
        single = "groups" not in incoming and "groups" not in body and finish
        if single and (not isinstance(incoming.get("field"), str) or incoming["field"] not in persona.FIELDS):
            raise HTTPException(400, "invalid_field")
        if body.get("expected_revision") is None:
            raise HTTPException(428, "revision_required")
        if not isinstance(request_id, str) or not request_id or len(request_id) > 128:
            raise HTTPException(400, "request_required")
        receipt = s.query(RequestReceipt).filter_by(scope=scope, request_id=request_id).first()
        if receipt:
            if receipt.payload_digest != digest(body):
                raise HTTPException(409, "request_conflict")
            return {"ok": True, "revision": receipt.result_ref, "features": persona.features(), "replayed": True}
        receipt = RequestReceipt(scope=scope, request_id=request_id, payload_digest=digest(body), status="done")
        s.add(receipt)
        if scope == "direction.select":
            revision = _select(s, body)
            receipt.result_ref = revision
            return {"ok": True, "revision": revision}
        if body["expected_revision"] != _revision(st):
            raise HTTPException(409, "rules_changed")
        if single and old.get("groups"):
            raise HTTPException(409, "groups_required")
        p = {**persona.EMPTY, **old, **{k: v for k, v in incoming.items() if k in persona.EMPTY}}
        if "portal" in incoming and incoming["portal"] not in ("", "ubc"):
            raise HTTPException(400, "invalid_portal")
        # Changing just the school must not convert legacy search filters into a direction.
        school_only = not finish and set(incoming) == {"portal"} and "groups" not in body
        p["countries"] = _words(p["countries"])
        p["targets"] = _words(p["targets"])
        settings = body.get("settings") or {}
        if not isinstance(settings, dict):
            raise HTTPException(400, "invalid_settings")
        if school_only:
            allowed = {}
        elif single:
            base = persona.template(p)
            allowed = {k: _words(settings.get(k, base[k])) for k in ("intake.title_any", "intake.title_none", "intake.title_role_any", "intake.countries")}
        else:
            groups = clean_groups(body.get("groups", incoming.get("groups")))
            p.update(groups=groups, field=groups[0]["field"], targets=list(dict.fromkeys(t for g in groups for t in g["targets"])))
            current = intake.rules(st)
            allowed = {"intake.title_role_any": [], "intake.title_none": _words(settings.get("intake.title_none", current["title_none"]))}
            if finish:
                allowed.update({"intake.countries": p["countries"], "intake.title_any": _words(settings.get("intake.title_any", current["title_any"]))})
                if "sources.search_terms" in settings:
                    allowed["sources.search_terms"] = _words(settings["sources.search_terms"])
                rows = list(st.get("employers") or [])
                offered = {e["url"]: e for e in employers.catalog()}
                for url in _words(body.get("sources", [])):
                    if url not in offered:
                        raise HTTPException(409, "sources_changed")
                    row = employers._new(rows, offered[url]["name"], url, False)
                    rows.append(row)
                if body.get("sources"):
                    allowed["employers"] = rows
                    allowed["employers.migrated"] = True
        if finish:
            allowed["onboarding.done"] = True
        if p.get("portal") != "ubc":
            allowed["sources.pdportal"] = False
        elif old.get("portal") != "ubc":
            allowed["sources.pdportal"] = True      # choosing the school again resumes its scanning: nothing else to switch on
        st.update(allowed, persona=p)
        for key, value in {**allowed, "persona": p}.items():
            _write(s, key, value)
        if not single and not school_only:
            rule_version(s, intake.rules(st))
        scoring = body.get("scoring_md")
        if finish and isinstance(scoring, str) and scoring != knowledge.read("scoring"):
            path = knowledge.DOCS["scoring"]
            path.parent.mkdir(parents=True, exist_ok=True)
            s.add(ProfileVersion(doc="scoring", content=scoring, source="user", note="first-run guide"))
            s.flush()
            path.write_text(scoring, encoding="utf-8")
        revision = _revision(st)
        receipt.result_ref = revision
        return {"ok": True, "features": persona.features(p), "revision": revision}


def _decide(job, rules, prior, preferred=""):
    reasons = intake.groups_for(job.title or "", rules)
    matched = [row["id"] for row in reasons if not row["reason"]]
    user = prior and prior.reasons_json.get("user") and prior.selected_id in matched
    selected = prior.selected_id if user else preferred if preferred in matched else (
        prior.selected_id if prior and prior.selected_id in matched else next(iter(matched), ""))
    return matched, selected, {"groups": reasons, "user": bool(user)}


def record(s, job, rules, version, preferred=""):
    if not rules.get("groups"):
        return
    if not job.id:
        s.flush()
    last = s.query(JobDirectionMatch).filter_by(job_id=job.id).order_by(JobDirectionMatch.rules_revision_id.desc()).first()
    matched, selected, reasons = _decide(job, rules, last, preferred)
    row = last if last and last.rules_revision_id == version else JobDirectionMatch(job_id=job.id, rules_revision_id=version)
    row.matched_ids_json, row.selected_id, row.reasons_json = matched, selected, reasons
    s.add(row)


def directions(job, s):
    """GET is read only. Recompute the display if the user edited a title or the rule set changed."""
    from . import persona

    if "search_rules" not in s.info:
        s.info["search_rules"] = intake.rules()
    rules = s.info["search_rules"]
    if not rules.get("groups"):
        return None
    latest = s.info.setdefault("latest_direction", {})
    if job.id not in latest:
        # A single-job lookup must not load the entire history. A list page already has
        # its jobs in this session, so retrieve their current matches together.
        from sqlalchemy import func

        ids = [row.id for row in s.identity_map.values() if isinstance(row, Job) and row.id not in latest]
        if job.id not in ids:
            ids.append(job.id)
        for offset in range(0, len(ids), 500):
            batch = ids[offset:offset + 500]
            latest.update(dict.fromkeys(batch))
            revisions = (s.query(JobDirectionMatch.job_id, func.max(JobDirectionMatch.rules_revision_id).label("revision"))
                         .filter(JobDirectionMatch.job_id.in_(batch)).group_by(JobDirectionMatch.job_id).subquery())
            rows = s.query(JobDirectionMatch).join(revisions, (JobDirectionMatch.job_id == revisions.c.job_id) &
                                                   (JobDirectionMatch.rules_revision_id == revisions.c.revision))
            latest.update({r.job_id: r for r in rows})
    prior = latest.get(job.id)
    matched, selected, reasons = _decide(job, rules, prior)
    return {"matched_ids": matched, "selected_id": selected, "revision": digest([job.id, job.title, rules, selected, reasons]),
            "groups": [{**g, "name": persona.FIELDS[g["field"]]["name"], "why": intake.REASONS.get(g["reason"], "")} for g in reasons["groups"]]}


def _select(s, body):
    job = s.get(Job, body["job_id"])
    if not job:
        raise HTTPException(404, "unknown_job")
    current = directions(job, s)
    if not current or body["expected_revision"] != current["revision"] or body.get("selected_id") not in current["matched_ids"]:
        raise HTTPException(409, "directions_changed")
    rules = s.info["search_rules"]
    version = rule_version(s, rules)
    record(s, job, rules, version)
    s.flush()
    row = s.query(JobDirectionMatch).filter_by(job_id=job.id, rules_revision_id=version).one()
    row.selected_id = body["selected_id"]
    row.reasons_json = {**row.reasons_json, "user": True}
    s.info["latest_direction"][job.id] = row
    return directions(job, s)["revision"]


def for_job(job_id):
    from . import persona

    p = persona.get()
    if p.get("groups") and job_id:
        with db.session() as s:
            job = s.get(Job, job_id)
            match = directions(job, s) if job else None
        group = next((g for g in p["groups"] if match and g["id"] == match["selected_id"]), None)
        return {**p, "field": group["field"] if group else "", "targets": group["targets"] if group else [], "groups": [group] if group else []}
    return p
