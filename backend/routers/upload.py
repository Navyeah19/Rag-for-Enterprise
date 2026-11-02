from fastapi import APIRouter, Depends, UploadFile, File
import shutil
import os

from backend.services.security_service import get_current_user

router = APIRouter()

UPLOAD_FOLDER = "uploads"

os.makedirs(UPLOAD_FOLDER, exist_ok=True)

@router.post("/upload")
async def upload_file(file: UploadFile = File(...), user: dict = Depends(get_current_user)):
    safe_filename = os.path.basename(file.filename or "")
    if not safe_filename or safe_filename in {".", ".."}:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="Invalid filename")

    user_id = str(user.get("id") or user.get("user_id") or "")
    target_dir = os.path.join(UPLOAD_FOLDER, user_id) if user_id else UPLOAD_FOLDER
    os.makedirs(target_dir, exist_ok=True)

    file_path = os.path.join(target_dir, safe_filename)

    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    return {
        "filename": safe_filename,
        "message": "File uploaded successfully"
    }