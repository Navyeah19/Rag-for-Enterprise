"""Application settings loaded from the environment.

All retrieval and model tuning belongs here so deployments can tune behaviour
without modifying service code.
"""

from dataclasses import dataclass
from pathlib import Path
import os

from dotenv import load_dotenv

# Pinned to this file's location because find_dotenv() falls back to os.getcwd()
# under a REPL or debugger, which would load a different (or no) .env.
ENV_FILE = Path(__file__).resolve().parent.parent / ".env"

load_dotenv(ENV_FILE)


def _int(name: str, default: int) -> int:
    return int(os.getenv(name, str(default)))


def _float(name: str, default: float) -> float:
    return float(os.getenv(name, str(default)))


def _float_or_none(name: str) -> float | None:
    value = os.getenv(name)
    return float(value) if value is not None and value.strip() else None


def _int_or_none(name: str) -> int | None:
    value = os.getenv(name)
    return int(value) if value is not None and value.strip() else None


def _csv_list(name: str, default: str) -> list[str]:
    return [item.strip().casefold() for item in os.getenv(name, default).split(",") if item.strip()]


# Only symmetric HMAC algorithms are supported: the platform signs and verifies
# with the shared JWT_SECRET_KEY and has no asymmetric key material.
HMAC_ALGORITHMS = ("HS256", "HS384", "HS512")


def _hmac_algorithm() -> str:
    """Resolve JWT_ALGORITHM, failing closed on an unsupported value.

    Silently falling back to HS256 when the configured algorithm is unknown
    would let a typo leave tokens signed with an algorithm the operator did not
    intend, so an invalid setting raises at startup instead.
    """
    algorithm = (os.getenv("JWT_ALGORITHM") or "HS256").strip().upper()
    if algorithm not in HMAC_ALGORITHMS:
        raise ValueError(
            f"JWT_ALGORITHM must be one of {', '.join(HMAC_ALGORITHMS)}; got {algorithm!r}"
        )
    return algorithm


