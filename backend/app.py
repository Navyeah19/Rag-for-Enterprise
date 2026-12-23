from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.config import settings
from backend.routers import upload
from backend.routers import knowledge_chat
from backend.routers import upload_session
from backend.routers import agent_router
from backend.routers import email_router
from backend.routers import workspace_router
from backend.routers import auth
from backend.routers import admin_router
from backend.routers import connector_router
from backend.routers import diagnostics_router
from backend.routers import change_impact
from backend.routers import image_router
from backend.services.audit_service import AuditMiddleware
from backend.services.logging_service import configure_logging
from backend.services.seed_service import seed_default_users

configure_logging()


def _cors_origins() -> list[str]:
    """Explicit origins only: credential-bearing CORS must never use '*'."""
    import logging

    origins = [origin.strip().rstrip("/") for origin in settings.cors_allow_origins if origin.strip()]
    if "*" in origins:
        logging.getLogger(__name__).warning("cors_wildcard_ignored")
        origins = [origin for origin in origins if origin != "*"]
    return origins


app = FastAPI(
    title="Querya Enterprise RAG",
    version="1.0.0",
)

# CORS must be the outermost middleware so preflight responses and error
# responses from inner middleware still carry the required CORS headers.
# Starlette wraps the most recently added middleware first.
app.add_middleware(AuditMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def startup() -> None:
    try:
        from backend.services.storage_service import storage
        stale_count = storage.reset_stale_running_connectors()
        if stale_count:
            import logging
            logging.getLogger(__name__).info("stale_connectors_reset", extra={"count": stale_count})
        try:
            titled_count = storage.backfill_conversation_titles()
            if titled_count:
                import logging
                logging.getLogger(__name__).info("conversation_titles_backfilled", extra={"count": titled_count})
        except Exception as exc:  # pragma: no cover - titling must not block startup
            import logging
            logging.getLogger(__name__).warning("conversation_titles_backfill_failed", extra={"error": str(exc)})
    except Exception as exc:
        import logging
        logging.getLogger(__name__).warning("stale_connectors_reset_failed", extra={"error": str(exc)})

    if settings.auto_seed_users:
        try:
            seed_default_users()
        except Exception as exc:  # pragma: no cover - startup must not fail on seed errors
            import logging
            logging.getLogger(__name__).warning("seed_failed", extra={"error": str(exc)})


@app.on_event("shutdown")
def shutdown() -> None:
    try:
        from backend.services.connector_service import shutdown_connector_jobs
        shutdown_connector_jobs(timeout=2.0)
    except Exception:
        pass


# Register Routers
app.include_router(auth.router)
app.include_router(admin_router.router)
app.include_router(upload.router)
app.include_router(knowledge_chat.router)
app.include_router(upload_session.router)
app.include_router(agent_router.router)
app.include_router(email_router.router)
app.include_router(workspace_router.router)
app.include_router(connector_router.router)
app.include_router(diagnostics_router.router)
app.include_router(change_impact.router)
app.include_router(image_router.router)


@app.get("/")
def home():
    return {
        "message": "Querya Enterprise RAG Backend is Running Successfully!",
    }


@app.get("/health")
def health():
    return {
        "status": "Healthy",
    }
