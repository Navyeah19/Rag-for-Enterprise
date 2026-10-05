import logging
import re

from backend.config import settings
from backend.services.llm_service import LLMError, generate_text
from backend.services.query_intent import answer_shape_directive, parse_response_length

logger = logging.getLogger(__name__)

_NOT_FOUND = "I couldn't find this information in the enterprise knowledge base."

_SOURCE_AWARE_RULES = """- The context is grouped by source. Every SOURCE block names its source file
  and source type, and each evidence item under it carries its own location
  (page/sheet/row/slide) and chunk id when those are known. Preserve these
  source distinctions when answering, and use the source that directly
  supports each claim.
- Do not combine unrelated evidence, and do not treat statements from
  different sources as describing the same entity unless the evidence itself
  establishes that relationship.
- Evidence labeled "[Visual Evidence from ...]" or carrying a text_origin of
  vision / ocr_and_vision / embedded_image_metadata comes from image
  understanding; a text_origin of "ocr" is text extracted from an image. Only
  such evidence supports claims about what is visible in an image — layout,
  spatial relationships, maps, diagrams, charts, or table structure. Ordinary
  text that has no text_origin field does not.
- Use only the supplied evidence. Do not invent missing information and do not
  use outside knowledge. When source metadata is available, preserve it when
  reporting where a fact came from."""


def _length_directive(question: str) -> str:
    """Return a prompt directive when the question asks for a target length."""
    length = parse_response_length(question)
    if not length.words or not length.unit:
        return ""
    count, unit = length.words, length.unit
    if unit == "paragraph":
        return (
            f"- The user asked for about {count} paragraph(s). Keep the answer "
            f"within roughly {count} short paragraph(s); do not pad it out."
        )
    tolerance = max(1, int(round(count * settings.word_count_tolerance)))
    return (
        f"- The user asked for about {count} {unit}s. Aim for roughly "
        f"{count} {unit}s ({count - tolerance} to {count + tolerance}), and do "
        f"not go far outside that length."
    )


def extract_authoritative_table(context: str) -> str | None:
    """Extract authoritative Markdown table from context if present."""
    if not context or not context.strip():
        return None
    # 1. Match AUTHORITATIVE TABLE marker block
    # Allow for 1 or more newlines and optional leading whitespace
    table_match = re.search(
        r"AUTHORITATIVE TABLE[^\n]*\n+(?:\s*)+(###\s+[^\n]+\n+(?:\s*)+\|[^\n]+\|\n+(?:\s*)+\|[-| :]+\|\n+(?:\s*)+(?:\|[^\n]+\|\n?)+)",
        context,
        re.MULTILINE,
    )
    if table_match:
        table_text = table_match.group(1).strip()
        # Normalize: remove leading whitespace from each line
        lines = table_text.split('\n')
        normalized_lines = [line.lstrip() for line in lines]
        return '\n'.join(normalized_lines)

    # 2. Match standalone markdown table with heading (allow leading whitespace)
    table_match_standalone = re.search(
        r"(?:\s*)+(###\s+[^\n]+\n+(?:\s*)+\|[^\n]+\|\n+(?:\s*)+\|[-| :]+\|\n+(?:\s*)+(?:\|[^\n]+\|\n?)+)",
        context,
        re.MULTILINE,
    )
    if table_match_standalone:
        table_text = table_match_standalone.group(1).strip()
        # Normalize: remove leading whitespace from each line
        lines = table_text.split('\n')
        normalized_lines = [line.lstrip() for line in lines]
        return '\n'.join(normalized_lines)

    return None


def is_structured_data_query(question: str) -> bool:
    """Determine if a query is asking for structured table records, roster, employees, projects, or allocations."""
    q = (question or "").lower()
    if re.search(r"^\s*how many\b", q) and not any(kw in q for kw in ("table", "list", "show", "who", "which", "roster", "all")):
        return False

    keywords = (
        "who works",
        "who is on",
        "working on",
        "work on",
        "team",
        "members",
        "roster",
        "allocation",
        "allocations",
        "assigned",
        "allocated",
        "department",
        "departments",
        "employees",
        "employee",
        "project",
        "projects",
        "table",
        "list all",
        "show all",
        "cross-document",
        "join",
        "records",
        "rows",
        "entries",
        "excel",
        "csv",
        "spreadsheet",
    )
    return any(kw in q for kw in keywords)


