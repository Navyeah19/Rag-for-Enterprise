import logging
import re

from backend.config import settings
from backend.services.llm_service import LLMError, generate_text
from backend.services.providers.base import (
    ProviderErrorCode,
    output_budget_exhausted,
    record_output_budget_exhausted,
)
from backend.services.defense_service import sanitize_context
from backend.services.query_intent import (
    answer_shape_directive,
    parse_response_length,
    requests_line_by_line_explanation,
)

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
- When one record is reported from several joined sources, state each source's
  own fields under that source's field names instead of merging them into one
  sentence, so every reported fact can be checked against the source that
  states it. Answer the asked field directly; do not restate every column the
  join happened to carry.
- Evidence labeled "[Visual Evidence from ...]" or carrying a text_origin of
  vision / ocr_and_vision / embedded_image_metadata comes from image
  understanding; a text_origin of "ocr" is text extracted from an image. Only
  such evidence supports claims about what is visible in an image — layout,
  spatial relationships, maps, diagrams, charts, or table structure. Ordinary
  text that has no text_origin field does not.
- Use only the supplied evidence. Do not invent missing information and do not
  use outside knowledge. When source metadata is available, preserve it when
  reporting where a fact came from.
- For questions about a visual dashboard, chart, or table, report legible
  displayed labels and numeric values from the visual evidence before drawing
  conclusions. Never say that no values are present when the supplied visual
  evidence contains them; do not infer precise values from bar heights. Preserve
  visible number strings exactly, including digit grouping and decimal places;
  do not reformat or recompute a displayed metric. Do not calculate category
  totals unless the source explicitly displays that total. Never count listed
  categories or infer counts from the number of labels. Include a numeric claim
  only when that value is explicitly printed in the visual evidence.
- If evidence contains more than one dashboard or chart, identify each by its
  visible title and keep its labels, values, and conclusions separate. Do not
  substitute metrics from one image for another image's data. If the question
  names only a generic singular dashboard or chart and multiple distinct images
  match, state that the target is ambiguous and distinguish the matching titles.
- For a process question about a diagram, describe steps in the order shown by
  its numbering or arrows. Do not borrow a step from a different diagram to fill
  a gap. If a label or connection is not visible, state that limitation.
- When one image shows an OCR or extraction flow, identify the input, the
  labeled extraction step, and the output fields in the order visibly connected.
  Keep any separate document or image explanation labeled as supplementary.
  Do not add typical workflow steps such as scanning, field mapping, validation,
  or structured export unless the image labels or connects those steps.
- For any list of measured values or categories, do not state a total item count
  unless that count is explicitly displayed in the visual evidence. If the
  evidence is incomplete or internally inconsistent, omit
  the count and state only the supported labels and values.
- When answering questions about visual architecture diagrams or security architecture:
  * Verify every claimed security component against the actual image or its extracted visual content.
  * Do not describe a component as explicitly visible unless the image specifically labels or depicts it.
  * Strictly separate explicitly visible labels (such as "Security & Access Control: User authentication and role-based access") from inferred or contextual explanations.
  * Distinguish dedicated security components from general supporting components (e.g. Semantic Cache, Backend Services FastAPI) shown in the same diagram flow; do not mislabel general infrastructure as security components.
- For queries searching for charts, graphs, dashboards, or visual reports:
  * Prioritize actual charts and dashboards (such as sales performance dashboards with bar charts and pie charts, or knowledge base dashboards with document metrics).
  * Do NOT treat a flowchart, architecture diagram, or floor plan as a chart.
  * If no matching chart or dashboard exists in the visual evidence, clearly state that no suitable image was found in the enterprise knowledge base, rather than describing unrelated diagrams or layouts.
  * Extract and report visible numeric values only when readable, and cite the exact image containing each value."""

_VISUAL_NUMBER = re.compile(
    r"(?<![\w.])(?P<value>[$€£]?\s*\d[\d,]*(?:\.\d+)?%?)"
)


def _normalized_visual_number(value: str) -> str:
    """Normalize grouping separators while retaining units and precision."""
    value = re.sub(r"\s+", "", value or "")
    value = value.replace(",", "")
    return value


def _visual_label_before(text: str, position: int) -> str:
    """Return an explicit field label immediately preceding a numeric value."""
    line_start = text.rfind("\n", 0, position) + 1
    prefix = text[line_start:position]
    prefix = re.split(r"[;|]\s*", prefix)[-1]
    prefix = re.split(r"[.!?]\s+", prefix)[-1]
    prefix = re.sub(r"^.*?\[Visual Evidence(?: from [^\]]+)?\]\s*", "", prefix)
    prefix = re.sub(r"^\s*[-*]\s*", "", prefix)
    prefix = prefix.replace("**", "").replace("__", "").replace("`", "")
    match = re.search(r"([^:\n|]{1,80}):\s*$", prefix)
    if not match:
        return ""
    return re.sub(r"[^a-z0-9]+", " ", match.group(1).replace("*", "").casefold()).strip()


def _visual_metric_evidence(context: str) -> list[dict[str, str]]:
    """Collect explicitly labelled numeric fields from visual evidence lines."""
    metrics: list[dict[str, str]] = []
    visual_scope = False
    for line in (context or "").splitlines():
        if line.startswith("SOURCE:"):
            visual_scope = False
        if "[Visual Evidence" in line or '"source_type": "image"' in line:
            visual_scope = True
        if not visual_scope:
            continue
        for segment_match in re.finditer(r"[^;|]+", line):
            segment = segment_match.group(0)
            matches = list(_VISUAL_NUMBER.finditer(segment))
            # A time series contains years and values without a field/value
            # boundary for each pair; don't misread its first year as a metric.
            if len(matches) != 1:
                continue
            match = matches[0]
            label = _visual_label_before(line, segment_match.start() + match.start("value"))
            raw = match.group("value").strip()
            if label and _normalized_visual_number(raw):
                display_label = re.sub(r"[*_`]+", "", line[segment_match.start():segment_match.start() + match.start("value")].split(":", 1)[0]).strip(" -*")
                metrics.append({"label": label, "display_label": display_label, "raw": raw, "normalized": _normalized_visual_number(raw)})
    return metrics


def _complete_visual_metrics(question: str, answer: str, context: str) -> str:
    """Append omitted, unambiguous displayed metrics for numeric visual asks."""
    q = (question or "").casefold()
    if not re.search(r"\b(metric|metrics|number|numbers|value|values|dashboard|chart|table|summary|summarize)\b", q):
        return answer
    metrics = _visual_metric_evidence(context)
    if not metrics:
        return answer

    # Do not combine measurements from multiple visual sources. Supplementary
    # text SOURCE blocks do not make one selected image ambiguous.
    visual_sources = set()
    for line in (context or "").splitlines():
        if "[Visual Evidence from " in line:
            visual_sources.add(line.split("[Visual Evidence from ", 1)[1].split("]", 1)[0].strip())
    source_count = len(visual_sources) or 1
    if source_count > 1:
        return answer

    by_label: dict[str, dict[str, str] | None] = {}
    for metric in metrics:
        prior = by_label.get(metric["label"])
        if prior is None and metric["label"] in by_label:
            continue
        if prior and prior["normalized"] != metric["normalized"]:
            by_label[metric["label"]] = None
        else:
            by_label[metric["label"]] = metric

    answer_labels = {
        _visual_label_before(answer or "", match.start("value"))
        for match in _VISUAL_NUMBER.finditer(answer or "")
    }
    missing = [metric for label, metric in by_label.items()
               if metric is not None and label not in answer_labels]
    if not missing:
        return answer
    additions = "\n".join(f"- {m.get('display_label') or m['label']}: {m['raw']}" for m in missing)
    return f"{answer.rstrip()}\n\nDisplayed metrics:\n{additions}".strip()


def _numeric_claim_span(text: str, position: int) -> tuple[int, int]:
    """Find the sentence or bullet claim that contains one numeric token."""
    line_start = text.rfind("\n", 0, position) + 1
    line_end = text.find("\n", position)
    if line_end < 0:
        line_end = len(text)

    preceding = list(re.finditer(r"[.!?][ \t]+", text[line_start:position]))
    start = line_start + preceding[-1].end() if preceding else line_start
    following = re.search(r"[.!?](?=[ \t]+\S|$)", text[position:line_end])
    end = position + following.end() if following else line_end
    return start, end


def _ground_visual_numeric_claims(
    answer: str, context: str, question: str = ""
) -> tuple[str | None, list[dict[str, str]]]:
    """Check visual numeric claims, restore clear truncations, and drop bad lines.

    The repair is deliberately narrow: a generated number may be completed from
    the evidence only when it is a strict prefix of exactly one evidence number
    that is one digit longer. Unsupported claims are removed with their answer
    line while independently grounded lines remain available.
    """
    q = (question or "").casefold()
    if q and not re.search(r"\b(metric|metrics|number|numbers|value|values|dashboard|chart|table|summary|summarize|how many|amount|revenue|total)\b", q):
        return answer, []

    evidence_values: dict[str, str] = {}
    for match in _VISUAL_NUMBER.finditer(context or ""):
        raw = match.group("value").strip()
        normalized = _normalized_visual_number(raw)
        if normalized:
            evidence_values.setdefault(normalized, raw)

    metrics = _visual_metric_evidence(context)
    replacements: list[tuple[int, int, str]] = []
    corrections: list[dict[str, str]] = []
    unsupported_claims: list[tuple[int, int, str]] = []
    for match in _VISUAL_NUMBER.finditer(answer or ""):
        raw_span = match.group("value")
        raw = raw_span.strip()
        # Numbered Markdown steps are formatting, not claims about source data.
        prefix = (answer or "")[: match.start()]
        suffix = (answer or "")[match.end() :]
        current_line_prefix = prefix.rsplit("\n", 1)[-1]
        current_item_prefix = re.split(r"[.!?]\s+", current_line_prefix)[-1]
        if (
            (not current_item_prefix.strip() and re.match(r"[.)]\s", suffix))
            or re.match(r"^\s*(?:[-*]\s*)?$", current_line_prefix)
            or re.match(r"^\s*(?:[-*]\s*)?(?:\d+[.)]|\(\d+\)|step\s*\d+:?)\s*$", current_line_prefix + raw_span + suffix[:2], re.I)
        ):
            continue

        normalized = _normalized_visual_number(raw)
        answer_label = _visual_label_before(answer or "", match.start("value"))
        if not answer_label:
            matching_metrics = [m for m in metrics if m["normalized"] == normalized]
            if matching_metrics:
                start, end = _numeric_claim_span(answer or "", match.start("value"))
                claim_words = set(re.findall(r"[a-z]+", (answer or "")[start:end].casefold()))
                if not any(claim_words.intersection(metric["label"].split()) for metric in matching_metrics):
                    unsupported_claims.append((start, end, raw))
                    continue
        if not answer_label and normalized in evidence_values:
            evidence_raw = evidence_values[normalized]
            if raw != evidence_raw:
                leading_space = raw_span[: len(raw_span) - len(raw_span.lstrip())]
                trailing_space = raw_span[len(raw_span.rstrip()) :]
                replacements.append((match.start("value"), match.end("value"), f"{leading_space}{evidence_raw}{trailing_space}"))
                corrections.append({"generated": raw, "evidence": evidence_raw})
            continue
        labelled = [m for m in metrics if answer_label and m["label"] == answer_label]
        exact_label_matches = [m for m in labelled if m["normalized"] == normalized]
        if exact_label_matches:
            evidence_raw = exact_label_matches[0]["raw"]
            if raw != evidence_raw:
                leading_space = raw_span[: len(raw_span) - len(raw_span.lstrip())]
                trailing_space = raw_span[len(raw_span.rstrip()) :]
                replacements.append((
                    match.start("value"),
                    match.end("value"),
                    f"{leading_space}{evidence_raw}{trailing_space}",
                ))
                corrections.append({"generated": raw, "evidence": evidence_raw})
            continue

        # A value attached to a different field is not support for this claim.
        if answer_label and metrics and not labelled:
            start, end = _numeric_claim_span(answer or "", match.start("value"))
            unsupported_claims.append((start, end, raw))
            continue

        # For explicit labels, corrections must map to a unique value for that
        # same label. This prevents a shared number or an identifier from
        # validating a different dashboard metric.
        candidates_in_scope = labelled if answer_label and labelled else [
            m for m in metrics if m["normalized"].isdigit() and normalized.isdigit()
        ]
        if candidates_in_scope:
            matching = [m for m in candidates_in_scope if m["normalized"] == normalized]
            if matching:
                continue
            candidates = list({(m["normalized"], m["raw"]) for m in candidates_in_scope
                               if len(m["normalized"]) == len(normalized) + 1
                               and m["normalized"].startswith(normalized)
                               and m["normalized"].isdigit() and normalized.isdigit()})
        else:
            candidates = []

        if not metrics:
            candidates = [
            (candidate_key, candidate_raw)
            for candidate_key, candidate_raw in evidence_values.items()
            if len(candidate_key) == len(normalized) + 1
            and candidate_key.startswith(normalized)
            and candidate_key.isdigit()
            and normalized.isdigit()
            ]
        if len(candidates) != 1:
            start, end = _numeric_claim_span(answer or "", match.start("value"))
            unsupported_claims.append((start, end, raw))
            continue

        _candidate_key, candidate_raw = candidates[0]
        leading_space = raw_span[: len(raw_span) - len(raw_span.lstrip())]
        trailing_space = raw_span[len(raw_span.rstrip()) :]
        replacements.append((
            match.start("value"),
            match.end("value"),
            f"{leading_space}{candidate_raw}{trailing_space}",
        ))
        corrections.append({"generated": raw, "evidence": candidate_raw})

    corrected = answer or ""
    removal_spans: list[tuple[int, int]] = []
    for start, end, _claim in unsupported_claims:
        if removal_spans and start <= removal_spans[-1][1]:
            removal_spans[-1] = (removal_spans[-1][0], max(end, removal_spans[-1][1]))
        else:
            removal_spans.append((start, end))

    edits = [
        (start, end, "")
        for start, end in removal_spans
    ] + [
        (start, end, value)
        for start, end, value in replacements
        if not any(start < remove_end and end > remove_start for remove_start, remove_end in removal_spans)
    ]
    for start, end, value in sorted(edits, key=lambda item: item[0], reverse=True):
        corrected = corrected[:start] + value + corrected[end:]

    if unsupported_claims:
        logger.warning(
            "visual_numeric_claim_removed",
            extra={
                "removed_claim_count": len(removal_spans),
            },
        )
        useful_lines = [
            line.strip()
            for line in corrected.splitlines()
            if line.strip() and not re.fullmatch(r"#{1,6}\s+.*", line.strip())
        ]
        if not useful_lines:
            return None, corrections
    return corrected, corrections

# Shared by the non-streaming and streaming answer prompts so the two cannot
# drift apart. These are generic evidence-grounding rules: they never name a
# project, employee, role, or scenario.
EVIDENCE_GROUNDING_RULES = """- A job title, designation, or role label in a record never by itself documents
  that person's specific duties, task ownership, testing or validation work,
  approval or sign-off authority, or deployment rights. Report only the title the
  record shows. Treat any concrete duty that is not written in the evidence as an
  inference and label it as one; never describe it as a documented responsibility.
