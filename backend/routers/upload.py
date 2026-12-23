"""Legacy upload endpoint.

The unvalidated ``POST /upload`` route has been retired. It wrote arbitrary
files into a shared directory with no type, size or content checks and had no
indexing step. Use ``POST /workspace/conversations/{conversation_id}/files``
(upload workspace) or ``POST /upload/index`` for retained session uploads; both
validate type, size and content and enforce ownership.
"""

from fastapi import APIRouter, Depends, HTTPException

from backend.services.security_service import get_current_user

router = APIRouter()


@router.post("/upload")
def upload_file(user: dict = Depends(get_current_user)):
    raise HTTPException(
        status_code=410,
        detail=(
            "Legacy /upload endpoint removed. Use "
            "POST /workspace/conversations/{conversation_id}/files or POST /upload/index."
        ),
    )