def _access_token_minutes() -> int:
    """Access-token lifetime in minutes.

    ``JWT_ACCESS_TOKEN_EXPIRE_MINUTES`` is the canonical name. The legacy
    ``JWT_ACCESS_TOKEN_MINUTES`` is still honoured so existing deployments keep
    their configured lifetime; when neither is set the default is 15 minutes.
    """
    for name in ("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "JWT_ACCESS_TOKEN_MINUTES"):
        value = os.getenv(name)
        if value is not None and value.strip():
            return int(value)
    return 15


# The Vite dev server hops ports when 5173 is taken. Browsers treat localhost and
# 127.0.0.1 as distinct origins, so both hostnames are enumerated for each port.
# Credentialed CORS forbids '*' here; production must override with an explicit
# CORS_ALLOW_ORIGINS list.
DEFAULT_CORS_ALLOW_ORIGINS = (
    "http://127.0.0.1:5173,http://127.0.0.1:5174,http://127.0.0.1:5175,"
    "http://localhost:5173,http://localhost:5174,http://localhost:5175"
)


def _chunk_overrides(name: str = "CHUNK_SIZE_OVERRIDES") -> dict[str, tuple[int, int]]:
    """Parse per-document-type chunk windows: ``type=size:overlap`` pairs.

    Example: ``data=1200:200,presentation=600:100``. Types that are not listed,
    and entries that are malformed or would produce an invalid overlap, keep the
    global ``CHUNK_SIZE``/``CHUNK_OVERLAP`` defaults.
    """
    default_size = _int("CHUNK_SIZE", 800)
    default_overlap = _int("CHUNK_OVERLAP", 150)
    overrides: dict[str, tuple[int, int]] = {}
    for item in os.getenv(name, "").split(","):
        item = item.strip().casefold()
        if not item or "=" not in item:
            continue
        source_type, _, value = item.partition("=")
        parts = value.split(":")
        try:
            size = int(parts[0])
            overlap = int(parts[1]) if len(parts) > 1 and parts[1].strip() else default_overlap
        except ValueError:
            continue
        if size <= 0 or overlap < 0 or overlap >= size:
            continue
        if source_type.strip():
            overrides[source_type.strip()] = (size, overlap)
    return overrides


@dataclass(frozen=True)
class Settings:
    # Provider selection (ollama | gemini | ...)
    llm_provider: str
    embedding_provider: str
    vision_provider: str
    vision_model: str
    vision_enabled: bool
    vision_timeout_seconds: int
    vision_max_retries: int
    vision_num_predict: int | None
    vision_cache_path: str
    ollama_base_url: str
    ollama_timeout_seconds: int
    ollama_num_ctx: int
    ollama_num_predict: int | None
    ollama_temperature: float | None
    ollama_max_num_predict: int
    ollama_think_enabled: bool
    llm_max_retries: int
    llm_retry_delay_seconds: float
    llm_retry_max_delay_seconds: float
    llm_retry_jitter_seconds: float
    llm_max_concurrency: int
    llm_queue_timeout_seconds: float
    llm_circuit_failure_threshold: int
    llm_circuit_cooldown_seconds: float
    llm_benchmark_max_concurrency: int
    llm_fallback_provider: str | None
    llm_fallback_model: str | None
    llm_fallback_base_url: str | None
    llm_fallback_api_key: str | None
    # Ordered fallback chain (comma-separated provider names, e.g.
    # "groq,gemini"). When unset, the single LLM_FALLBACK_PROVIDER is used so
    # existing deployments keep their behaviour.
    llm_fallback_chain: str | None
    groq_api_key: str | None
    groq_model: str
    groq_base_url: str
    groq_timeout_seconds: int
    embedding_max_retries: int
    embedding_retry_delay_seconds: float
    google_api_key: str | None
    pinecone_api_key: str | None
    pinecone_index: str | None
    embedding_model: str
    embedding_dimensions: int
    embedding_batch_size: int
    pinecone_upsert_batch_size: int
    pinecone_delete_batch_size: int
    pinecone_max_retries: int
    pinecone_retry_delay_seconds: float
    chunk_size: int
    chunk_overlap: int
    chunk_size_overrides: dict[str, tuple[int, int]]
    generation_model: str
    llm_rate_limit_message: str
    llm_quota_exhausted_message: str
    llm_error_message: str
    reranker_model: str
    semantic_top_k: int
    keyword_top_k: int
    rrf_k: int
    fusion_candidate_limit: int
    rerank_top_k: int
    context_character_limit: int
    code_file_context_max_chunks: int
    code_file_context_character_limit: int
    evidence_relevance_floor: float
    evidence_relevance_relative: float
    evidence_semantic_endorse_floor: float
    evidence_semantic_low_floor: float
    evidence_grounding_threshold: float
    evidence_min_citations: int
    bm25_cache_path: str
    upload_namespace_prefix: str
    retrieval_log_max_results: int
    self_rag_confidence_threshold: float
    self_rag_relevance_threshold: float
    self_rag_max_retries: int
    knowledge_base_path: str
    employee_directory_path: str
    structure_boost_weight: float
    structured_expansion_rows: int
    data_dir: str
    database_path: str
    memory_top_k: int
    memory_intent_top_k: int
    memory_entry_text_limit: int
    history_turns: int
    memory_expiry_days: int
    memory_min_score: float
    jwt_secret_key: str | None
    jwt_algorithm: str
    access_token_minutes: int
    refresh_token_days: int
    auth_cookie_secure: bool
    auth_cookie_samesite: str
    auth_cookie_domain: str | None
    access_cookie_name: str
    refresh_cookie_name: str
    csrf_cookie_name: str
    auto_seed_users: bool
    seed_users_file: str
    seed_users_json: str | None
    allow_plaintext_seed_passwords: bool
    rotate_seed_passwords: bool
    cors_allow_origins: list[str]
    connector_namespace_prefix: str
    connector_work_dir: str
    connector_allowed_roots: list[str]
    connector_supported_extensions: list[str]
    upload_max_bytes: int
    # ZIP archive ingestion safety limits (a malformed or hostile archive must
    # be bounded by configuration, not by service code).
    zip_max_archive_bytes: int
    zip_max_extracted_bytes: int
    zip_max_file_bytes: int
    zip_max_files: int
    zip_max_depth: int
    zip_max_compression_ratio: float
    zip_copy_block_bytes: int
    # Image generation / annotation (see image_generation_service, image_annotation_service).
    image_generation_provider: str
    image_generation_model: str
    image_generation_base_url: str
    image_generation_api_key: str | None
    image_generation_timeout_seconds: int
    image_generation_default_size: str
    image_generation_max_edge: int
    generated_image_dir: str
    annotated_image_dir: str
    annotation_enabled: bool
    annotation_timeout_seconds: int
    zip_report_entry_limit: int
    zip_allowed_extensions: list[str]
    ingestion_excluded_dirs: list[str]
    # Generation robustness (Phase 1/2/13)
    ollama_max_num_predict: int
    ollama_think_enabled: bool
    word_count_tolerance: float
    missing_source_message: str
    # Context budgeting (Phase 3)
    context_document_share: float
    context_visual_guarantee: bool
    context_max_chunks: int
    # Requirement-aware retrieval (Phase 4/5/8)
    requirement_max: int
    requirement_retrieval_k: int
    requirement_visual_semantic_floor: float
    # Diagnostics (Phase 16)
    diagnostics_enabled: bool
    diagnostics_max_preview_chars: int
    # Relational entity grounding (master fix)
    grounding_enabled: bool
    # Retrieval optimization tunables
    retrieval_timeout_seconds: float
    hybrid_fallback_on_error: bool
    dedup_similarity_threshold: float
    reranking_enabled: bool
    rerank_candidate_limit: int
    rerank_skip_confidence_threshold: float
    rerank_score_cutoff: float
    # Adaptive retrieval depth (Workstream A). The bonuses are additive to the
    # fixed defaults and bounded by the caps, so simple factual questions keep
    # the focused default and complex ones gain a small, predictable amount of
    # extra evidence without an unbounded latency increase.
    adaptive_retrieval_enabled: bool
    adaptive_depth_bonus: int
    adaptive_top_k_cap: int
    adaptive_context_bonus: int
    adaptive_character_bonus: int
    adaptive_character_cap: int
    # Adaptive evidence coverage (Workstream A). When a complex question's
    # requirement is under-represented in the first-pass results, one bounded
    # secondary retrieval pass runs for at most a few requirements. The pass is
    # non-recursive and deduplicated, so it cannot widen retrieval unboundedly.
    adaptive_coverage_enabled: bool
    adaptive_secondary_max_requirements: int
    adaptive_secondary_top_k: int
    adaptive_secondary_min_overlap: float
    # Semantic response cache tunables
    semantic_cache_enabled: bool
    semantic_cache_threshold: float
    semantic_cache_ttl_seconds: int
    semantic_cache_max_entries: int
    # Benchmark evaluation tunables
    benchmark_concurrency: int
    eval_max_concurrency: int
    eval_metric_concurrency: int
    eval_slow_generation_ms: int
    eval_question_timeout_seconds: int
    # Change Impact & Risk Analyzer
    change_impact_use_llm: bool
    change_impact_use_semantic: bool


settings = Settings(
    llm_provider=os.getenv("LLM_PROVIDER", "ollama"),
    embedding_provider=os.getenv("EMBEDDING_PROVIDER", "sentence-transformers"),
    vision_provider=os.getenv("VISION_PROVIDER", "ollama"),
    vision_model=os.getenv("VISION_MODEL", "qwen2.5vl:3b"),
    vision_enabled=os.getenv("VISION_ENABLED", "true").lower() == "true",
    vision_timeout_seconds=_int("VISION_TIMEOUT_SECONDS", 300),
    vision_max_retries=_int("VISION_MAX_RETRIES", 2),
    vision_num_predict=_int_or_none("VISION_NUM_PREDICT"),
    vision_cache_path=os.getenv("VISION_CACHE_PATH", "data/vision_cache.json"),
    ollama_base_url=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
    ollama_timeout_seconds=_int("OLLAMA_TIMEOUT_SECONDS", 300),
    ollama_num_ctx=_int("OLLAMA_NUM_CTX", 8192),
    ollama_num_predict=_int_or_none("OLLAMA_NUM_PREDICT"),
    ollama_temperature=_float_or_none("OLLAMA_TEMPERATURE"),
    llm_max_retries=_int("LLM_MAX_RETRIES", 2),
    llm_retry_delay_seconds=_float("LLM_RETRY_DELAY_SECONDS", 1.0),
    llm_retry_max_delay_seconds=_float("LLM_RETRY_MAX_DELAY_SECONDS", 30.0),
    llm_retry_jitter_seconds=_float("LLM_RETRY_JITTER_SECONDS", 0.25),
    # A single provider quota is shared by live chat and benchmarks. The gate
    # bounds simultaneous provider calls globally; the benchmark cap keeps an
    # evaluation run from occupying every slot.
    llm_max_concurrency=_int("LLM_MAX_CONCURRENCY", 4),
    llm_queue_timeout_seconds=_float("LLM_QUEUE_TIMEOUT_SECONDS", 30.0),
    llm_circuit_failure_threshold=_int("LLM_CIRCUIT_FAILURE_THRESHOLD", 5),
    llm_circuit_cooldown_seconds=_float("LLM_CIRCUIT_COOLDOWN_SECONDS", 60.0),
    llm_benchmark_max_concurrency=_int("LLM_BENCHMARK_MAX_CONCURRENCY", 3),
    llm_fallback_provider=os.getenv("LLM_FALLBACK_PROVIDER") or None,
    llm_fallback_model=os.getenv("LLM_FALLBACK_MODEL") or None,
    llm_fallback_base_url=os.getenv("LLM_FALLBACK_BASE_URL") or None,
    llm_fallback_api_key=os.getenv("LLM_FALLBACK_API_KEY") or None,
    llm_fallback_chain=os.getenv("LLM_FALLBACK_CHAIN") or None,
    groq_api_key=os.getenv("GROQ_API_KEY") or None,
    groq_model=os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"),
    groq_base_url=os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1"),
    groq_timeout_seconds=_int("GROQ_TIMEOUT_SECONDS", 120),
    ollama_max_num_predict=_int("OLLAMA_MAX_NUM_PREDICT", 2048),
    ollama_think_enabled=os.getenv("OLLAMA_THINK_ENABLED", "false").lower() == "true",
    word_count_tolerance=_float("WORD_COUNT_TOLERANCE", 0.25),
    missing_source_message=os.getenv("MISSING_SOURCE_MESSAGE", ""),
    context_document_share=_float("CONTEXT_DOCUMENT_SHARE", 0.60),
    context_visual_guarantee=os.getenv("CONTEXT_VISUAL_GUARANTEE", "true").lower() == "true",
    context_max_chunks=_int("CONTEXT_MAX_CHUNKS", 12),
    requirement_max=_int("REQUIREMENT_MAX", 4),
    requirement_retrieval_k=_int("REQUIREMENT_RETRIEVAL_K", 4),
    requirement_visual_semantic_floor=_float("REQUIREMENT_VISUAL_SEMANTIC_FLOOR", 0.45),
    diagnostics_enabled=os.getenv("DIAGNOSTICS_ENABLED", "true").lower() == "true",
    diagnostics_max_preview_chars=_int("DIAGNOSTICS_MAX_PREVIEW_CHARS", 400),
    grounding_enabled=os.getenv("ENTITY_GROUNDING_ENABLED", "true").lower() == "true",
    retrieval_timeout_seconds=_float("RETRIEVAL_TIMEOUT_SECONDS", 15.0),
    hybrid_fallback_on_error=os.getenv("HYBRID_FALLBACK_ON_ERROR", "true").lower() == "true",
    dedup_similarity_threshold=_float("DEDUP_SIMILARITY_THRESHOLD", 0.75),
    reranking_enabled=os.getenv("RERANKING_ENABLED", "true").lower() == "true",
    rerank_candidate_limit=_int("RERANK_CANDIDATE_LIMIT", 10),
    rerank_skip_confidence_threshold=_float("RERANK_SKIP_CONFIDENCE_THRESHOLD", 0.75),
    rerank_score_cutoff=_float("RERANK_SCORE_CUTOFF", -5.0),
    # Adaptive retrieval depth: complex questions (multi-part, comparative,
    # procedural, analytical) earn a bounded bonus over the fixed defaults;
    # simple factual questions keep the focused default so latency does not
    # rise where more evidence is not needed.
    adaptive_retrieval_enabled=os.getenv("ADAPTIVE_RETRIEVAL_ENABLED", "true").lower() == "true",
    adaptive_depth_bonus=_int("ADAPTIVE_DEPTH_BONUS", 2),
    adaptive_top_k_cap=_int("ADAPTIVE_TOP_K_CAP", 16),
    adaptive_context_bonus=_int("ADAPTIVE_CONTEXT_BONUS", 2),
    adaptive_character_bonus=_int("ADAPTIVE_CHARACTER_BONUS", 2500),
    adaptive_character_cap=_int("ADAPTIVE_CHARACTER_CAP", 16000),
    # Evidence-coverage repair: only requirements whose first-pass evidence is
    # below the overlap threshold are retried, at most the configured number,
    # with a deeper cut. Overlap filters keep marginal chunks out of context.
    adaptive_coverage_enabled=os.getenv("ADAPTIVE_COVERAGE_ENABLED", "true").lower() == "true",
    adaptive_secondary_max_requirements=_int("ADAPTIVE_SECONDARY_MAX_REQUIREMENTS", 2),
    adaptive_secondary_top_k=_int("ADAPTIVE_SECONDARY_TOP_K", 6),
    adaptive_secondary_min_overlap=_float("ADAPTIVE_SECONDARY_MIN_OVERLAP", 0.5),
    semantic_cache_enabled=os.getenv("SEMANTIC_CACHE_ENABLED", "true").lower() == "true",
    semantic_cache_threshold=_float("SEMANTIC_CACHE_THRESHOLD", 0.95),
    semantic_cache_ttl_seconds=_int("SEMANTIC_CACHE_TTL_SECONDS", 86400),
    semantic_cache_max_entries=_int("SEMANTIC_CACHE_MAX_ENTRIES", 1000),
    benchmark_concurrency=_int("EVAL_MAX_CONCURRENCY", _int("BENCHMARK_CONCURRENCY", 3)),
    eval_max_concurrency=_int("EVAL_MAX_CONCURRENCY", _int("BENCHMARK_CONCURRENCY", 3)),
    eval_metric_concurrency=_int("EVAL_METRIC_CONCURRENCY", 4),
    eval_slow_generation_ms=_int("EVAL_SLOW_GENERATION_MS", 45000),
    eval_question_timeout_seconds=_int("EVAL_QUESTION_TIMEOUT_SECONDS", 660),
    change_impact_use_llm=os.getenv("CHANGE_IMPACT_USE_LLM", "true").lower() == "true",
    change_impact_use_semantic=os.getenv("CHANGE_IMPACT_USE_SEMANTIC", "true").lower() == "true",
    embedding_max_retries=_int("EMBEDDING_MAX_RETRIES", 3),
    embedding_retry_delay_seconds=_float("EMBEDDING_RETRY_DELAY_SECONDS", 1.0),
    google_api_key=os.getenv("GOOGLE_API_KEY"),
    pinecone_api_key=os.getenv("PINECONE_API_KEY"),
    pinecone_index=os.getenv("PINECONE_INDEX", "querya-minilm-rag"),
    embedding_model=os.getenv("EMBEDDING_MODEL", "models/all-MiniLM-L6-v2"),
    embedding_dimensions=_int("EMBEDDING_DIMENSIONS", 384),
    embedding_batch_size=_int("EMBEDDING_BATCH_SIZE", 64),
    # Pinecone rejects any single write request larger than 10 MB, so writes are
    # always split into bounded batches instead of one whole-corpus request.
    pinecone_upsert_batch_size=_int("PINECONE_UPSERT_BATCH_SIZE", 100),
    pinecone_delete_batch_size=_int("PINECONE_DELETE_BATCH_SIZE", 500),
    pinecone_max_retries=_int("PINECONE_MAX_RETRIES", 3),
    pinecone_retry_delay_seconds=_float("PINECONE_RETRY_DELAY_SECONDS", 1.5),
    chunk_size=_int("CHUNK_SIZE", 800),
    chunk_overlap=_int("CHUNK_OVERLAP", 150),
    chunk_size_overrides=_chunk_overrides(),
    generation_model=os.getenv("LLM_MODEL", os.getenv("GENERATION_MODEL", "nemotron-3-nano:30b-cloud")),
    llm_rate_limit_message=os.getenv(
        "LLM_RATE_LIMIT_MESSAGE",
        "The AI response service is temporarily rate-limited. Please try again in a moment.",
    ),
    llm_quota_exhausted_message=os.getenv(
        "LLM_QUOTA_EXHAUSTED_MESSAGE",
        "The AI response service has reached its usage limit for now. Please try again later, or ask an administrator to configure a fallback model.",
    ),
    llm_error_message=os.getenv(
        "LLM_ERROR_MESSAGE",
        "The AI response service is temporarily unavailable. Please try again shortly.",
    ),
    reranker_model=os.getenv("RERANKER_MODEL", "cross-encoder/ms-marco-MiniLM-L-6-v2"),
    semantic_top_k=_int("HYBRID_SEMANTIC_TOP_K", 20),
    keyword_top_k=_int("HYBRID_KEYWORD_TOP_K", 20),
    rrf_k=_int("HYBRID_RRF_K", 60),
    fusion_candidate_limit=_int("HYBRID_FUSION_CANDIDATE_LIMIT", 50),
    rerank_top_k=_int("HYBRID_RERANK_TOP_K", 10),
    context_character_limit=_int("HYBRID_CONTEXT_CHARACTER_LIMIT", 12000),
    # A question that names one source file and asks for it to be explained is
    # answered from that file's own chunks, in source order. The global budget is
    # sized for prose samples, so whole-file coverage gets its own cap; it is a
    # cap, not a licence to exceed it — chunks past the cap are reported as
    # omitted rather than dropped silently.
    code_file_context_max_chunks=_int("CODE_FILE_CONTEXT_MAX_CHUNKS", 24),
    code_file_context_character_limit=_int("CODE_FILE_CONTEXT_CHARACTER_LIMIT", 20000),
    evidence_relevance_floor=_float("EVIDENCE_RELEVANCE_FLOOR", 0.20),
    evidence_relevance_relative=_float("EVIDENCE_RELEVANCE_RELATIVE", 0.25),
    evidence_semantic_endorse_floor=_float("EVIDENCE_SEMANTIC_ENDORSE_FLOOR", 0.65),
    evidence_semantic_low_floor=_float("EVIDENCE_SEMANTIC_LOW_FLOOR", 0.50),
    evidence_grounding_threshold=_float("EVIDENCE_GROUNDING_THRESHOLD", 0.10),
    evidence_min_citations=_int("EVIDENCE_MIN_CITATIONS", 1),
    bm25_cache_path=os.getenv("BM25_CACHE_PATH", "cache/bm25_corpus.json"),
    upload_namespace_prefix=os.getenv("UPLOAD_NAMESPACE_PREFIX", "upload-"),
    retrieval_log_max_results=_int("RETRIEVAL_LOG_MAX_RESULTS", 10),
    self_rag_confidence_threshold=_float("SELF_RAG_CONFIDENCE_THRESHOLD", 0.55),
    self_rag_relevance_threshold=_float("SELF_RAG_RELEVANCE_THRESHOLD", 0.50),
    self_rag_max_retries=_int("SELF_RAG_MAX_RETRIES", 2),
    knowledge_base_path=os.getenv("KNOWLEDGE_BASE_PATH", "knowledge_base"),
    employee_directory_path=os.getenv("EMPLOYEE_DIRECTORY_PATH", "knowledge_base/employee_directory.json"),
    structure_boost_weight=_float("STRUCTURE_BOOST_WEIGHT", 0.6),
    structured_expansion_rows=_int("STRUCTURED_EXPANSION_ROWS", 100),
    data_dir=os.getenv("DATA_DIR", "data"),
    database_path=os.getenv("DATABASE_PATH", "data/querya.db"),
    memory_top_k=_int("MEMORY_TOP_K", 3),
    memory_intent_top_k=_int("MEMORY_INTENT_TOP_K", 3),
    memory_entry_text_limit=_int("MEMORY_ENTRY_TEXT_LIMIT", 6000),
    history_turns=_int("HISTORY_TURNS", 4),
    memory_expiry_days=_int("MEMORY_EXPIRY_DAYS", 90),
    memory_min_score=_float("MEMORY_MIN_SCORE", 0.18),
    jwt_secret_key=os.getenv("JWT_SECRET_KEY"),
    jwt_algorithm=_hmac_algorithm(),
    access_token_minutes=_access_token_minutes(),
    refresh_token_days=_int("JWT_REFRESH_TOKEN_DAYS", 7),
    auth_cookie_secure=os.getenv("AUTH_COOKIE_SECURE", "false").lower() == "true",
    auth_cookie_samesite=os.getenv("AUTH_COOKIE_SAMESITE", "lax").strip().lower() or "lax",
    auth_cookie_domain=os.getenv("AUTH_COOKIE_DOMAIN") or None,
    access_cookie_name=os.getenv("AUTH_ACCESS_COOKIE", "querya_access"),
    refresh_cookie_name=os.getenv("AUTH_REFRESH_COOKIE", "querya_refresh"),
    csrf_cookie_name=os.getenv("AUTH_CSRF_COOKIE", "querya_csrf"),
    auto_seed_users=os.getenv("AUTO_SEED_USERS", "false").lower() == "true",
    seed_users_file=os.getenv("SEED_USERS_FILE", "data/seed_users.json"),
    seed_users_json=os.getenv("SEED_USERS_JSON") or None,
    allow_plaintext_seed_passwords=os.getenv("ALLOW_PLAINTEXT_SEED_PASSWORDS", "false").lower() == "true",
    rotate_seed_passwords=os.getenv("ROTATE_SEED_PASSWORDS", "false").lower() == "true",
    cors_allow_origins=[
        origin.strip()
        for origin in os.getenv(
            "CORS_ALLOW_ORIGINS",
            DEFAULT_CORS_ALLOW_ORIGINS,
        ).split(",")
        if origin.strip()
    ],
    connector_namespace_prefix=os.getenv("CONNECTOR_NAMESPACE_PREFIX", "conn-"),
    connector_work_dir=os.getenv("CONNECTOR_WORK_DIR", "data/connectors"),
    connector_allowed_roots=[
        root.strip() for root in os.getenv("CONNECTOR_ALLOWED_ROOTS", "").split(os.pathsep) if root.strip()
    ],
    upload_max_bytes=_int("UPLOAD_MAX_BYTES", 100 * 1024 * 1024),
    connector_supported_extensions=[
        ext.strip().lower()
        for ext in os.getenv(
            "CONNECTOR_SUPPORTED_EXTENSIONS",
            ".pdf,.docx,.txt,.csv,.xlsx,.md,.rst,.pptx,.png,.jpg,.jpeg,.webp,.py,.js,.ts,.jsx,.tsx,.java,.go,.rs,.cpp,.c,.h,.hpp,.cs,.rb,.php,.sql,.json,.yaml,.yml,.toml,.xml,.sh,.html,.css",
        ).split(",")
        if ext.strip()
    ],
    zip_max_archive_bytes=_int("ZIP_MAX_ARCHIVE_BYTES", 128 * 1024 * 1024),
    zip_max_extracted_bytes=_int("ZIP_MAX_EXTRACTED_BYTES", 512 * 1024 * 1024),
    zip_max_file_bytes=_int("ZIP_MAX_FILE_BYTES", 32 * 1024 * 1024),
    zip_max_files=_int("ZIP_MAX_FILES", 5000),
    zip_max_depth=_int("ZIP_MAX_DEPTH", 24),
    zip_max_compression_ratio=_float("ZIP_MAX_COMPRESSION_RATIO", 1000.0),
    zip_copy_block_bytes=_int("ZIP_COPY_BLOCK_BYTES", 1024 * 1024),
    zip_report_entry_limit=_int("ZIP_REPORT_ENTRY_LIMIT", 200),
    zip_allowed_extensions=_csv_list("ZIP_ALLOWED_EXTENSIONS", ""),
    ingestion_excluded_dirs=_csv_list(
        "INGESTION_EXCLUDED_DIRS",
        ".git,.svn,.hg,node_modules,__pycache__,.venv,venv,dist,build,target,.next,.idea,.vscode",
    ),
    image_generation_provider=os.getenv("IMAGE_GENERATION_PROVIDER", "none").strip().lower(),
    image_generation_model=os.getenv("IMAGE_GENERATION_MODEL", ""),
    image_generation_base_url=os.getenv("IMAGE_GENERATION_BASE_URL", ""),
    image_generation_api_key=os.getenv("IMAGE_GENERATION_API_KEY"),
    image_generation_timeout_seconds=_int("IMAGE_GENERATION_TIMEOUT_SECONDS", 120),
    image_generation_default_size=os.getenv("IMAGE_GENERATION_SIZE", "1024x1024"),
    image_generation_max_edge=_int("IMAGE_GENERATION_MAX_EDGE", 2048),
    generated_image_dir=os.getenv("GENERATED_IMAGE_DIR", os.getenv("DATA_DIR", "data") + "/generated_images"),
    annotated_image_dir=os.getenv("ANNOTATED_IMAGE_DIR", os.getenv("DATA_DIR", "data") + "/annotated_images"),
    annotation_enabled=os.getenv("IMAGE_ANNOTATION_ENABLED", "true").lower() == "true",
    annotation_timeout_seconds=_int("IMAGE_ANNOTATION_TIMEOUT_SECONDS", 180),
)

# Compatibility exports for existing modules and deployments.
LLM_PROVIDER = settings.llm_provider
EMBEDDING_PROVIDER = settings.embedding_provider
VISION_PROVIDER = settings.vision_provider
VISION_MODEL = settings.vision_model
VISION_ENABLED = settings.vision_enabled
OLLAMA_BASE_URL = settings.ollama_base_url
LLM_MODEL = settings.generation_model
EMBEDDING_MODEL = settings.embedding_model
GOOGLE_API_KEY = settings.google_api_key
PINECONE_API_KEY = settings.pinecone_api_key
PINECONE_INDEX = settings.pinecone_index
JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY")
GMAIL_HOST = os.getenv("GMAIL_HOST", os.getenv("SMTP_HOST", "smtp.gmail.com"))
GMAIL_PORT = _int("GMAIL_PORT", _int("SMTP_PORT", 587))
GMAIL_USERNAME = os.getenv("GMAIL_USERNAME", os.getenv("EMAIL_ADDRESS", ""))
GMAIL_APP_PASSWORD = os.getenv("GMAIL_APP_PASSWORD", os.getenv("EMAIL_PASSWORD", ""))
GMAIL_FROM = os.getenv("GMAIL_FROM", os.getenv("GMAIL_USERNAME", os.getenv("EMAIL_ADDRESS", "")))
EMAIL_ADDRESS = GMAIL_USERNAME
EMAIL_PASSWORD = GMAIL_APP_PASSWORD
SMTP_HOST = GMAIL_HOST
SMTP_PORT = GMAIL_PORT
SMTP_USE_TLS = os.getenv("SMTP_USE_TLS", "true").lower() == "true"
COMPANY_NAME = os.getenv("COMPANY_NAME", "Querya Enterprise")
EMAIL_SIGNATURE = os.getenv("EMAIL_SIGNATURE", "")
KNOWLEDGE_BASE_PATH = settings.knowledge_base_path
EMPLOYEE_DIRECTORY_PATH = settings.employee_directory_path