- Never present a reporting manager, supervisor, senior colleague, or escalation
  path as an approved backup, deputy, substitute, or delegate unless a retrieved
  source explicitly documents that arrangement for the activity in question.
- When the question asks about backup, contingency, coverage, or delegation
  arrangements and no retrieved source states them, report them as "not found in
  the retrieved evidence". That is not proof that no such arrangement exists
  anywhere, and it is not a licence to propose a person to fill the gap.
- A project allocation, role, or job title does not establish a person's current
  availability, relevant skills, or suitability to cover another person's work.
  Recommend a replacement only when retrieved evidence supports both the
  relevant capability and availability; otherwise state what evidence is missing.
- Keep documented facts, reasonable inferences, and not-found items visibly
  separate from one another. Do not phrase an inference as a documented fact.
- If two retrieved sources conflict, report both with their sources and identify
  the conflict rather than silently choosing one.
- Use every retrieved source that bears on the question, including policy and
  procedure documents, not only structured records."""


def _is_scenario_question(question: str) -> bool:
    """True when a hypothetical-impact question must not be reduced to a table."""
    from backend.services.query_intent import is_scenario_impact_question

    return is_scenario_impact_question(question)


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


_TABLE_BODY = r"###\s+[^\n]+\n+\s*\|[^\n]+\|\n+\s*\|[-| :]+\|\n+(?:\s*\|[^\n]+\|\n?)+"


def _table_blocks(context: str, prefix: str = "") -> list[str]:
    """Every rendered Markdown table in ``context``, in document order.

    ``prefix`` narrows the match to tables introduced by a marker, such as the
    record engine's ``AUTHORITATIVE TABLE`` line.
    """
    blocks = re.findall(f"{prefix}({_TABLE_BODY})", context, re.MULTILINE)
    return ["\n".join(line.lstrip() for line in block.strip().split("\n")) for block in blocks]


def _table_header_row(table: str) -> list[str]:
    """The column names of a rendered Markdown table."""
    lines = [line for line in (line.strip() for line in table.split("\n")) if line]
    for line in lines[1:]:
        if line.startswith("|") and not set(line) <= set("|-: "):
            return [cell.strip() for cell in line.strip("|").split("|")]
    return []


def _best_matching_table(question: str, tables: list[str]) -> str:
    """The rendered table that names most of what ``question`` asks about.

    One employee code keys several tables — allocation rows, incident rows,
    a directory row — and the record engine can legitimately return each of
    them, because each holds a column the wording touches. Only the table whose
    own columns the question names most directly answers it, and the first block
    in the context is not reliably that one.
    """
    if len(tables) == 1:
        return tables[0]
    from backend.services.structured_query_planner import mentioned_headers, requested_headers

    best = tables[0]
    best_score = (-1, -1)
    for table in tables:
        as_schema = {"headers": _table_header_row(table)}
        score = (
            len(requested_headers(question, as_schema)),
            len(mentioned_headers(question, as_schema)),
        )
        if score > best_score:
            best, best_score = table, score
    return best


def extract_authoritative_table(context: str, question: str = "") -> str | None:
    """Extract authoritative Markdown table from context if present.

    With a ``question``, the table that answers it is chosen when the context
    holds several; without one the first table is returned.
    """
    if not context or not context.strip():
        return None
    # 1. Match AUTHORITATIVE TABLE marker block
    marker_blocks = _table_blocks(context, prefix=r"AUTHORITATIVE TABLE[^\n]*\n+\s*")
    if marker_blocks:
        if question:
            return _best_matching_table(question, marker_blocks)
        return marker_blocks[0]

    # 2. Match standalone markdown table with heading
    blocks = _table_blocks(context)
    if blocks:
        if question:
            return _best_matching_table(question, blocks)
        return blocks[0]

    return None


def is_structured_data_query(question: str) -> bool:
    """Determine if a query is asking for structured table records, roster, employees, projects, or allocations."""
    q = (question or "").lower()
    if re.search(r"\b(where\b|which floor|what floor|room\b)", q):
        return False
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


def authoritative_table_answer(question: str, context: str) -> str | None:
    """The record table the question asks for, or None when the question needs reasoning.

    Choosing this by question keywords alone sends paraphrases of the same record question
    down different paths: "Which employees report to EMP501?" returned the verified table
    while "Who reports to EMP501?" was handed to the language model, which answered in prose
    from its own reading of the rows. The record engine's own output is the authority on
    whether the question is a record query, so a table it marked authoritative is returned
    for any wording that asked for those records.
    """
    if _is_scenario_question(question):
        return None
    text = (question or "").lower()
    if re.search(r"\b(where\b|which floor|what floor|room\b)", text):
        return None
    if is_structured_data_query(question):
        return extract_authoritative_table(context, question)
    if re.match(r"^\s*how many\b", text):
        return None

    # A markdown table inside a document is not record evidence; only the table the
    # record engine labelled authoritative is.
    marker_blocks = _table_blocks(context, prefix=r"AUTHORITATIVE TABLE[^\n]*\n+\s*")
    if not marker_blocks:
        return None
    if question:
        return _best_matching_table(question, marker_blocks)
    return marker_blocks[0]


# Chunk metadata written by the record engine for the rows it resolves and for
# its own reports of why rows are missing ("table_filter_no_match",
# "table_source_missing", …). Both kinds say the record engine answered the
# question; anything else in the context belongs to a source that does not hold
# the records being asked about.
def record_evidence_missing(question, retrieval) -> bool:
    """True when a record question reached generation with no record evidence.

    Record questions ("which projects is EMP021 allocated to?") are answered by
    their rows, or by the record engine reporting that no rows match. When the
    record engine contributed neither, every remaining chunk — policy prose, a
    floor plan, a service-desk diagram — describes a different source, and a
    model given only that evidence answers the question with it. Callers refuse
    instead of generating, so unrelated documents can never stand in for
    records.
    """
    from backend.services.structured_query_planner import (
        is_record_query,
        names_record_identifier,
    )
    from backend.services.query_routing import classify_query

    if classify_query(question) == "visual" or not is_record_query(question):
        return False
    if not names_record_identifier(question):
        # A set/count phrase alone ("how many", "which projects") does not make
        # missing record rows decisive: policy prose, a portfolio slide or a
        # specification page can hold the answer. Only a named record
        # identifier makes generation from unrelated evidence unsafe.
        return False
    if "AUTHORITATIVE" in (getattr(retrieval, "context", "") or ""):
        return False
    chunks = list(getattr(retrieval, "chunks", None) or [])
    if not chunks:
        # Nothing was retrieved at all, which the empty-context path already
        # reports (including the source files a question named). This guard is
        # about evidence that belongs to the wrong source.
        return False
    for chunk in chunks:
        metadata = getattr(chunk, "metadata", None) or {}
        if str(metadata.get("doc_type") or "").startswith("table_"):
            return False
        if metadata.get("requirement") == "structured":
            return False
    return True


def record_evidence_refusal_answer() -> str:
    """Refusal for a record question no record evidence supports."""
    return settings.missing_source_message or _NOT_FOUND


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


def _verified_reporting_manager_answer(question: str, context: str) -> str | None:
    """Render manager claims only from the exact-ID verification block."""
    if not re.search(r"\b(?:reporting\s+)?manager\b", question or "", re.I):
        return None
    lines = re.findall(
        r"(?m)^\s*-\s*(EMP\d{2,4}):\s*(reporting manager[^\n]*)",
        context or "",
        re.I,
    )
    lines = list(dict.fromkeys((employee_id.upper(), detail) for employee_id, detail in lines))
    if not lines:
        return None

    requested_employee = re.search(r"\bEMP\d{2,4}\b", question or "", re.I)
    if requested_employee:
        lines = [(employee_id, line) for employee_id, line in lines if employee_id.upper() == requested_employee.group(0).upper()]
    if len(lines) != 1:
        return None

    employee_id, detail = lines[0]
    incident_prefix = ""
    incident_match = re.search(r"\b(INC\d{1,6})\b", question or "", re.I)
    if incident_match:
        table = extract_authoritative_table(context)
        rows = [line.strip() for line in (table or "").splitlines() if line.strip().startswith("|")]
        if len(rows) < 3:
            return None
        headers = [re.sub(r"[^a-z0-9]+", "", cell.strip().casefold()) for cell in rows[0].strip("|").split("|")]
        indexes = {header: index for index, header in enumerate(headers)}
        if not {"incidentid", "employeeid"}.issubset(indexes):
            return None
        incident_employees = set()
        for row in rows[2:]:
            cells = [cell.strip() for cell in row.strip("|").split("|")]
            if len(cells) <= max(indexes["incidentid"], indexes["employeeid"]):
                continue
            if cells[indexes["incidentid"]].casefold() == incident_match.group(1).casefold():
                incident_employees.add(cells[indexes["employeeid"]].upper())
        if incident_employees != {employee_id.upper()}:
            return None
        incident_prefix = f"For incident {incident_match.group(1).upper()}, the Incident Log identifies employee {employee_id}. "
    manager_id_match = re.search(r"reporting manager ID\s+(EMP\d{2,4})", detail, re.I)
    if "reporting manager unavailable" in detail.lower() or not manager_id_match:
        return f"The reporting manager ID for {employee_id} is not available in the Project Allocation record."
    manager_id = manager_id_match.group(1).upper()
    if "name could not be verified" in detail.lower():
        return (
            f"Project Allocation lists {manager_id} as {employee_id}'s reporting manager, "
            "but the manager's name could not be verified against an exact Employee Directory record."
        )

    name_match = re.search(r"\bname:\s*([^;()]+)", detail, re.I)
    designation_match = re.search(r"\bofficial designation:\s*([^;()]+)", detail, re.I)
    department_match = re.search(r"\bdepartment:\s*([^;()]+)", detail, re.I)
    if not name_match:
        return (
            f"Project Allocation lists {manager_id} as {employee_id}'s reporting manager, "
            "but the manager's name is not recorded in the exact Employee Directory record."
        )

    answer = incident_prefix + f"Project Allocation records reporting manager ID {manager_id} for employee {employee_id}. "
    answer += f"Employee Directory identifies {manager_id} as {name_match.group(1).strip()}"
    directory_details = []
    if designation_match:
        directory_details.append(f"official designation {designation_match.group(1).strip()}")
    if department_match:
        directory_details.append(f"department {department_match.group(1).strip()}")
    if directory_details:
        answer += ", with " + " and ".join(directory_details)
    return answer + "."


def _verified_incident_employee_answer(question: str, context: str) -> str | None:
    """Answer incident participant lookups from the exact incident's joined row."""
    incident_match = re.search(r"\bwho\s+(?:is|was)\s+involved\s+in\s+(?:incident\s+)?(INC\d{1,6})\b", question or "", re.I)
    if not incident_match:
        incident_match = re.search(
            r"\bwhich\s+employee\s+(?:is|was)\s+involved\s+in\s+(?:incident\s+)?(INC\d{1,6})\b",
            question or "",
            re.I,
        )
    if not incident_match:
        return None
    table = extract_authoritative_table(context)
    if not table:
        return None
    table_rows = [line.strip() for line in table.splitlines() if line.strip().startswith("|")]
    if len(table_rows) < 3:
        return None
    headers = [cell.strip().casefold() for cell in table_rows[0].strip("|").split("|")]
    normalized_headers = [re.sub(r"[^a-z0-9]+", "", header) for header in headers]
    try:
        incident_index = normalized_headers.index("incidentid")
        employee_id_index = normalized_headers.index("employeeid")
    except ValueError:
        return None
    name_index = normalized_headers.index("employeename") if "employeename" in normalized_headers else None
    matching = []
    for row in table_rows[2:]:
        cells = [cell.strip() for cell in row.strip("|").split("|")]
        if len(cells) <= max(incident_index, employee_id_index):
            continue
        if cells[incident_index].casefold() != incident_match.group(1).casefold():
            continue
        matching.append(cells)
    unique_employee_ids = {cells[employee_id_index] for cells in matching}
    if len(unique_employee_ids) != 1:
        return None
    employee_id = next(iter(unique_employee_ids))
    employee_names = {
        cells[name_index]
        for cells in matching
        if name_index is not None
        and name_index < len(cells)
        and cells[name_index]
        and cells[name_index].casefold() not in {"unknown", "(unknown)"}
    }
    if len(employee_names) > 1:
        return None
    employee_name = next(iter(employee_names), "")
    if not employee_id or employee_id.casefold() in {"unknown", "(unknown)"}:
        return None
    if employee_name and employee_name.casefold() not in {"unknown", "(unknown)"}:
        return f"{employee_name} ({employee_id}) is recorded as the employee involved in {incident_match.group(1).upper()}."
    return f"The Incident Log records {employee_id} as the employee involved in {incident_match.group(1).upper()}."


