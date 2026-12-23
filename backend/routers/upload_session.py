from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from pathlib import Path

from backend.services.upload_session_service import (
    UPLOAD_FOLDER,
    chat_with_uploads,
    clear_uploads,
    delete_upload,
    get_storage_used,
    index_uploads,
    list_uploaded_files,
)
from backend.services.security_service import get_current_user

router = APIRouter(tags=["Upload Session"])


class SessionRequest(BaseModel):
    session_id: str


class UploadChatRequest(BaseModel):
    session_id: str
    question: str


@router.get("/upload/files")
def get_upload_files(user: dict = Depends(get_current_user)):
    user_id = str(user.get("id") or user.get("user_id") or "")
    files = list_uploaded_files(user_id=user_id)
    return {
        "files": files,
        "total_files": len(files),
        "storage_used": get_storage_used(user_id=user_id),
    }


@router.post("/upload/index")
def index_upload_session(request: SessionRequest, user: dict = Depends(get_current_user)):
    user_id = str(user.get("id") or user.get("user_id") or "")
    if not list_uploaded_files(user_id=user_id):
        raise HTTPException(status_code=400, detail="No supported files found in uploads folder")

    result = index_uploads(request.session_id, user_id=user_id)
    return {
        "message": "Uploaded documents indexed successfully",
        **result,
    }


@router.post("/upload/chat")
def upload_chat(request: UploadChatRequest, user: dict = Depends(get_current_user)):
    return chat_with_uploads(request.session_id, request.question)


@router.get("/upload/pdf/{filename}")
def serve_upload_pdf(filename: str, user: dict = Depends(get_current_user)):
    """Serve an uploaded PDF for the evidence viewer.

    The file is resolved strictly inside the authenticated user's own upload
    directory; there is no shared-folder fallback.
    """
    safe_name = Path(filename).name
    user_id = str(user.get("id") or user.get("user_id") or "")
    if not user_id:
        raise HTTPException(status_code=403, detail="No upload storage for this account")
    user_dir = (UPLOAD_FOLDER / user_id).resolve()
    candidate = (user_dir / safe_name).resolve()
    if not candidate.is_relative_to(user_dir):
        raise HTTPException(status_code=404, detail="PDF not found")
    if not candidate.exists() or candidate.suffix.lower() != ".pdf":
        raise HTTPException(status_code=404, detail="PDF not found")
    return FileResponse(candidate, media_type="application/pdf", filename=safe_name)


@router.delete("/upload/files/{filename}")
def remove_upload_file(filename: str, session_id: str | None = None, user: dict = Depends(get_current_user)):
    user_id = str(user.get("id") or user.get("user_id") or "")
    if not delete_upload(filename, session_id, user_id=user_id):
        raise HTTPException(status_code=404, detail="File not found")
    return {"message": f"{filename} removed successfully"}


@router.delete("/upload/clear")
def clear_upload_session(session_id: str | None = None, user: dict = Depends(get_current_user)):
    user_id = str(user.get("id") or user.get("user_id") or "")
    result = clear_uploads(session_id, user_id=user_id)
    return {
        "message": "Uploads cleared successfully",
        **result,
    }
