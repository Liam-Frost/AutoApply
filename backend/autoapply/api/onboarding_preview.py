"""Local preview workspace, tied to the authenticated session and the open page."""
from fastapi import APIRouter, HTTPException, Request, Response

from .. import access, onboarding_preview as preview

router = APIRouter(prefix="/api/onboarding/previews")


def cleanup():
    preview.cleanup()


def _owner(request: Request, response: Response) -> str:
    response.headers["Cache-Control"] = "no-store"
    token = request.headers.get("X-Preview-Session", "")
    if not 16 <= len(token) <= 128:
        raise HTTPException(400, "preview_session")
    return preview.digest([request.cookies.get(access.COOKIE), token])


@router.post("")
async def create_preview(body: dict, request: Request, response: Response):
    result = await preview.create(_owner(request, response), body)
    if result.get("pending"):
        response.status_code = 202
    return result


@router.get("/{ident}")
def get_preview(ident: str, request: Request, response: Response):
    return preview.get(_owner(request, response), ident)


@router.delete("/{ident}")
def delete_preview(ident: str, request: Request, response: Response):
    preview.close(_owner(request, response), ident)
    return {"ok": True}