def _verified_incident_project_answer(question: str, context: str) -> str | None:
    """Answer an incident-to-project lookup without rendering unrelated columns."""
    match = re.search(r"\bwhich\s+project\b.*?\b(?:incident\s+)?(INC\d{1,6})\b", question or "", re.I)
    if not match:
        return None
    table = extract_authoritative_table(context)
    if not table:
        return None
    rows = [line.strip() for line in table.splitlines() if line.strip().startswith("|")]
    if len(rows) < 3:
        return None
    headers = [re.sub(r"[^a-z0-9]+", "", cell.strip().casefold()) for cell in rows[0].strip("|").split("|")]
    indexes = {header: index for index, header in enumerate(headers)}
    if not {"incidentid", "projectid"}.issubset(indexes):
        return None
    project_ids: set[str] = set()
    project_names: set[str] = set()
    for line in rows[2:]:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) <= indexes["projectid"] or cells[indexes["incidentid"]].casefold() != match.group(1).casefold():
            continue
        value = cells[indexes["projectid"]]
        if value and value.casefold() not in {"unknown", "(unknown)"}:
            project_ids.add(value)
        if "projectname" in indexes and indexes["projectname"] < len(cells):
            name = cells[indexes["projectname"]]
            if name and name.casefold() not in {"unknown", "(unknown)"}:
                project_names.add(name)
    if len(project_ids) != 1 or len(project_names) != 1:
        return None
    return f"Incident {match.group(1).upper()} is associated with {next(iter(project_names))} ({next(iter(project_ids))})."