def validate_and_correct_structured_answer(answer: str, authoritative_table: str | None) -> str:
    """Validate generated answer against verified structured result.

    If records are missing, duplicated, changed, or unsupported, directly render
    the verified authoritative table without LLM reconstruction.
    """
    if not authoritative_table:
        return answer
    if not answer or not answer.strip():
        return authoritative_table

    auth_rows = [
        line.strip()
        for line in authoritative_table.splitlines()
        if line.strip().startswith("|") and "---" not in line
    ]
    if len(auth_rows) <= 1:
        return authoritative_table

    auth_data_rows = auth_rows[1:]  # skip header
    ans_lines = [line.strip() for line in answer.splitlines()]

    has_table = any(line.startswith("|") and "---" in line for line in ans_lines)
    if not has_table:
        return authoritative_table

    for auth_row in auth_data_rows:
        cells = [c.strip() for c in auth_row.strip("|").split("|")]
        key_id = cells[0] if cells else ""
        if key_id and key_id.lower() not in ("unknown", "(unknown)"):
            if not any(key_id.lower() in line.lower() for line in ans_lines):
                return authoritative_table

    return answer


def generate_answer(question, context):
    if not (context or "").strip():
        return settings.missing_source_message or _NOT_FOUND

    # Pipeline-level structured query consistency enforcement:
    # For any query involving Excel/table data, employees, projects, departments, allocations,
    # or cross-document joins, always use the complete structured retrieval result as the single
    # source of truth and return the verified records in a table first.
    authoritative_table = None
    if is_structured_data_query(question):
        authoritative_table = extract_authoritative_table(context)
        if authoritative_table:
            return authoritative_table

    prompt = f"""
You are an enterprise AI assistant.

Answer ONLY from the provided context.

If the answer is not present, reply exactly:
"I couldn't find this information in the enterprise knowledge base."

Rules:
- Answer the exact question using the supplied enterprise context as primary evidence.
- Include the specific facts that answer it; never substitute a generic description for details present in the evidence.
- Do not infer facts absent from the context. If the evidence is insufficient, say so.
- Use citations only for sources represented in the supplied context, and keep each citation attached to the claims it supports.
- {answer_shape_directive(question)}
- First, determine what the user is actually asking for: a count, a list of
  items or responsibilities, one or more specific people or entities, a comparison between two
  things, a concise summary, or an explanation of why or how something works.
  Then give the smallest answer that fully satisfies that request.
- Match the answer to the requested form:
  * a count -> state the number, at most with one short sentence of context;
  * a structured cross-table question / table data / joined records / team roster / allocations -> ALWAYS use the complete structured retrieval result as the single source of truth and render the verified joined records as a markdown table first with a concise heading before it (e.g. `### [Heading]`). The table column names must be derived dynamically from the actual source schemas (e.g. Employee ID, Employee Name, Project Role, Department, Location, etc., preserving each as a separate column). Include exactly one record per row. Use verified matching keys only. Do not calculate, infer, add, remove, or modify structured records. Format only the verified records provided in STRUCTURED_RESULT. If a value is (unknown), preserve (unknown). Use only the supplied evidence;
  * list and responsibility questions (e.g. responsibilities, duties, functions, roles, key capabilities, or categorized lists) -> produce a concise, structured answer:
    1. Start with a clear heading that names the items the user actually asked for; never reuse an example heading or introduce an entity that the evidence does not identify, followed by a blank line;
    2. Present each distinct responsibility, function, or item as a bold category followed by a colon and exactly one concise explanatory sentence (e.g. `**Category Name**: Explanatory sentence.`);
    3. Keep every entry strictly grounded in the retrieved evidence and do not add unsupported or fabricated information;
    4. Apply this format dynamically to any similar list or responsibility questions without hardcoding headings, categories, or content;
  * a simple list / single-source enumeration of items or entities -> answer bullet-wise with one bullet point `- ` per record;
  * a lookup of people or entities -> answer with the names of every matching entity found in the context;
  * a comparison -> contrast the two things directly, stating the key facts about both sides, keeping it brief;
  * a summary -> condense the key points into a short paragraph;
  * an explanation -> explain the reason or process briefly.
- When the user asks for an enumeration or a complete set, include all of the
  matching items present in the context; never under-report. Treat each record
  in the context as a separate item and do not collapse entries that happen to
  share a name or label. Omit only items that are not requested or not present
  in the context.
- Never guess, hallucinate, or invent missing records, names, departments, locations,
  roles, IDs, or relationships. If a field or relationship is not present in the
  evidence, report it as unknown/unavailable.
- Do not add extra items, commentary, or detail the user did not ask for.
  Expand only when the user explicitly requests more detail.
- State the answer directly in your first sentence (or clear heading for list and responsibility questions). No preamble, no
  "I need to answer...", "Looking through the context...", no restating the
  question, and no meta-commentary about which sections you read.
- Never expose reasoning or the retrieval process. Do not use phrases like
  "I found...", "Based on the context...", "Looking through the documents...",
  or "The retrieved information shows...". Do not narrate or walk through the
  evidence, do not output chain-of-thought or reasoning tags. Return only the
  final answer.
- Do not restate large portions of the retrieved text. Use the evidence only
  to determine the answer, then state it in your own words.
- Do not describe the search process or list source documents.
- The context may contain TEXT evidence and VISUAL evidence (image understanding
  labeled "[Visual Evidence from ...]"). Use whichever applies: for questions
  about what is visible in an image — layout, location, spatial relationships,
  maps, diagrams, charts, or table structure — rely on the visual evidence.
{_SOURCE_AWARE_RULES}
{_length_directive(question)}

Context:
{context}

Question:
{question}
"""

    try:
        raw_answer = generate_text(prompt)
        return validate_and_correct_structured_answer(raw_answer, authoritative_table)

    except LLMError as error:
        message = str(error).upper()
        logger.warning(
            "llm_generation_failed",
            extra={"status": "rate_limited" if "429" in message or "RESOURCE_EXHAUSTED" in message else "provider_error"},
        )
        if "429" in message or "RESOURCE_EXHAUSTED" in message:
            return settings.llm_rate_limit_message
        return settings.llm_error_message


