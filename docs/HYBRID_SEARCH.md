# Hybrid Search Architecture

## Retrieval flow

```text
User Query
  -> Query Understanding (agent planner when /agent/chat is used)
  -> Optional metadata filter
  -> Pinecone semantic search
  -> Prebuilt BM25 keyword search
  -> Reciprocal Rank Fusion
  -> Cross-Encoder reranking
  -> Deduplicated, size-bounded context builder
  -> LLM response with citations
```

All company and upload chat routes use `HybridSearchService`. The agent service delegates its enterprise and upload retrieval branches to the same service, so ranking behavior is consistent across endpoints.

## Ingestion

`/knowledge/index` loads PDFs, DOCX, TXT, CSV, and XLSX files, chunks them, generates the existing Gemini embeddings, and upserts them to Pinecone. The same chunks are persisted to the configured BM25 corpus cache during indexing. This avoids rebuilding a keyword corpus for every question.

Upload indexing follows the same process. Its Pinecone vectors use a configured session namespace, and its BM25 collection uses the same identifier. Clearing an upload session clears both stores.

## Ranking

- Semantic results come from Pinecone with optional metadata filtering.
- BM25 ranks the cached corpus for the relevant collection.
- Reciprocal Rank Fusion combines rank positions rather than concatenating result lists.
- The configured Cross-Encoder assigns final relevance scores to only the fused candidate set.
- The context builder retains reranked order, drops duplicate IDs and normalized text, and enforces the configured character budget.

## Operations

All configuration is environment driven; see `.env.example`. Retrieval emits JSON logs for semantic candidates, BM25 candidates, RRF output, reranking scores, and final selected chunks. The logs include source and scoring metadata but omit chunk text to avoid exposing document contents.

## Compatibility

Existing API routes and response fields remain unchanged. `/knowledge/chat` additionally accepts an optional `metadata_filter` object. The frontend continues to consume `answer` and `citations` without changes.