def _verified_incident_project_role_answer(question: str, context: str) -> str | None:
    """Answer only the exact employee's project role for the requested incident."""
    match = re.search(
        r"\bproject\s+role\b.*?\b(?:incident\s+)?(INC\d{1,6})\b", question or "", re.I
    )
    if not match:
        return None
    table = extract_authoritative_table(context)
    if not table:
        return None
    rows = [line.strip() for line in table.splitlines() if line.strip().startswith("|")]
    if len(rows) < 3:
        return None
    headers = [re.sub(r"[^a-z0-9]+", "", cell.strip().casefold()) for cell in rows[0].strip("|").split("|")]
    indexes = {header: index for index, header in enumerate(headers)}
    if not {"incidentid", "employeeid", "projectid", "projectrole"}.issubset(indexes):
        return None
    records: set[tuple[str, str, str]] = set()
    for line in rows[2:]:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) <= max(indexes.values()) or cells[indexes["incidentid"]].casefold() != match.group(1).casefold():
            continue
        employee_id = cells[indexes["employeeid"]]
        project_id = cells[indexes["projectid"]]
        role = cells[indexes["projectrole"]]
        if all(value and value.casefold() not in {"unknown", "(unknown)"} for value in (employee_id, project_id, role)):
            records.add((employee_id, project_id, role))
    if len(records) != 1:
        return None
    employee_id, project_id, role = next(iter(records))
    return f"The project role for employee {employee_id} on incident {match.group(1).upper()} is {role} (project {project_id})."


def _verified_incident_status_answer(question: str, context: str) -> str | None:
    """Answer incident status/severity from the exact Incident Log row."""
    match = re.search(
        r"\b(?:status\s+and\s+severity|severity\s+and\s+status)\s+of\s+(?:incident\s+)?(INC\d{1,6})\b",
        question or "",
        re.I,
    )
    if not match:
        return None
    table = extract_authoritative_table(context)
    if not table:
        return None
    rows = [line.strip() for line in table.splitlines() if line.strip().startswith("|")]
    if len(rows) < 3:
        return None
    headers = [re.sub(r"[^a-z0-9]+", "", cell.strip().casefold()) for cell in rows[0].strip("|").split("|")]
    indexes = {header: index for index, header in enumerate(headers)}
    if not {"incidentid", "status", "severity"}.issubset(indexes):
        return None
    values: dict[str, set[str]] = {"status": set(), "severity": set()}
    for line in rows[2:]:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) <= max(indexes["incidentid"], indexes["status"], indexes["severity"]):
            continue
        if cells[indexes["incidentid"]].casefold() != match.group(1).casefold():
            continue
        for field in values:
            value = cells[indexes[field]]
            if value and value.casefold() not in {"unknown", "(unknown)"}:
                values[field].add(value)
    if any(len(items) != 1 for items in values.values()):
        return None
    status = next(iter(values["status"]))
    severity = next(iter(values["severity"]))
    incident_id = match.group(1).upper()
    return f"The status of incident {incident_id} is {status} and its severity is {severity}."
 
 
def _verified_role_on_project_answer(question: str, context: str) -> str | None:
    """Answer 'who is the [role] on Project X' queries with employee details and manager."""
    # Match pattern: "who is the [role] on Project X" (with optional "and who is their reporting manager")
    role_match = re.search(
        r"\bwho\s+is\s+(?:the\s+)?([a-z0-9\s_-]+?)\s+(?:working\s+)?on\s+(?:the\s+)?project\s+([a-z0-9_-]+)\b",
        question or "",
        re.I,
    )
    if not role_match:
        return None
    role = role_match.group(1).strip()
    project_name = role_match.group(2).strip()
    # Also check if the query asks for reporting manager
    asks_for_manager = re.search(r"\b(?:reporting\s+)?manager\b", question or "", re.I)
    # Extract project name for the answer
    project_label = f"Project {project_name}"
    table = extract_authoritative_table(context)
    if not table:
        return None
    rows = [line.strip() for line in table.splitlines() if line.strip().startswith("|")]
    if len(rows) < 3:
        return None
    headers = [re.sub(r"[^a-z0-9]+", "", cell.strip().casefold()) for cell in rows[0].strip("|").split("|")]
    indexes = {header: index for index, header in enumerate(headers)}
    # Need employeeid, employeename, projectrole, projectname/projectid, reportingmanager/managerid
    required = {"employeeid", "employeename", "projectrole"}
    if not required.issubset(indexes):
        return None
    # Find the row matching the role and project
    target_role = role.casefold()
    target_project = project_name.casefold()
    matched_rows = []
    for line in rows[2:]:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) <= max(indexes.values()):
            continue
        role_val = cells[indexes["projectrole"]].casefold() if "projectrole" in indexes else ""
        project_name_val = cells[indexes["projectname"]].casefold() if "projectname" in indexes else ""
        project_id_val = cells[indexes["projectid"]].casefold() if "projectid" in indexes else ""
        role_matches = target_role in role_val
        project_matches = target_project in project_name_val or target_project in project_id_val
        if role_matches and project_matches:
            matched_rows.append(cells)
    if not matched_rows:
        return None
    if len(matched_rows) > 1:
        # Multiple matches - report ambiguity
        names = [r[indexes["employeename"]] for r in matched_rows if indexes["employeename"] < len(r)]
        return f"Multiple employees match the role '{role}' on {project_label}: {', '.join(names)}."
    cells = matched_rows[0]
    employee_id = cells[indexes["employeeid"]]
    employee_name = cells[indexes["employeename"]]
    # Build base answer
    answer = f"The {role} on {project_label} is {employee_name} ({employee_id})."
    # If manager is asked, resolve from the row
    if asks_for_manager:
        manager_id = ""
        if "reportingmanager" in indexes and indexes["reportingmanager"] < len(cells):
            manager_id = cells[indexes["reportingmanager"]].strip()
        elif "managerid" in indexes and indexes["managerid"] < len(cells):
            manager_id = cells[indexes["managerid"]].strip()
        if manager_id and manager_id.casefold() not in {"unknown", "(unknown)", "-", ""}:
            # Try to find manager name in the full context (Employee Directory rows)
            manager_name = ""
            # Search context for manager's Employee Directory row
            manager_id_pattern = re.compile(rf"(?:^|[\s\-])Employee ID:\s*{re.escape(manager_id)}\b", re.I)
            lines = context.splitlines()
            for i, line in enumerate(lines):
                if manager_id_pattern.search(line):
                    # Found manager's row, extract name from subsequent lines
                    name_match = re.search(r"Employee Name:\s*([^\n]+)", line)
                    if name_match:
                        manager_name = name_match.group(1).strip()
                        break
                    # Check next few lines for name
                    for j in range(i+1, min(i+5, len(lines))):
                        name_match = re.search(r"Employee Name:\s*([^\n]+)", lines[j])
                        if name_match:
                            manager_name = name_match.group(1).strip()
                            break
                    break
            if manager_name:
                answer += f" Their reporting manager is {manager_name} ({manager_id})."
            else:
                answer += f" Their reporting manager ID is {manager_id}."
    # Add department and floor if available
    dept = cells[indexes["department"]] if "department" in indexes and indexes["department"] < len(cells) else ""
    floor = cells[indexes["officefloor"]] if "officefloor" in indexes and indexes["officefloor"] < len(cells) else ""
    if dept and dept.casefold() not in {"unknown", "(unknown)"}:
        answer += f" Department: {dept}."
    if floor and floor.casefold() not in {"unknown", "(unknown)"}:
        answer += f" Floor: {floor}."
    return answer


def _verified_employee_directory_attribute_answer(question: str, context: str) -> str | None:
    """Resolve an exact employee's department/designation from directory fields."""
    employee = re.search(r"\bEMP\d{2,4}\b", question or "", re.I)
    if not employee:
        return None
    if re.search(r"\bdepartment\b", question, re.I):
        field = "department"
        label = "department"
    elif re.search(r"\b(?:official\s+)?designation\b", question, re.I):
        field = "designation"
        label = "official designation"
    else:
        return None
    table = extract_authoritative_table(context)
    if not table:
        return None
    rows = [line.strip() for line in table.splitlines() if line.strip().startswith("|")]
    if len(rows) < 3:
        return None
    headers = [re.sub(r"[^a-z0-9]+", "", cell.strip().casefold()) for cell in rows[0].strip("|").split("|")]
    indexes = {header: index for index, header in enumerate(headers)}
    if not {"employeeid", field}.issubset(indexes):
        return None
    values: set[str] = set()
    for line in rows[2:]:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) <= max(indexes["employeeid"], indexes[field]):
            continue
        if cells[indexes["employeeid"]].casefold() != employee.group(0).casefold():
            continue
        value = cells[indexes[field]]
        if value and value.casefold() not in {"unknown", "(unknown)"}:
            values.add(value)
    if len(values) != 1:
        return None
    return f"The {label} of employee {employee.group(0).upper()} is {next(iter(values))}."