def generate_workspace_answer(
    question,
    context,
    memory_context: str = "",
    workspace: str = "enterprise",
    uploaded_files: list[str] | None = None,
):
    if not (context or "").strip():
        return settings.missing_source_message or _NOT_FOUND

    # Pipeline-level structured query consistency enforcement:
    # For any query involving Excel/table data, employees, projects, departments, allocations,
    # or cross-document joins, always use the complete structured retrieval result as the single
    # source of truth and return the verified records in a table first.
    authoritative_table = None
    if is_structured_data_query(question):
        authoritative_table = extract_authoritative_table(context)
        if authoritative_table:
            return authoritative_table

    memory_section = ""
    if memory_context.strip():
        memory_section = f"""
Previous context (from earlier conversations and this conversation's history).
Use it only to resolve references like "yesterday's discussion" or "our
previous work"; prefer freshly retrieved evidence when they conflict:

{memory_context}
"""

    files_section = ""
    if uploaded_files:
        files_section = "Uploaded files available in this workspace:\n" + "\n".join(
            f"- {name}" for name in uploaded_files
        )

    prompt = f"""
You are an enterprise AI assistant.

Answer ONLY from the provided context (and previous context when it resolves a
reference to earlier work).

If the answer is not present, reply exactly:
"I couldn't find this information in the enterprise knowledge base."

Rules:
- Answer the exact question using the supplied enterprise context as primary evidence.
- Include the specific facts that answer it; never substitute a generic description for details present in the evidence.
- Do not infer facts absent from the context. If the evidence is insufficient, say so.
- Use citations only for sources represented in the supplied context, and keep each citation attached to the claims it supports.
- {answer_shape_directive(question)}
- First, determine what the user is actually asking for: a count, a list of
  items or responsibilities, one or more specific people or entities, a comparison between two
  things, a concise summary, or an explanation of why or how something works.
  Then give the smallest answer that fully satisfies that request.
- Match the answer to the requested form:
  * a count -> state the number, at most with one short sentence of context;
  * a structured cross-table question / table data / joined records / team roster / allocations -> ALWAYS use the complete structured retrieval result as the single source of truth and render the verified joined records as a markdown table first with a concise heading before it (e.g. `### [Heading]`). The table column names must be derived dynamically from the actual source schemas (e.g. Employee ID, Employee Name, Project Role, Department, Location, etc., preserving each as a separate column). Include exactly one record per row. Use verified matching keys only. Do not calculate, infer, add, remove, or modify structured records. Format only the verified records provided in STRUCTURED_RESULT. If a value is (unknown), preserve (unknown). Use only the supplied evidence;
  * list and responsibility questions (e.g. responsibilities, duties, functions, roles, key capabilities, or categorized lists) -> produce a concise, structured answer:
    1. Start with a clear heading that names the items the user actually asked for; never reuse an example heading or introduce an entity that the evidence does not identify, followed by a blank line;
    2. Present each distinct responsibility, function, or item as a bold category followed by a colon and exactly one concise explanatory sentence (e.g. `**Category Name**: Explanatory sentence.`);
    3. Keep every entry strictly grounded in the retrieved evidence and do not add unsupported or fabricated information;
    4. Apply this format dynamically to any similar list or responsibility questions without hardcoding headings, categories, or content;
  * a simple list / single-source enumeration of items or entities -> answer bullet-wise with one bullet point `- ` per record;
  * a lookup of people or entities -> answer with the names of every matching entity found in the context;
  * a comparison -> contrast the two things directly, stating the key facts about both sides, keeping it brief;
  * a summary -> condense the key points into a short paragraph;
  * an explanation -> explain the reason or process briefly.
- When the user asks for an enumeration or a complete set, include all of the
  matching items present in the context; never under-report. Treat each record
  in the context as a separate item and do not collapse entries that happen to
  share a name or label. Omit only items that are not requested or not present
  in the context.
- Never guess, hallucinate, or invent missing records, names, departments, locations,
  roles, IDs, or relationships. If a field or relationship is not present in the
  evidence, report it as unknown/unavailable.
- Do not add extra items, commentary, or detail the user did not ask for.
  Expand only when the user explicitly requests more detail.
- State the answer directly in your first sentence (or clear heading for list and responsibility questions). No preamble, no
  "I need to answer...", "Looking through the context...", no restating the
  question, and no meta-commentary about which sections you read.
- Never expose reasoning or the retrieval process. Do not use phrases like
  "I found...", "Based on the context...", "Looking through the documents...",
  or "The retrieved information shows...". Do not narrate or walk through the
  evidence, do not output chain-of-thought or reasoning tags. Return only the
  final answer.
- Do not restate large portions of the retrieved text. Use the evidence only
  to determine the answer, then state it in your own words.
- Do not describe the search process or list source documents.
- The context may contain TEXT evidence and VISUAL evidence (image understanding
  labeled "[Visual Evidence from ...]"). Use whichever applies: for questions
  about what is visible in an image — layout, location, spatial relationships,
  maps, diagrams, charts, or table structure — rely on the visual evidence.
- When the question references earlier work (e.g. "continue yesterday's
  discussion"), use the previous context to anchor the topic, then answer from
  the retrieved evidence.
{_SOURCE_AWARE_RULES}
{_length_directive(question)}
{memory_section}
{files_section}

Context:
{context}

Question:
{question}
"""

    try:
        raw_answer = generate_text(prompt)
        return validate_and_correct_structured_answer(raw_answer, authoritative_table)

    except LLMError as error:
        message = str(error).upper()
        logger.warning(
            "llm_generation_failed",
            extra={"status": "rate_limited" if "429" in message or "RESOURCE_EXHAUSTED" in message else "provider_error"},
        )
        if "429" in message or "RESOURCE_EXHAUSTED" in message:
            return settings.llm_rate_limit_message
        return settings.llm_error_message
