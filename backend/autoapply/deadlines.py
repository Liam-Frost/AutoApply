"""Assessment deadline evidence. Calendar placement and notification eligibility are separate."""
import re


def evidence(asks, due, facts, message_id):
    source_at = asks.get("due") or ""
    offset = re.search(r"(Z|[+-]\d\d:?\d\d)$", source_at) if not facts["date_only"] else None
    return {
        "message_id": message_id,
        "original": asks.get("due_text") or source_at,
        "source_at": source_at,
        "timezone": asks.get("due_zone") or (offset[0] if offset else None),
        "reference_at": asks.get("due_reference_at"),
        "reference": asks.get("due_anchor") or ("message" if asks.get("due_reference_at") else None),
        "offset": asks.get("due_offset"),
        "at": due.date().isoformat() if facts["date_only"] else due.isoformat(),
        "date_only": facts["date_only"],
        "zone_assumed": bool(facts.get("zone_assumed")),
    }


def resolve(previous, candidate, *, replaces=False, confirmed=False):
    candidates = list(previous.get("candidates", ()))
    if (replaces or confirmed) and (not candidates or candidates[-1] != candidate) or candidate not in candidates:
        candidates.append(candidate)
    current_from = int(previous.get("current_from", 0))
    if replaces or confirmed:
        current_from = len(candidates) - 1
    current = candidates[current_from:]
    precise = [item for item in current if not item["date_only"]]
    different_days = len({item["at"][:10] for item in current}) > 1
    different_times = len({item["at"] for item in precise}) > 1
    earliest = min(precise if precise and not different_days else current,
                   key=lambda item: (item["at"], bool(item.get("zone_assumed"))))
    status = "conflict" if different_days or different_times else "candidate" if earliest.get("zone_assumed") else "confirmed"
    if confirmed:
        status, earliest = "confirmed", candidate
    return {"status": status, "confirmed_at": earliest["at"] if status == "confirmed" else None,
            "planning_at": earliest["at"], "date_only": earliest["date_only"], "current_from": current_from,
            "candidates": candidates}