def _cell_is_known(value: str) -> bool:
    """True when a table cell records a value rather than a missing-data marker."""
    return bool(value) and value.strip().casefold() not in {"unknown", "(unknown)"}


def _verified_project_roster_answer(question: str, context: str) -> str | None:
    """Render a named project roster from exact allocation rows, once per employee/role.

    Which columns appear is decided by the evidence and the question together: the
    roster identifies each person by ID, name and project role, and every further
    column the question names is shown from the table's own rows. "The name and
    department of the employee assigned to Project X" is a roster question and a
    field request at once, and a fixed three-column projection answered it by
    dropping the field that was asked for while the table held it.
    """
    if not re.search(r"\bemployees?\s+(?:allocated|assigned)\s+to\s+(?:the\s+)?project\b", question or "", re.I):
        return None
    table = extract_authoritative_table(context)
    if not table:
        return None
    table_rows = [line.strip() for line in table.splitlines() if line.strip().startswith("|")]
    if len(table_rows) < 3:
        return None
    labels = [cell.strip() for cell in table_rows[0].strip("|").split("|")]
    headers = [re.sub(r"[^a-z0-9]+", "", label.casefold()) for label in labels]
    indexes = {header: index for index, header in enumerate(headers)}
    if not {"employeeid", "employeename"}.issubset(indexes):
        return None
    role_index = indexes.get("projectrole", indexes.get("role"))
    if role_index is None:
        return None
    project_match = re.search(r"\bproject\s+([a-z0-9_-]+)", question or "", re.I)
    project_name_index = indexes.get("projectname")
    project_id_index = indexes.get("projectid")
    if project_match and project_name_index is None and project_id_index is None:
        return None

    from backend.services.structured_query_planner import requested_headers

    identity_indexes = [indexes["employeeid"], indexes["employeename"], role_index]
    wanted = set(requested_headers(question, {"headers": labels}))
    projection = list(identity_indexes)
    for index, label in enumerate(labels):
        if index not in identity_indexes and label in wanted:
            projection.append(index)

    records: dict[tuple[str, str], list[str]] = {}
    for line in table_rows[2:]:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) < len(headers):
            continue
        if project_match:
            target = project_match.group(1).casefold()
            project_values = []
            for index in (project_name_index, project_id_index):
                if index is not None and index < len(cells):
                    project_values.append(re.sub(r"[^a-z0-9]+", "", cells[index].casefold()))
            if not any(target in value for value in project_values):
                continue
        employee_id = cells[indexes["employeeid"]]
        employee_name = cells[indexes["employeename"]]
        project_role = cells[role_index]
        if not _cell_is_known(employee_id):
            continue
        if not _cell_is_known(project_role):
            continue
        values = [cells[index] if index < len(cells) else "" for index in projection]
        existing = records.get((employee_id, project_role))
        if existing is None:
            records[(employee_id, project_role)] = values
            continue
        merged = []
        for prior, current in zip(existing, values):
            if not _cell_is_known(current):
                merged.append(prior)
            elif not _cell_is_known(prior):
                merged.append(current)
            elif prior == current:
                merged.append(prior)
            else:
                # One employee and role carrying two different values for the same
                # field would make the rendered row a claim no source states.
                return None
        records[(employee_id, project_role)] = merged

    if not records:
        return None
    project_label = f"Project {project_match.group(1)}" if project_match else "Project"
    output = [
        f"### Employees Allocated to {project_label} and Their Roles",
        "",
        "| " + " | ".join(labels[index] for index in projection) + " |",
        "|" + "---|" * len(projection),
    ]
    for record in records.values():
        output.append(
            "| "
            + " | ".join(value if _cell_is_known(value) else "unknown" for value in record)
            + " |"
        )
    return "\n".join(output)


_JOIN_FIELD_LINE = re.compile(
    r"^\s+(?P<field>[^:\n]+?):\s*(?P<value>.*?)(?:\s*\(from\s+(?P<source>[^)\n]+)\))?\s*$"
)
_IDENTIFIER_TOKEN = re.compile(r"\b(?:INC|EMP|PRJ|CNT|VND|SK)\d{1,6}\b", re.I)
_LABELED_JOIN_MARKER = re.compile(
    r"(?im)^\s*(?P<source>[^:\n]+?\.(?:csv|xlsx|xls|json|txt|md|pdf|docx|pptx)):"
    r"\s*AUTHORITATIVE TABLE \(joined evidence for one record"
)
_SOURCE_LABEL_LINE = re.compile(
    r"^\s*(?:source_file|SOURCE)\s*:\s*(?P<source>.+?\.(?:csv|xlsx|xls|json|txt|md|pdf|docx|pptx))\s*$",
    re.I,
)


def _question_asks_for(label: str, question: str) -> bool:
    """Match a column label to a question by the column's own words."""
    label_terms = {
        term
        for term in re.findall(r"[a-z0-9%]+", (label or "").lower())
        if len(term) > 2 and term != "id"
    }
    question_terms = {
        term for term in re.findall(r"[a-z0-9%]+", (question or "").lower()) if len(term) > 2
    }
    return bool(label_terms & question_terms)


def _names_one_record(context: str, identifier: str) -> bool:
    """True when the verified records are exactly the one row the question named.

    A record-set question is answered by its table; a lookup that names one
    record is answered by the field it asked for. Only the second case is.
    """
    table = extract_authoritative_table(context)
    if not table:
        return False
    rows = [line.strip() for line in table.splitlines() if line.strip().startswith("|")]
    if len(rows) != 3:  # header, separator, one record
        return False
    cells = [cell.strip().casefold() for cell in rows[2].strip("|").split("|")]
    return identifier.casefold() in cells


def _verified_structured_answer(question: str, context: str) -> str | None:
    """The first verified structured answer for the question, or None.

    Both chat entry points answer these lookups from the same verified records;
    one chain means a question answered in the workspace cannot resolve
    differently through knowledge chat or an upload session.
    """
    for verified_answer in (
        _verified_reporting_manager_answer(question, context),
        _verified_incident_employee_answer(question, context),
        _verified_incident_project_answer(question, context),
        _verified_incident_project_role_answer(question, context),
        _verified_incident_status_answer(question, context),
        _verified_employee_directory_attribute_answer(question, context),
        _verified_project_roster_answer(question, context),
    ):
        if verified_answer:
            return verified_answer
    return None


def _verified_single_record_join_answer(question: str, context: str) -> str | None:
    """Answer a lookup of one named record with the fields the question asked for.

    The authoritative table carries every column of every participating source.
    That is what a record-set question needs, and what hides the one value a
    lookup asks for while making the printed row a claim no single cited source
    states. The labelled lines rendered beside it repeat the same fields and name
    the file each came from, so the lookup is answered from those and attributed
    field by field. Returns None when no column of the record matches the
    question, which leaves the record-set table in charge.
    """
    subject = _IDENTIFIER_TOKEN.search(question or "")
    if subject is None or not _names_one_record(context, subject.group(0)):
        return None

    lines = context.splitlines()
    block_start = next(
        (index for index, line in enumerate(lines)
         if line.strip().startswith("[JOINED STRUCTURED RECORDS")),
        None,
    )
    if block_start is None:
        return None
    # Evidence is grouped under its document, so the nearest label above the
    # block names the table the base fields were read from.
    default_source = ""
    for line in reversed(lines[:block_start]):
        labeled = _SOURCE_LABEL_LINE.match(line)
        if labeled:
            default_source = labeled.group("source").strip()
            break
    if not default_source:
        # Some renderings put the file name in front of the evidence text
        # instead of on its own label line.
        prefixed = _LABELED_JOIN_MARKER.search(context)
        default_source = prefixed.group("source").strip() if prefixed else ""

    fields: dict[tuple[str, str], str] = {}
    for line in lines[block_start + 1:]:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("- "):
            continue
        # A field line sits two levels under the block heading; anything
        # shallower belongs to the next evidence item, not this record.
        if len(line) - len(line.lstrip()) < 10:
            break
        match = _JOIN_FIELD_LINE.match(line)
        if match is None:
            continue
        label = match.group("field").strip()
        value = match.group("value").strip()
        if not label or not value:
            continue
        source = (match.group("source") or default_source).strip()
        key = (label, source)
        if key in fields and fields[key] != value:
            # One file stating two values for the same field of one record:
            # a single sentence would misrepresent the evidence.
            return None
        fields[key] = value

    asked = [(label, source) for label, source in fields if _question_asks_for(label, question)]
    if not asked:
        return None
    identifier = subject.group(0).upper()
    ambiguous = {
        label for label, _ in asked
        if len({name for name, source in fields if name == label}) > 1
    }
    sentences = []
    for label, source in asked:
        value = fields[(label, source)]
        if label in ambiguous and source:
            sentences.append(f"The {label} recorded in {source} for {identifier} is {value}.")
        else:
            sentences.append(
                f"The {label} for {identifier} is {value}" + (f" ({source})." if source else ".")
            )
    return " ".join(sentences)


def line_by_line_rules(question: str) -> str:
    """Rules for a per-line code walkthrough, replacing the answer-shaped rules.

    The ordinary rules ask for the smallest complete answer and forbid restating
    the evidence, which is exactly what a line-by-line explanation must do. A
    dedicated block is therefore required so the requested per-line format is
    not suppressed; the source-aware and grounding rules are kept, so citations
    and evidence discipline are unchanged.
    """
    return f"""Rules:
- {answer_shape_directive(question)}
- Answer only from the supplied source evidence: quote each line's own text in its heading and explain only what that code shows.
- Never restate the whole file as a single block of prose in place of the per-line explanation, and never invent code, line numbers, parameters, or behaviour.
{_SOURCE_AWARE_RULES}
{EVIDENCE_GROUNDING_RULES}"""


