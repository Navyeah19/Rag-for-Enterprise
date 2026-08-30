from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from pathlib import Path

from backend.services.document_loader import load_documents, get_total_files
from backend.services.chunking import chunk_documents
from backend.services.embedding_service import generate_embeddings
from backend.services.pinecone_service import upload_chunks
from backend.services.chat_service import generate_answer
from backend.services.hybrid_search import hybrid_search_service
from backend.services.evidence_filter import filter_by_grounding, filter_by_relevance
from backend.services.query_requirements import analyze_query
from backend.services.security_service import get_current_user
from backend.services.spell_correction import correct_query
from backend.config import settings

router = APIRouter(
    prefix="/knowledge",
    tags=["Knowledge Base"]
)


class ChatRequest(BaseModel):
    question: str
    metadata_filter: dict | None = None


@router.get("/documents")
def documents(user: dict = Depends(get_current_user)):

    docs = load_documents()
    chunks = chunk_documents(docs)

    return {
        "total_documents": get_total_files(),
        "pages_loaded": len(docs),
        "total_chunks": len(chunks),
        "chunks": chunks
    }


@router.post("/index")
def index_documents(user: dict = Depends(get_current_user)):

    docs = load_documents()
    chunks = chunk_documents(docs)

    texts = [chunk["text"] for chunk in chunks]
    embeddings = generate_embeddings(texts)
    for idx, chunk in enumerate(chunks):
        chunk["embedding"] = embeddings[idx]

    total = upload_chunks(chunks)
    hybrid_search_service.index_chunks("enterprise", chunks)

    return {
        "message": "Knowledge Base Indexed Successfully",
        "documents": get_total_files(),
        "pages_loaded": len(docs),
        "chunks_uploaded": total
    }


from backend.services.agent_service import run_agentic_rag
from backend.services.citation_service import get_document_preview_data


@router.post("/chat")
def chat(request: ChatRequest, user: dict = Depends(get_current_user)):
    question = correct_query(request.question)
    result = run_agentic_rag(
        question=question,
        metadata_filter=request.metadata_filter,
        workspace="enterprise",
    )
    return {
        "question": question,
        "answer": result["answer"],
        "citations": result["citations"],
        "citation_details": result["citation_details"],
        "plan": result.get("plan"),
        "agent_action": result.get("agent_action"),
    }


@router.get("/pdf/{filename}")
def serve_pdf(filename: str, user: dict = Depends(get_current_user)):
    """Serve a knowledge-base PDF for the evidence viewer."""
    knowledge_base = Path(settings.knowledge_base_path)
    safe_name = Path(filename).name
    candidate = knowledge_base / safe_name
    if not candidate.exists() or candidate.suffix.lower() != ".pdf":
        raise HTTPException(status_code=404, detail="PDF not found")
    return FileResponse(candidate, media_type="application/pdf", filename=safe_name)


@router.get("/file/{filename}")
def serve_file(filename: str, user: dict = Depends(get_current_user)):
    """Serve any knowledge-base file for preview."""
    knowledge_base = Path(settings.knowledge_base_path)
    safe_name = Path(filename).name
    candidate = knowledge_base / safe_name
    if not candidate.exists():
        raise HTTPException(status_code=404, detail="File not found")
    ext = candidate.suffix.lower()
    media_type = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".pdf": "application/pdf",
        ".csv": "text/csv",
        ".txt": "text/plain",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    }.get(ext, "application/octet-stream")
    return FileResponse(candidate, media_type=media_type, filename=safe_name)


@router.get("/preview/{filename}")
def get_preview(filename: str, user: dict = Depends(get_current_user)):
    """Get structured preview data for a knowledge base document."""
    knowledge_base = Path(settings.knowledge_base_path)
    safe_name = Path(filename).name
    candidate = knowledge_base / safe_name
    if not candidate.exists():
        raise HTTPException(status_code=404, detail="File not found")
    data = get_document_preview_data(candidate)
    return data

