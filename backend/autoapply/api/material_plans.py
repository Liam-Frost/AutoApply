"""Local material planning. Request receipts keep IDs only, never original evidence."""

from fastapi import APIRouter, HTTPException

from .. import db, delivery_review, fact_review, material_plans
from ..models import Job, MaterialInput, RequestReceipt

router = APIRouter(prefix="/api")


def _begin(s, scope, body):
    delivery_review.writer(s)
    try:
        return delivery_review.request(s, scope, body)
    except delivery_review.Conflict as exc:
        raise HTTPException(exc.status_code, exc.reason) from exc


@router.post("/profile/facts/review")
def review_facts(body: dict):
    with db.session() as s:
        if _begin(s, "profile/facts", body):
            return fact_review._snapshot(s)
        return fact_review.review(s, body)


@router.post("/jobs/{job_id}/material-plans")
def create(job_id: int, body: dict):
    with db.session() as s:
        scope = f"job:{job_id}/material-plans"
        prior = _begin(s, scope, body)
        job = s.get(Job, job_id)
        if not job:
            raise HTTPException(404, "job")
        if prior:
            record = s.get(MaterialInput, int(prior.result_ref))
        else:
            record = material_plans.create(s, job, body)
            receipt = s.query(RequestReceipt).filter_by(scope=scope, request_id=body["request_id"].strip()).one()
            receipt.result_ref = str(record.id)
        return material_plans.describe(s, job, record)


@router.get("/jobs/{job_id}/material-plans/{input_id}")
def read(job_id: int, input_id: int):
    with db.session() as s:
        record, job = s.get(MaterialInput, input_id), s.get(Job, job_id)
        if not job or not record or record.job_id != job.id or record.renderer_json.get("name") != "application":
            raise HTTPException(404, "input")
        return material_plans.describe(s, job, record)