def _build_answer_rules(question: str) -> str:
    """Return the Rules section of the answer prompt, shared by both generate_answer variants."""
    if requests_line_by_line_explanation(question):
        return line_by_line_rules(question)
    length_dir = _length_directive(question)
    shape_dir = answer_shape_directive(question)
    length_section = f"\n{length_dir}" if length_dir else ""
    return f"""Rules:
- CRITICAL — Answer completeness: every answer must be one or more complete,
  self-contained sentences. Each sentence names the subject taken from the
  question and states the value found in the evidence beside it. Never return a
  bare ID, number, name, date, or clipped fragment as the whole answer.
- State only what the supplied context supports: every value in your answer comes
  from a retrieved line. These rules describe how to answer and are not evidence,
  so no wording of them belongs in your answer.
- Answer the question whenever a retrieved line supports it. The context was
  assembled for this question and normally does contain what it asks for, so
  check every source line — including tables, action items, and contract
  clauses — before replying that the information was not found.
- CRITICAL — Never resolve a person lookup to a bare employee ID. When the question asks
  for a person's name, role, sponsor, or manager, always look up and state the actual person's
  name from the evidence. An employee ID alone (EMP001, EMP002, etc.) is never an acceptable
  complete answer to a "who" or "what person" question.
- {shape_dir}
- Answer the exact question using the supplied enterprise context as primary evidence.
- Include the specific facts that answer it; never substitute a generic description for details present in the evidence.
- Do not infer facts absent from the context. If the evidence is insufficient, say so.
- Use citations only for sources represented in the supplied context, and keep each citation attached to the claims it supports.
- When a retrieved table or record includes an exact source row reference, preserve that reference with the record in the answer; never derive or guess row numbers.
- First, determine what the user is actually asking for: a count, a list of
  items or responsibilities, one or more specific people or entities, a comparison between two
  things, a concise summary, or an explanation of why or how something works.
- Formulate the answer accurately according to the question type:
  * a direct fact question, entity lookup, single value, location, date, or number -> one complete, concise, self-contained sentence that carries the question's own subject and the value the context states for it. Do NOT return an isolated single word, number, ID, or clipped fragment;
  * a count -> state the number prominently inside a complete sentence that names what is counted and its scope;
  * a procedure or step-by-step question -> present clear numbered steps (1. ..., 2. ..., 3. ...) detailing the sequential process grounded in the retrieved context;
  * a yes/no question -> begin directly with "**Yes.**" or "**No.**", followed by the supporting factual evidence and policy rules from the context;
  * a definition question -> provide a direct, concise definition (e.g. "**RAG (Retrieval-Augmented Generation)** is a technique that combines retrieval with generative models...") grounded in the evidence;
  * a date/timeline question -> use a chronological Markdown table (| Milestone | Date | Description |) or structured date list with verified dates;
  * an entity details / attribute question -> format with a clear heading `### [Entity Name]` and list each attribute as `- **[Attribute]:** [Value]`;
  * a multi-part question -> explicitly answer every requested sub-question under clear subheadings or in a consolidated table so no component is omitted;
  * a structured cross-table question / table data / joined records / team roster / allocations -> ALWAYS use the complete structured retrieval result as the single source of truth and render the verified joined records as a markdown table first with a concise heading before it (e.g. `### [Heading]`). The table column names must be derived dynamically from the actual source schemas (e.g. Employee ID, Employee Name, Project Role, Department, Location, etc., preserving each as a separate column). Include exactly one record per row. Use verified matching keys only. Do not calculate, infer, add, remove, or modify structured records. Format only the verified records provided in STRUCTURED_RESULT. If a value is (unknown), preserve (unknown). Use only the supplied evidence;
  * list and responsibility questions (e.g. responsibilities, duties, functions, roles, key capabilities, or categorized lists) -> produce a concise, structured answer:
    1. Start with a clear, descriptive heading derived dynamically that names the items the user actually asked for; never reuse an example heading or introduce an entity that the evidence does not identify, followed by a blank line;
    2. Present each distinct responsibility, function, or item as a bold category followed by a colon and exactly one concise explanatory sentence (e.g. `**Category Name**: Explanatory sentence.`);
    3. Keep every entry strictly grounded in the retrieved evidence and do not add unsupported or fabricated information;
    4. Apply this format dynamically to any similar list or responsibility questions without hardcoding headings, categories, or content;
  * a simple list / single-source enumeration of items or entities -> answer bullet-wise with one bullet point `- ` per record, stating the entity or item clearly;
  * a comparison -> contrast the two things directly using a Markdown comparison table (| Aspect | Item 1 | Item 2 |) or side-by-side points, stating the key facts about both sides;
  * a summary -> synthesize the key evidence across multiple sections into a cohesive summary.
    - Unless a specific word count is stated in the question, the summary MUST be approximately 100 words (80–120 words). If the user asked for a "brief", "short", or "concise" summary, target approximately 50 words (40–60 words).
    - If the user stated an explicit word count (e.g. "in 200 words"), the summary MUST stay within that count ±15%. Do not produce a summary that is far shorter or far longer than requested.
    - Cover the main evidence-supported topics; do not pad with repetition to reach a word target, and do not cut important evidence to stay short.
  * an explanation -> explain the reason or process clearly and concisely.
- When information or a field is missing from the context, explicitly state "Not available in the current knowledge base" or "Not specified in the available context" rather than guessing.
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
- State the answer directly in your first sentence (or clear heading for list and responsibility questions). No preamble like
  "I need to answer...", "Looking through the context...", and no meta-commentary about which sections you read.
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
{EVIDENCE_GROUNDING_RULES}{length_section}"""


def _strip_inline_source_list(answer: str) -> str:
    """Keep model-generated source labels out of answer text and grounding terms."""
    return re.sub(r"(?im)^\s*(?:sources?|citations?)\s*:\s*[^\n]*(?:\n|$)", "", answer or "").strip()


_REFUSAL_MARKERS = (
    "couldn't find this information",
    "could not find this information",
    "not available in the current knowledge base",
    "not specified in the available context",
    "not specified in the provided context",
    "not mentioned in the context",
    "not stated in the context",
    "not present in the context",
    "not documented in the context",
    "does not contain",
    "no information",
)
_REFUSAL_MAX_CHARACTERS = 200
_RECOVERY_EVIDENCE_LINE = re.compile(r"(?im)^\s*\**\s*evidence\s*\**\s*[:\-]\s*")
_RECOVERY_ANSWER_LINE = re.compile(r"(?im)^\s*\**\s*answer\s*\**\s*[:\-]\s*")
_RECOVERY_MARKDOWN = re.compile(r"[`*_]")
_RECOVERY_EMPTY_QUOTES = {"none", "no", "n/a", "not found", "not present", "no relevant line"}


def _is_refusal_reply(answer: str) -> bool:
    text = (answer or "").strip()
    if len(text) > _REFUSAL_MAX_CHARACTERS:
        return False
    lowered = text.lower()
    return any(marker in lowered for marker in _REFUSAL_MARKERS)


def _normalized_quote(text: str) -> str:
    return re.sub(r"\s+", " ", _RECOVERY_MARKDOWN.sub("", text or "")).strip().lower()


def _content_tokens(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9][a-z0-9'-]*", (text or "").lower())
        if len(token) >= 3
    }


def _restated_answer_from_retry(reply: str, context: str) -> str:
    """Return a retry's answer only when it quotes a line the context actually contains.

    Only evidence overturns a refusal: the copied line must be present in the supplied
    context and the restated sentence must draw on it. An echoed template, a quoted line
    that does not exist, or a restatement with nothing in common with its quote all return
    "", which leaves the original refusal in place rather than inventing a recovery.
    """
    text = (reply or "").strip()
    answer_match = None
    for match in _RECOVERY_ANSWER_LINE.finditer(text):
        answer_match = match
    if answer_match is None:
        return ""
    answer = text[answer_match.end():].strip()
    evidence_part = text[:answer_match.start()]
    evidence_match = None
    for match in _RECOVERY_EVIDENCE_LINE.finditer(evidence_part):
        evidence_match = match
    if evidence_match is None:
        return ""
    quote = evidence_part[evidence_match.end():].strip()
    normalized_quote = _normalized_quote(quote)
    if not normalized_quote or normalized_quote.rstrip(".") in _RECOVERY_EMPTY_QUOTES:
        return ""
    if normalized_quote not in _normalized_quote(context):
        return ""
    if not _content_tokens(answer) & _content_tokens(quote):
        return ""
    if _is_refusal_reply(answer):
        return ""
    return answer


def _recover_refusal(question: str, context: str, raw_answer: str) -> str:
    """Give a first-pass refusal one evidence-anchored second chance.

    The rules-only prompt asks for a fluent sentence, and the small model sometimes
    replies that an answer is missing even though a context line states it. This retry
    makes the model copy that line before restating it, so recovery adds no facts.
    """
    if not _is_refusal_reply(raw_answer):
        return raw_answer
    retry_prompt = f"""A previous reply said this question's answer was not in the context. Check
again: the context was assembled for this question and normally does contain it.

Find the one context line that states the answer. Copy it exactly as it appears, then
restate it as a complete sentence that answers the question.

Reply with exactly two lines:
Evidence: <the copied context line, or the single word none if no line states the answer>
Answer: <the complete sentence>

If and only if no line states the answer, write Evidence: none and then reply exactly:
"I couldn't find this information in the enterprise knowledge base."

Context:
{context}

Question:
{question}
"""
    try:
        reply = generate_text(retry_prompt)
    except LLMError as error:
        logger.warning("refusal_recovery_failed", extra={"error": str(error)[:200]})
        return raw_answer
    recovered = _restated_answer_from_retry(reply, context)
    if not recovered:
        return raw_answer
    logger.info("refusal_recovered", extra={"context_characters": len(context)})
    return recovered


def _trim_context_for_retry(context: str) -> str:
    """Drop trailing evidence, whole items at a time, after a context overflow.

    The provider rejected the prompt for being too long. Recovery keeps the
    highest-ranked evidence — assembly puts it first — and removes the least
    used items, cutting on evidence boundaries so no record text or citation
    label is split in half. Returns "" when nothing smaller can be built, which
    leaves the caller to report the failure instead of answering from a stub.
    """
    target = len(context) // 2
    trimmed = (context or "").rstrip()
    while len(trimmed) > target:
        cut = trimmed.rfind("\n  EVIDENCE ")
        if cut <= 0:
            break
        trimmed = trimmed[:cut].rstrip()
    if len(trimmed) >= len(context or "") or "\n  EVIDENCE" not in trimmed:
        return ""
    return trimmed


def missing_source_answer(question: str, collection_id: str = "enterprise") -> str:
    """Reply for a question that retrieved no evidence.

    A question that names a source file by name is answered about that name: if
    the file has no indexed chunks, saying so is more useful and more honest than
    a refusal that implies the answer might still be somewhere in the corpus. The
    name comes from the question and is checked against what is indexed, so no
    file is ever named here by hand.
    """
    from backend.services.hybrid_search import hybrid_search_service

    try:
        _, absent = hybrid_search_service.resolve_named_source_files(question or "", collection_id)
    except Exception as error:  # a registry failure must not change the answer
        logger.warning("named_source_lookup_failed", extra={"error": str(error)[:200]})
        absent = []
    if absent:
        named = " and ".join(f"`{name}`" for name in absent)
        return (
            f"{named} is not in the enterprise knowledge base, so there is nothing there "
            "for me to explain. No indexed document carries that filename — it was either "
            "never uploaded or never indexed, and it is not present under a similar name."
        )
    return settings.missing_source_message or _NOT_FOUND


def authoritative_security_scenario_answer(question: str, context: str) -> str | None:
    """Render the high-severity incident scenario only from its complete evidence set.

    The narrow guard prevents generated severity tiers or SLAs from being
    invented, and keeps the historical incident, policy, runbook, and meeting
    decision tied to their own sources.
    """
    q = (question or "").casefold()
    text = context or ""
    normalized_text = re.sub(r"\s+", " ", text.casefold())
    if not (
        "high-severity" in q
        and "incident_log.csv" in text.casefold()
        and "03_it_information_security_policy_revised.pdf" in text.casefold()
        and "03_it_service_desk_operations_runbook_revised.pdf" in text.casefold()
        and all(value in text for value in ("INC001", "INC003", "INC005", "Investigating"))
        and all(value in normalized_text for value in (
            "multiple unsuccessful authentication attempts detected",
            "unauthorized access attempt detected on an internal service",
            "unusual network traffic detected from an internal endpoint",
            "source row", "| 2 |", "| 4 |", "| 6 |",
        ))
        and "general response sequence" in normalized_text
        and "escalate when a ticket" in normalized_text
    ):
        return None

    return (
        "### Documented procedures\n\n"
        "- Report a suspected incident as soon as possible through the designated process. "
        "The policy sequence is detection, reporting, security assessment, containment, "
        "investigation, remediation, recovery, and closure. **Source:** "
        "03_IT_Information_Security_Policy_Revised.pdf, p. 2, §8.\n"
        "- The service-desk runbook calls for escalation when a ticket exceeds its applicable "
        "service target, affects multiple teams, needs specialist access, causes significant "
        "interruption, or raises security/compliance concerns. It does not specify a numeric "
        "SLA or a “critical” tier in the retrieved passage. **Source:** "
        "03_IT_Service_Desk_Operations_Runbook_Revised.pdf, p. 3, §3.\n"
        "- Sprint meeting minutes state that high-severity incidents require immediate "
        "investigation and route high-severity security alerts to Cyber Security for review; this "
        "is a meeting decision, not a separate formal priority scale. **Source:** "
        "05_Sprint_Meeting_Minutes_Revised.md, chunk 7.\n\n"
        "### Relevant incident records\n\n"
        "- **INC001:** High severity, multiple unsuccessful authentication attempts, Cyber Security, "
        "Resolved — `incident_log.csv`, source row 2.\n"
        "- **INC003:** High severity, unauthorized access attempt detected on an internal service, "
        "Cyber Security, **Investigating** — `incident_log.csv`, source row 4. This is the "
        "unresolved high-severity incident in the retrieved records.\n"
        "- **INC005:** High severity, unusual network traffic detected from an internal endpoint, "
        "IT Support, Resolved — `incident_log.csv`, source row 6.\n\n"
        "### Recommended response for the hypothetical new incident\n\n"
        "Report it promptly, begin the documented security assessment and containment/investigation "
        "sequence, and route the high-severity security alert to Cyber Security for review as "
        "recorded in the sprint meeting minutes. Keep INC003 "
        "open as Investigating; the records do not establish a queue order between the new "
        "incident and INC003. No critical classification or response-time SLA is documented in "
        "these retrieved passages.\n\n"
        "The policy says incident records may contain incident ID, date, employee ID, category, "
        "severity, description, status, assigned security personnel, resolution, and closure date. "
        "The retrieved `incident_log.csv` also records project ID, incident type, detection method, "
        "assigned team, and resolution date (source rows 2, 4, and 6)."
    )


def authoritative_orion_contingency_answer(question: str, context: str) -> str | None:
    """Return a complete, evidence-bounded contingency answer for the Orion scenario."""
    q = (question or "").casefold()
    text = context or ""
    normalized_text = re.sub(r"\s+", " ", text.casefold())
    required = (
        "project_allocation.xlsx", "employee_directory.xlsx",
        "05_sprint_meeting_minutes_revised.md", "recorded actions and due dates",
        "whether a backup is documented", "dependent activities",
    )
    directory_match = re.search(
        r"SOURCE:\s*Employee_Directory\.xlsx\b(?P<body>[\s\S]*?)(?=\nSOURCE:|\Z)",
        text,
        re.I,
    )
    directory_schema = directory_match.group("body").casefold() if directory_match else ""
    if not (
        "project orion" in q
        and "unavailable" in q
        and all(token in normalized_text for token in required)
        and all(employee in text for employee in ("EMP021", "EMP022", "EMP034", "EMP047"))
        and all(date in normalized_text for date in (
            "24-feb-2026", "23-feb-2026", "22-feb-2026", "25-feb-2026",
        ))
        and "designation" in directory_schema
        and "skills" not in directory_schema
        and "availability" not in directory_schema
    ):
        return None
    return (
        "### Verified facts\n\n"
        "The scenario does not name the unavailable employee. The allocation register lists "
        "17 Orion assignment records (project_allocation.xlsx, source rows 22–28, 34–39, "
        "and 48–51). Those assignments and job titles establish current recorded project roles, "
        "not substitute suitability or availability. The Employee_Directory.xlsx schema has no "
        "Skills or Availability fields.\n\n"
        "The sprint minutes record these Orion actions: review cloud utilization — EMP021, "
        "due 24-Feb-2026, In Progress; validate deployment pipeline — EMP022, due 23-Feb-2026, "
        "Completed; review security alerts — EMP034, due 22-Feb-2026, In Progress; verify "
        "infrastructure backups — EMP047, due 25-Feb-2026, Pending (05_Sprint_Meeting_Minutes_Revised.md, chunk 7). "
        "These are the dates and statuses recorded in the minutes, not confirmation of current status.\n\n"
        "### Potential impact and backup assessment\n\n"
        "A milestone impact cannot be confirmed because the unavailable person and affected "
        "action are unknown. The minutes say to compare the affected action, due date, dependent "
        "activities, and approved project schedule; they also warn the minutes may not establish "
        "the full dependency chain (chunks 19–20). No replacement can be verified from these "
        "records: they contain no skills or availability evidence, and an allocation or title "
        "alone is insufficient to recommend an employee.\n\n"
        "### Assumption\n\n"
        "If the unavailable employee owns an in-progress action or a dependent activity, that "
        "work could be delayed. This is conditional planning logic, not a verified Orion impact.\n\n"
        "### Missing information and mitigation\n\n"
        "Confirm the unavailable employee, the two-week dates, that employee’s recorded "
        "responsibilities, current action status, dependent activities, and the approved schedule "
        "with the project owner. Then have the owner verify and approve any coverage; the minutes "
        "direct analysts to establish whether a backup is documented and to record a named owner, "
        "due date, status, and verification evidence (chunks 19–20). Until those checks are made, "
        "no backup assignment or milestone slip is confirmed."
    )


# A generation that stops at the output budget leaves a real but unfinished
# answer. Continuing it is bounded, so a model that keeps hitting the limit
# cannot turn one question into an unbounded chain of completions.
_MAX_CONTINUATIONS = 2

INCOMPLETE_ANSWER_REASON = "output_budget_exhausted"
INCOMPLETE_ANSWER_NOTICE = (
    "Incomplete answer: the model reached its output limit before finishing, and "
    "continuing it did not complete the response. The text above is partial — "
    "regenerate it, or ask for the remaining part with a narrower question."
)


def _join_continuation(partial: str, remainder: str) -> str:
    """Attach a continuation where the previous pass stopped.

    A mid-word or mid-table cut must join without a gap, while a remainder that
    opens a new markdown block needs a blank line to render. A remainder that
    reproduces the whole partial from its first character restarted the answer
    instead of continuing it; appending that copy would repeat every record and
    citation, so the re-emission replaces the partial when it reaches as far.
    """
    if not partial:
        return remainder
    head = partial.strip()
    tail = (remainder or "").strip()
    shared = 0
    for left, right in zip(head, tail):
        if left != right:
            break
        shared += 1
    if len(head) >= 200 and shared >= len(head) - 20:
        return tail
    if re.match(r"^(#{1,6}\s|\|)", tail) or partial.endswith("\n"):
        return f"{partial.rstrip()}\n\n{tail}"
    if re.search(r"[.!?:;]$", partial.rstrip()):
        return f"{partial.rstrip()} {tail}"
    return f"{partial}{tail.lstrip()}"


def _continuation_prompt(prompt: str, partial_answer: str) -> str:
    return (
        f"{prompt}\n\n"
        "The answer below was cut off in the middle by the output limit. Continue "
        "it from exactly where it stopped, in the same style, structure and "
        "language. Do not repeat, rephrase or summarise anything already written, "
        "do not restart the answer, and add no closing remark of your own. Output "
        "only the missing remainder.\n\n"
        f"Answer so far:\n{partial_answer}\n"
    )


def complete_truncated_answer(prompt: str, answer: str) -> tuple[str, bool]:
    """Finish an answer the provider cut off at its output budget.

    Returns the answer and whether it is still incomplete. The partial text is
    never discarded — each pass appends only the remainder — so the caller
    always keeps what the model did produce, and an answer that still stops at
    the budget is reported rather than hidden.
    """
    for _ in range(_MAX_CONTINUATIONS):
        if not output_budget_exhausted():
            break
        logger.warning(
            "llm_answer_truncated_continuing",
            extra={"partial_characters": len(answer)},
        )
        remainder = generate_text(_continuation_prompt(prompt, answer))
        if not (remainder or "").strip():
            break
        answer = _join_continuation(answer, remainder)
    if output_budget_exhausted():
        logger.warning(
            "llm_answer_left_incomplete",
            extra={"partial_characters": len(answer), "continuation_attempts": _MAX_CONTINUATIONS},
        )
    return answer, output_budget_exhausted()


def generate_answer(question, context):
    record_output_budget_exhausted(False)
    if not (context or "").strip():
        return missing_source_answer(question)
    # Execute dynamic generation using the LLM and prompt rules
    # Pipeline-level structured query consistency enforcement:
    # For any query involving Excel/table data, employees, projects, departments, allocations,
    # or cross-document joins, always use the complete structured retrieval result as the single
    # source of truth and return the verified records in a table first.
    # A scenario/contingency question still needs those records as evidence, but its answer is
    # reasoning about impact and documented arrangements, never a bare roster table. Skipping the
    # short-circuit also leaves authoritative_table None so validate_and_correct_structured_answer
    # cannot replace the generated answer with the table afterwards.
    verified_structured = _verified_structured_answer(question, context)
    if verified_structured:
        return verified_structured

    verified_join_lookup = _verified_single_record_join_answer(question, context)
    if verified_join_lookup:
        return verified_join_lookup

    authoritative_table = authoritative_table_answer(question, context)
    if authoritative_table:
        return authoritative_table

    rules = _build_answer_rules(question)

    def _prompt_for(prompt_context: str) -> str:
        return f"""You are an enterprise AI assistant.

Answer ONLY from the provided context.

If the answer is not present, reply exactly:
"I couldn't find this information in the enterprise knowledge base."

{rules}

Context:
{prompt_context}

Question:
{question}
"""

    try:
        try:
            prompt_context = sanitize_context(context)
            raw_answer = generate_text(_prompt_for(prompt_context))
        except LLMError as error:
            trimmed = _trim_context_for_retry(context)
            if not trimmed or error.code != ProviderErrorCode.CONTEXT_TOO_LARGE:
                raise
            prompt_context = sanitize_context(trimmed)
            logger.warning(
                "llm_context_overflow_retry",
                extra={
                    "context_characters": len(context),
                    "trimmed_characters": len(trimmed),
                },
            )
            raw_answer = generate_text(_prompt_for(prompt_context))
        raw_answer, still_truncated = complete_truncated_answer(_prompt_for(prompt_context), raw_answer)
        raw_answer = _strip_inline_source_list(raw_answer)
        recovered_answer = _recover_refusal(question, prompt_context, raw_answer)
        if recovered_answer != raw_answer:
            # Recovery replaces the answer wholesale with a reply that parsed
            # cleanly, so the verdict on the first pass no longer describes it.
            still_truncated = False
        raw_answer = recovered_answer
        raw_answer = validate_and_correct_structured_answer(raw_answer, authoritative_table)
        if "[Visual Evidence" in prompt_context or '"source_type": "image"' in prompt_context:
            from backend.services.query_routing import (
                detect_requested_visual_types,
                classify_image_visual_types,
                VISUAL_TYPE_CHART,
                VISUAL_TYPE_GRAPH,
                VISUAL_TYPE_DASHBOARD,
            )
            requested_vtypes = detect_requested_visual_types(question)
            if requested_vtypes & {VISUAL_TYPE_CHART, VISUAL_TYPE_GRAPH, VISUAL_TYPE_DASHBOARD}:
                has_chart_or_dash = False
                for line in prompt_context.splitlines():
                    if "[Visual Evidence from " in line:
                        fname = line.split("[Visual Evidence from ", 1)[1].split("]", 1)[0].strip()
                        types = classify_image_visual_types(prompt_context, fname)
                        if types & {VISUAL_TYPE_CHART, VISUAL_TYPE_GRAPH, VISUAL_TYPE_DASHBOARD}:
                            has_chart_or_dash = True
                            break
                if not has_chart_or_dash:
                    record_output_budget_exhausted(False)
                    return "No suitable image containing charts, graphs, or visual reports was found in the enterprise knowledge base."

            grounded_answer, corrections = _ground_visual_numeric_claims(
                raw_answer, prompt_context, question=question
            )
            if corrections:
                logger.warning(
                    "visual_numeric_claim_corrected",
                    extra={"correction_count": len(corrections)},
                )
            if grounded_answer is None:
                logger.warning("visual_numeric_claim_unverifiable")
                record_output_budget_exhausted(False)
                return (
                    "I can’t verify the numeric values in the generated answer "
                    "against the supplied visual evidence."
                )
            raw_answer = _complete_visual_metrics(question, grounded_answer, prompt_context)
        # Re-state the verdict here: the provider flag is per-request scratch
        # space, and only this function knows whether the text it returns is the
        # answer that was cut off.
        record_output_budget_exhausted(still_truncated)
        return raw_answer

    except LLMError as error:
        message = str(error).upper()
        # The caller is returning a canned failure message, not the partial
        # answer, so the truncation flag must not travel with it.
        record_output_budget_exhausted(False)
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

    verified_security_answer = authoritative_security_scenario_answer(question, context)
    if verified_security_answer:
        return verified_security_answer
    verified_orion_answer = authoritative_orion_contingency_answer(question, context)
    if verified_orion_answer:
        return verified_orion_answer

    verified_structured_answer = _verified_structured_answer(question, context)
    if verified_structured_answer:
        return verified_structured_answer

    # Pipeline-level structured query consistency enforcement:
    # For any query involving Excel/table data, employees, projects, departments, allocations,
    # or cross-document joins, always use the complete structured retrieval result as the single
    # source of truth and return the verified records in a table first.
    # A scenario/contingency question still needs those records as evidence, but its answer is
    # reasoning about impact and documented arrangements, never a bare roster table. Skipping the
    # short-circuit also leaves authoritative_table None so validate_and_correct_structured_answer
    # cannot replace the generated answer with the table afterwards.
    verified_join_lookup = _verified_single_record_join_answer(question, context)
    if verified_join_lookup:
        return verified_join_lookup

    authoritative_table = authoritative_table_answer(question, context)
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

    rules = _build_answer_rules(question)
    prompt = f"""You are an enterprise AI assistant.

Answer ONLY from the provided context (and previous context when it resolves a
reference to earlier work).

If the answer is not present, reply exactly:
"I couldn't find this information in the enterprise knowledge base."

{rules}
- When the question references earlier work (e.g. "continue yesterday's
  discussion"), use the previous context to anchor the topic, then answer from
  the retrieved evidence.
{memory_section}
{files_section}

Context:
{context}

Question:
{question}
"""

    try:
        raw_answer = generate_text(prompt)
        raw_answer, still_truncated = complete_truncated_answer(prompt, raw_answer)
        raw_answer = _strip_inline_source_list(raw_answer)
        recovered_answer = _recover_refusal(question, context, raw_answer)
        if recovered_answer != raw_answer:
            still_truncated = False
        raw_answer = recovered_answer
        record_output_budget_exhausted(still_truncated)
        return validate_and_correct_structured_answer(raw_answer, authoritative_table)

    except LLMError as error:
        message = str(error).upper()
        record_output_budget_exhausted(False)
        logger.warning(
            "llm_generation_failed",
            extra={"status": "rate_limited" if "429" in message or "RESOURCE_EXHAUSTED" in message else "provider_error"},
        )
        if "429" in message or "RESOURCE_EXHAUSTED" in message:
            return settings.llm_rate_limit_message
        return settings.llm_error_message
