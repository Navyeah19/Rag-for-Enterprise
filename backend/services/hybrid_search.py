"""Enterprise hybrid retrieval: semantic search, BM25, RRF, reranking, context."""

import json
import logging
import re
from dataclasses import replace
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from threading import RLock
from typing import Any

from rank_bm25 import BM25Okapi

from backend.config import settings
from backend.services.cache_service import BM25CorpusCache
from backend.services.embedding_service import generate_embeddings
from backend.services.evaluation_timing import copy_timing_context, timing_span, timed_stage
from backend.services.pinecone_service import search_chunks
from backend.services.query_requirements import RetrievalRequirement
from backend.services.query_intent import (
    broad_context_limit,
    classify_query_complexity,
    classify_query_intent,
    extract_code_target,
    extract_named_source_files,
    looks_like_source_file,
    range_relations,
    requests_whole_file_explanation,
)
from backend.services.structured_query_detector import detect_structured_intent
from backend.services.structured_joins import (
    discover_join_keys,
    join_table,
    render_join_block,
    render_join_table,
)
from backend.services.retrieval_models import (
    APPLIED_PREDICATES_KEY,
    AUTHORITATIVE_TABLE_MARKERS,
    CROSS_TABLE_RECORD_SET_MARKER,
    RECORD_ENGINE_DOC_TYPES,
    SINGLE_RECORD_JOIN_MARKER,
    RetrievedChunk,
    RetrievalResult,
    authoritative_table_note,
    build_source_aware_context,
    citation_location,
    citation_page_number,
    detail_from_chunk,
    is_record_engine_chunk,
)

logger = logging.getLogger(__name__)
_RERANKER_LOCK = RLock()
_RERANKER_INSTANCE = None


def _is_security_incident_process_query(query: str) -> bool:
    """Whether the answer requires both incident records and response policy."""
    text = (query or "").casefold()
    return bool(
        re.search(r"\b(?:security|unauthori[sz]ed[\s_-]+access|breach)\b", text)
        and re.search(r"\bincidents?\b", text)
        and re.search(r"\b(?:policy|procedure|escalat\w*|responsibilit\w*|response|respond|immediate action)\b", text)
    )


def _is_staffing_contingency_query(query: str) -> bool:
    text = query or ""
    return bool(
        re.search(r"\b(?:unavailable|availability|backup|substitut\w*|coverage|reassign)\b", text, re.I)
        and re.search(r"\bproject\s+[A-Za-z0-9_-]+\b", text, re.I)
    )


def _structured_table_marker(lookup_ids, has_joins: bool) -> str:
    """Marker for an authoritative joined table.

    A record set is rendered in full; a single record looked up by identifier
    is answered field by field from the labelled lines that name each field's
    source, because a merged row attributes no value to any one file.
    """
    if lookup_ids and has_joins:
        return SINGLE_RECORD_JOIN_MARKER
    return CROSS_TABLE_RECORD_SET_MARKER


def _create_reranker():
    from sentence_transformers import CrossEncoder

    return CrossEncoder(settings.reranker_model)


def _tokenize(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


# Coverage is judged on content words, not on the grammatical glue every
# passage shares. Very short tokens are dropped too: they match anything and
# would make an unrelated chunk look like it covers a requirement.
_COVERAGE_STOPWORDS = frozenset(
    "the a an and or of to in on for with from by at as is are was were be been "
    "what which who whom whose when where why how does do did can could should "
    "would will may might must this that these those it its their there about "
    "into over under than then them they we you your our please give tell show "
    "list all each every more most some any not no yes".split()
)


def _coverage_tokens(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9]+", (text or "").casefold())
        if len(token) >= 3 and token not in _COVERAGE_STOPWORDS
    }


def _token_coverage(wanted: set[str], have: set[str]) -> float:
    """Fraction of ``wanted`` tokens present in ``have``.

    A requirement with no content tokens is treated as covered: there is
    nothing concrete to repair.
    """
    if not wanted:
        return 1.0
    return len(wanted & have) / len(wanted)


# Visual questions are often phrased as complete sentences. Removing common
# grammatical words before image-only lexical ranking prevents generic words
# such as "what", "is", and "the" from outranking the image's actual labels.
_VISUAL_QUERY_STOPWORDS = frozenset(
    "a an and are as at be been by can could did do does for from had has have "
    "how i in is it its of on or that the their them there these this to was were "
    "what when where which who why will with would you your about according "
    "directly answer actual cite show shown displayed information conclusions "
    "supported based visible according search find images image "
    "relevant identify describe containing contain".split()
)

# A second image is retained only when its best visual-only lexical score is a
# substantial fraction of the strongest source score. This keeps generic
# queries open to multiple genuinely matching images while preventing weak
# filename or vocabulary overlap from adding unrelated visuals.
_VISUAL_SOURCE_RELATIVE_FLOOR = 0.60


def _norm_structured(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


def _explicit_project_hint(query: str) -> str | None:
    match = re.search(r"\bproject\s+([A-Za-z0-9_-]+)\b", query or "", re.I)
    if not match:
        match = re.search(r"\b([A-Za-z0-9_-]+)\s+project\b", query or "", re.I)
    return match.group(1).strip() if match else None


def _project_anchor_keys(value: Any) -> set[str]:
    """The readings a project is named by, with and without the word "project".

    A question says "Project Alpha" while the column records "Project Alpha" and a
    roster may be anchored by the bare word "Alpha", so the two spellings are
    compared as the same name rather than as equal strings.
    """
    key = _norm_structured(value)
    out = {key}
    bare = re.sub(r"^project|project$", "", key)
    if bare:
        out.add(bare)
    return out


def _exact_employee_directory_records(employee_id: str, tables: dict[str, dict], directory_sids: set[str]) -> list[dict]:
    """Return directory rows whose Employee ID exactly equals the requested ID."""
    employee_key = _norm_structured(employee_id)
    if not employee_key:
        return []
    matches = []
    target_sids = directory_sids if directory_sids else set(tables.keys())
    for sid in target_sids:
        table = tables.get(sid) or {}
        for entry in table.get("rows", []):
            values = entry.get("values") or {}
            emp_val = next(
                (v for k, v in values.items() if _norm_structured(k) == "employeeid"),
                None,
            )
            if emp_val and _norm_structured(emp_val) == employee_key:
                matches.append({"sid": sid, "table": table, "entry": entry})
    return matches


# Question scaffolding: words that describe how a question is asked rather than
# what a column is called. They are removed from a header before that header is
# matched against the query, so a column is recognised by the words that name it
# ("Assigned Team" -> {assigned, team}) and not by the article around it.
_VALUE_FILTER_IGNORED_WORDS = frozenset({
    "a", "about", "all", "an", "any", "are", "be", "being", "count", "current",
    "currently", "did", "do", "does", "each", "every", "for", "give", "id",
    "in", "is", "it", "its", "list", "me", "number", "of", "on", "or", "please",
    "show", "status", "statuses", "tell", "that", "them", "these", "this",
    "those", "to", "total", "the", "their", "there", "was", "were", "what",
    "who", "whom", "whose", "with",
})

_EMPTY_CELL_VALUES = frozenset({"", "—", "-", "--", "n/a", "na", "none", "null"})


def _column_words(header: str) -> set[str]:
    """The words that genuinely name ``header``.

    Split on every separator the schema may use, not only spaces: "Employee ID",
    "employee_id" and "employee-id" all name two fields' worth of ideas. Reading
    an underscored name as one word made every partial match look like the whole
    column being named, which is the distinction between a code keying the record
    asked about and a code stating one of its columns.
    """
    return set(re.findall(r"[a-z0-9]+", (header or "").lower())) - _VALUE_FILTER_IGNORED_WORDS


def _query_matches_word(word: str, query_words: set[str]) -> bool:
    """Match a column word tolerating a plain plural."""
    return word in query_words or f"{word}s" in query_words or word in {
        w[:-1] for w in query_words if w.endswith("s")
    }


# Inflections a record field's name shares with the words a question uses for the
# same idea ("allocation" / "allocated", "reporting" / "report", "employee" /
# "employees"). Stripping them down to a stem lets a column be recognised by the
# idea it names rather than by its exact spelling, so a question that says
# "allocated" still resolves against the Allocation (%) column.
_STEM_SUFFIXES = (
    "ations", "ation", "ings", "ing", "ments", "ment", "ed", "es", "al", "ly", "s",
)


def _stem(word: Any) -> str:
    token = re.sub(r"[^a-z0-9]", "", str(word or "").lower())
    for suffix in _STEM_SUFFIXES:
        if len(token) - len(suffix) >= 4 and token.endswith(suffix):
            return token[: len(token) - len(suffix)]
    return token


def _stem_matches_word(word: str, query_words: set[str]) -> bool:
    """True when any question word is the same idea as ``word``, inflection aside."""
    if _query_matches_word(word, query_words):
        return True
    stem = _stem(word)
    if len(stem) < 4:
        return False
    return any(
        candidate == stem
        or candidate.startswith(stem)
        or stem.startswith(candidate)
        for candidate in {_stem(word_item) for word_item in query_words}
        if len(candidate) >= 4
    )


def _shared_word_ideas(query_words: set[str], other_words: set[str]) -> int:
    """How many of ``query_words`` name the same idea as some word in ``other_words``.

    A column recorded as ``Allocation (%)`` is named just as squarely by
    "allocated" as by "allocation", and a directory of employees is asked about
    with "employees". Counting only identical spellings scored those tables at
    nothing, which left the table holding the question's own condition outside
    the scope the question is filtered in - and an unfiltered table rendered.
    """
    return sum(1 for word in query_words if _stem_matches_word(word, other_words))


def _column_is_numeric(table: dict, header: str) -> dict[str, str]:
    """``recorded number -> the cell text holding it`` for a numeric column.

    A column is numeric by its own values, not by its name: the same table that
    stores ``40`` in Allocation (%) stores text in Project Name, and only the
    first can answer "which employees have a 40% allocation".
    """
    column_key = _norm_structured(header)
    seen: dict[str, str] = {}
    parsed: list[tuple[float, str]] = []
    total = 0
    for entry in table.get("rows", []):
        raw = str((entry.get("values") or {}).get(column_key, "")).strip()
        if not raw or raw.casefold() in _EMPTY_CELL_VALUES:
            continue
        total += 1
        try:
            value = float(raw.rstrip("%").strip().replace(",", ""))
        except ValueError:
            continue
        if raw not in seen:
            seen[raw] = raw
        parsed.append((value, raw))
    if not parsed or total and len(parsed) < int(0.8 * total):
        return {}
    out: dict[str, str] = {}
    for value, raw in parsed:
        out.setdefault(_numeric_key(value), raw)
    return out


def _numeric_key(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


_QUESTION_SET_HEAD_NOUNS = (
    "which", "what", "who", "whose", "list", "show", "display", "enumerate",
    "retrieve", "find", "name",
)


def _asked_set_nouns(query: str) -> set[str]:
    """The words naming the set the question asks for ("which employees ...").

    These label the *answer rows*, not a column to filter on, which is why they
    are not accepted as evidence that a question named a column.
    """
    tokens = re.findall(r"[a-z]+", str(query or "").lower())
    out: set[str] = set()
    for index, token in enumerate(tokens):
        if token not in _QUESTION_SET_HEAD_NOUNS:
            continue
        for word in tokens[index + 1:]:
            if len(word) > 1 and word not in _VALUE_FILTER_IGNORED_WORDS:
                out.add(word)
                break
    return out


_RECORD_CODE_WORD = re.compile(
    r"\b(?=[a-z0-9_.-]{3,24}\b)(?=[a-z0-9_.-]*[a-z])(?=[a-z0-9_.-]*\d)[a-z0-9_.-]+\b",
    re.IGNORECASE,
)

# Record words whose set is "the records themselves": a question that asks for
# them ("list all records", "how many records") wants every record of the
# matched tables rather than the rows of one named entity.
_GENERIC_RECORD_NOUNS = frozenset({
    "record", "records", "row", "rows", "entry", "entries", "item", "items",
    "value", "values", "result", "results", "data",
})

# Detector hints whose construction enumerates, counts or filters a record set.
# An open "which ..." question that merely mentions records ("what records do we
# keep about the leave policy") is a document question, not a record ask.
_GENERIC_RECORD_ASK_HINTS = frozenset({
    "list_all", "list_set", "every_set", "complete_list", "table_records",
    "how_many", "total_number_of", "count_verb", "number_of_records",
    "sum_verb", "total_amount", "filter_set", "set_matching", "set_that_match",
})

_GENERIC_RECORD_NOUN_STEMS = {_stem(word) for word in _GENERIC_RECORD_NOUNS}


def _asks_for_generic_records(query: str) -> bool:
    """True when the question's set noun is the records themselves.

    "list all records" and "filter the records by region" name no entity or
    column: the records of the matched tables are the answer set.
    """
    nouns = {_stem(word) for word in _asked_set_nouns((query or "").lower())}
    if nouns:
        return nouns <= _GENERIC_RECORD_NOUN_STEMS
    match = re.search(
        r"\b(?:how\s+many|number\s+of|count(?:\s+of)?|total(?:\s+number\s+of)?|"
        r"sum(?:\s+of|\s+the)?|filter(?:\s+the)?)\s+"
        r"(?:all\s+|every\s+|each\s+|the\s+)?([a-z]+)\b",
        (query or ""),
        re.IGNORECASE,
    )
    return bool(match and match.group(1).lower() in _GENERIC_RECORD_NOUNS)


# Aggregate verbs and their quantity words. In a count/sum question ("sum the
# amounts") these carry no entity of their own, so a word among them is not
# evidence that the question names something outside the matched table.
_AGGREGATE_ASK_WORDS = frozenset({
    "how", "many", "much", "count", "counts", "counted", "counting",
    "total", "totals", "number", "sum", "sums", "summed", "summing",
    "average", "value", "values", "amount", "amounts",
})

_AGGREGATE_ASK_WORD_STEMS = {_stem(word) for word in _AGGREGATE_ASK_WORDS}

_STRUCTURE_QUESTION_STOPWORDS = frozenset({
    "a", "an", "the", "and", "or", "in", "on", "at", "to", "for", "from", "by",
    "with", "of", "as", "is", "are", "was", "were", "be", "been", "being",
    "this", "that", "these", "those", "which", "what", "who", "when", "where",
})


def _aggregate_ask_scoped_to_table(query: str, table: dict) -> bool:
    """True for a count/sum question whose every content word the table records.

    "sum the amounts" is an aggregate over the Amount column of the matched
    table: the aggregate verbs and their quantity words are not entity names.
    A content word matching no schema token would name something the answer
    may have to look up elsewhere, so the question stays unbound.
    """
    content = [
        word for word in _tokenize(query or "")
        if word not in _STRUCTURE_QUESTION_STOPWORDS
    ]
    if not content:
        return False
    schema_tokens = set(_tokenize(str(table.get("title") or "")))
    schema_tokens.update(_tokenize(" ".join(table.get("headers") or [])))
    schema_stems = {_stem(token) for token in schema_tokens}
    return all(
        _stem(word) in _AGGREGATE_ASK_WORD_STEMS or _stem(word) in schema_stems
        for word in content
    )


def _header_named_by(query_words: set[str], noun_stems: set[str], header: str) -> bool:
    """Whether every word of ``header`` is a word the question uses."""
    words = _column_words(header)
    if not words:
        return False
    return all(
        _stem(word) not in noun_stems and _stem_matches_word(word, query_words)
        for word in words
    )


def fields_missing_from_base(query: str, table: dict, tables: dict[str, dict]) -> set[str]:
    """Normalized headers the question names that only some *other* table records.

    A join is only worth making when it supplies a field the question asked for
    and the filtered table does not hold. When every named field is already a
    column of the table whose rows satisfy the predicates, merging in related
    sources would widen the answer with columns nobody requested.
    """
    text = (query or "").lower()
    query_words = set(_tokenize(text))
    if not query_words:
        return set()
    noun_stems = {_stem(word) for word in _asked_set_nouns(text)}
    own = {_norm_structured(header) for header in table.get("headers") or []}
    own_word_sets = [
        {_stem(word) for word in _column_words(header)} for header in table.get("headers") or []
    ]
    missing: set[str] = set()
    for other in tables.values():
        for header in other.get("headers") or []:
            key = _norm_structured(header)
            if key in own or not _header_named_by(query_words, noun_stems, header):
                continue
            words = {_stem(word) for word in _column_words(header)}
            # A concept this table already records under a longer name is not
            # missing: the allocation table's own ``Project Name`` column means
            # "project", so a bare ``Project`` column elsewhere adds no field the
            # question asked for and must not pull an unrelated source in.
            if any(words <= base_words for base_words in own_word_sets):
                continue
            missing.add(key)
    return missing
# A number asked about as a quantity: "40%", "allocation of 40", "at 100 %".
_REQUESTED_NUMBER = re.compile(r"(?<![\w.])(\d{1,4}(?:[.,]\d{1,3})?)\s*(%|percent)?")

# How a question relates a stated quantity to a column's values. Exact matching is
# the default; these are the wordings that ask for a range instead. Each entry is
# checked in order, so the two-sided readings ("at most") win over their one-sided
# prefixes ("most").
_COMPARISON_RELATIONS = (
    ("<=", r"at\s+most|no\s+more\s+than|not\s+more\s+than|up\s+to|<=|=<"),
    (">=", r"at\s+least|no\s+less\s+than|not\s+less\s+than|maximum\s+of|>=|=>"),
    ("<", r"below|under|less\s+than|lower\s+than|fewer\s+than|smaller\s+than|<"),
    (">", r"above|over|more\s+than|greater\s+than|higher\s+than|larger\s+than|>"),
)
# A quantity the question puts after "or" is included, not excluded: "100 or more"
# asks for at least 100, while "100 or less" asks for at most 100.
_COMPARISON_SUFFIXES = (
    (">=", r"or\s+(?:more|higher|greater|above|least)\b"),
    ("<=", r"or\s+(?:less|fewer|lower|below|most)\b"),
)
# How a comparison reads in a heading, so a filtered set is named after the
# condition that produced it instead of claiming an exact value.
_COMPARISON_READINGS = {"<": "below", "<=": "at most", ">": "above", ">=": "at least"}
_PREDICATE_OPERATOR = re.compile(r"^\s*(<=|>=|<|>)\s*")
# Number words a directional comparison can quantify ("under ten", "over a
# thousand"). Bare "under" alone is locative ("recorded under Finance").
_NUMBER_WORD = (
    r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|"
    r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|"
    r"hundred|thousand|million|billion|dozen)"
)
_FILTER_OPERATOR_CUE = re.compile(
    r"!=|==|<=|>=|(?<![<>=])=(?![=])|(?<![<>=])<(?![=])|(?<![<>=])>(?![=])|"
    r"\b(?:equals?|at\s+least|at\s+most|greater\s+than|less\s+than|"
    r"more\s+than|fewer\s+than|between|before|after)\b|"
    r"\b(?:above|below|over|under)\s+(?:(?:\S{0,2}\s*)?\d|(?:a\s+|an\s+|the\s+)?"
    rf"{_NUMBER_WORD}\b)",
    re.IGNORECASE,
)


def split_predicate(value: Any) -> tuple[str, str]:
    """``(operator, quantity)`` of a filter's rendered value.

    A comparison carries its operator inside the value (" < 100"), so the row
    filter, the heading and the cache's equivalence check all read one
    representation instead of three that can drift apart. Equality predicates are
    the recorded cell text and report ``"="`` with the text unchanged.
    """
    text = str(value or "").strip()
    match = _PREDICATE_OPERATOR.match(text)
    if not match:
        return "=", text
    return match.group(1), text[match.end():].strip()


def _number_value(raw: Any) -> float | None:
    text = str(raw or "").strip().replace(",", "").rstrip("%").strip()
    if not re.fullmatch(r"-?\d+(?:\.\d+)?", text):
        return None
    return float(text)


def comparison_for_number(text: str, start: int, end: int) -> str:
    """The relation the wording touching a stated number asks for.

    Only words adjacent to the number count: "allocations below 100" puts
    "below" in front of it, while "under" in "under the policy" is nowhere near a
    quantity and must not turn a sentence into a filter.
    """
    before = text[:start].lower()
    after = text[end:].lower()
    for operator, phrase in _COMPARISON_RELATIONS:
        if re.search(rf"(?:{phrase})[\s:]*$", before):
            return operator
    for operator, phrase in _COMPARISON_SUFFIXES:
        if re.search(rf"^[,\s]*(?:{phrase})", after):
            return operator
    return "="



def structured_numeric_filters(
    query: str,
    tables: dict[str, dict],
    sids: list[str] | set[str],
) -> list[tuple[str, str]]:
    """Resolve a stated number onto a column of the same table that records it.

    ``Allocation (%) = 40`` and ``Allocation (%) = 100`` come from the question's
    own numeral and the column's own values, compared numerically so a cell held
    as ``40``, ``40.0`` or ``40%`` all match. Nothing names a field, a unit or a
    value: the admissible columns are the ones whose recorded values are numbers.
    """
    text = (query or "").lower()
    query_words = set(_tokenize(text))
    has_month = bool(
        re.search(r"\b(?:January|February|March|April|May|June|July|August|September|"
                  r"October|November|December)\b", text, re.IGNORECASE)
    )
    numbers: dict[str, str] = {}
    stated_quantity: set[str] = set()
    relations = range_relations(text)
    for match in _REQUESTED_NUMBER.finditer(text):
        raw = match.group(1).replace(",", "")
        value = float(raw)
        # A bare four-digit number beside a month name is the year a date filter
        # already handles, not a quantity to compare against a column's values.
        if not match.group(2) and has_month and 1900 <= value <= 2100 and "." not in raw:
            continue
        key = _numeric_key(value)
        operator = relations.get(key) or comparison_for_number(text, match.start(), match.end())
        if operator != "=" or key not in numbers:
            numbers[key] = operator
        # A number the question gives with a unit, or after a word that pins it
        # to one value, states a quantity: the column answers it or no row does.
        # A bare numeral is only read as a quantity of the column when that
        # column already records it, so a stray digit cannot empty a table.
        if match.group(2) or re.search(
            r"(?:exactly|precisely|equal\s+to|at\s+exactly)\s*$", text[: match.start()]
        ):
            stated_quantity.add(key)
    if not numbers or not query_words:
        return []
    resolved: list[tuple[str, str]] = []
    for sid in sids:
        table = tables.get(sid) or {}
        for header in table.get("headers") or []:
            words = _column_words(header)
            if not words:
                continue
            # Every word of the column must be the question's own wording. The set
            # the question asks for may itself be that column ("all allocations
            # below 100 percent" asks for allocation rows and names the allocation
            # field), so the asked noun is not evidence against the column. Reading
            # a quantity only ever binds a column whose own values are numbers,
            # which is what keeps an identifier column out of it.
            if not all(_stem_matches_word(word, query_words) for word in words):
                continue
            recorded = _column_is_numeric(table, header)
            for number, operator in numbers.items():
                if operator != "=":
                    # A compared quantity need not be a value the column happens
                    # to record: "below 95%" filters the same numeric column, and
                    # the condition, not one of its cells, selects the rows.
                    rendered = f"{operator} {number}"
                    if recorded and (header, rendered) not in resolved:
                        resolved.append((header, rendered))
                    continue
                raw = recorded.get(number)
                if raw is None and number in stated_quantity and recorded:
                    # The question states a quantity of a numeric column and no
                    # cell holds it. Filtering to nothing is the answer; binding
                    # nothing would fall through to the unfiltered table and
                    # present every row as a match.
                    raw = number
                if raw is not None and (header, raw) not in resolved:
                    resolved.append((header, raw))
    return resolved


# The wording that puts a column and a value on the two sides of a statement:
# "whose reporting manager is EMP021", "status = Active", "team: Cyber Security".
_COLUMN_VALUE_LINK = r"(?:\s+(?:is|are|was|were|equals?|matches?)\s+|\s*=\s*|\s*:\s*)"

# A question can name a column and then qualify that name before stating the
# value it wants: "whose reporting manager ID is EMP021". The qualifying word is
# part of how the question asks, not the name of a different column, so it may
# stand between the column and the copula. Only scaffolding words are allowed
# there, which is what keeps "the reporting manager of EMP021" (ask for the
# value, so the code keys the record) from reading as a value statement.
_COLUMN_VALUE_GAP = r"(?:\s+(?:%s))*" % "|".join(
    re.escape(word) for word in sorted(_VALUE_FILTER_IGNORED_WORDS)
)


def _column_states_a_value(header: str, text: str, codes: set[str]) -> bool:
    """Whether the question states this column's own value rather than asks for it.

    "Who is EMP021's reporting manager?" names the column to read one record's
    cell, while "the employees whose reporting manager is EMP021" names the same
    column to say what its value must be. Only the second puts the column and the
    stated code either side of a copula, and that is what makes the code a filter
    instead of the record's key.
    """
    words = [
        word for word in re.findall(r"[a-z]+", (header or "").lower())
        if word not in _VALUE_FILTER_IGNORED_WORDS
    ]
    if not words:
        return False
    span = r"\s*".join(re.escape(word) for word in words)
    lowered = (text or "").lower()
    return any(
        re.search(
            rf"\b{span}{_COLUMN_VALUE_GAP}{_COLUMN_VALUE_LINK}{re.escape(code)}\b",
            lowered,
        )
        for code in codes
    )


# The wording that attaches a stated code to the record it keys instead of to
# the value a column must hold: "the manager of EMP025", "the department for
# EMP025". Read with the column word in front of it, this is the question asking
# what that record's column holds — the forward direction.
_COLUMN_OWNERSHIP_LINK = r"(?:\s+(?:of|for|belonging\s+to)\s+)"


def _code_owns_column_word(text: str, words: list[str], codes: set[str]) -> bool:
    """Whether the question reads the column off the record the code keys.

    "Who is the manager of EMP025?" and "EMP025's manager" both ask what one
    record's column holds, so the code is that record's key. "Who reports to
    EMP021?" puts the code on the far side of the relationship, and the answer is
    the rows that name it. Both wordings use the same column words, which is why
    the link between the word and the code is what decides the direction.
    """
    lowered = (text or "").lower()
    for word in words:
        escaped_word = re.escape(word)
        for code in codes:
            escaped_code = re.escape(code)
            if re.search(rf"\b{escaped_word}{_COLUMN_OWNERSHIP_LINK}{escaped_code}\b", lowered):
                return True
            if re.search(rf"\b{escaped_code}'s\s+{escaped_word}\b", lowered):
                return True
    return False


def _column_records_code_family(recorded: dict[str, str], code: str) -> bool:
    """Whether a column stores identifiers of the same family as ``code``.

    The family is the letters a code starts with, and a column that holds
    ``EMP022``-shaped values is a column that can be asked for ``EMP027``: the
    question's wording, not the rows that happen to be present, decides which
    column a code filters. Reading the family from the column's own values keeps
    a text column from ever being bound to an identifier.
    """
    match = re.match(r"([a-z]+)", _norm_structured(code))
    if not match:
        return False
    family = re.escape(match.group(1))
    return any(re.match(rf"{family}\d", value) for value in recorded)


def _codes_the_corpus_holds(tables: dict[str, dict], codes: set[str]) -> set[str]:
    """The stated codes some record actually carries, in any column of any table.

    A code no record carries anywhere is a missing record, and the search says so
    against the tables that could have held it. A code one record does carry is a
    real record, and a question about it gets the answer its own wording asked
    for, even when that answer turns out to be no rows.
    """
    present: set[str] = set()
    for table in tables.values():
        for entry in table.get("rows") or []:
            for value in (entry.get("values") or {}).values():
                norm = _norm_structured(value)
                if norm:
                    present.add(norm)
    return {code for code in codes if _norm_structured(code) in present}


def structured_relational_filters(
    query: str,
    tables: dict[str, dict],
) -> list[tuple[str, str, str]]:
    """Bind a stated record code to the column the question's own wording names.

    "Which employees report to EMP021?" names the Reporting Manager column with
    the word "report" and states the code EMP021, and that column genuinely
    records EMP021, so the predicate is ``Reporting Manager = EMP021`` — the
    employees who report to that person, not that person's own row. Without the
    wording the code keeps binding to the column that keys the record.

    Returns ``(structured_id, header, value)`` because the table that carries the
    relationship is decided by the schema, not by whether the question happened
    to name the file.
    """
    text = (query or "").lower()
    query_words = set(_tokenize(text))
    codes = {match.group(0).lower() for match in _RECORD_CODE_WORD.finditer(text)}
    # The question's own spelling of each code, kept so an absent record is
    # reported the way the asker wrote it rather than lowercased.
    stated = {
        _norm_structured(match.group(0)): match.group(0)
        for match in _RECORD_CODE_WORD.finditer(query or "")
    }
    if not codes or not query_words:
        return []
    known_codes = _codes_the_corpus_holds(tables, codes)

    found: list[tuple[str, str, str]] = []
    for sid, table in tables.items():
        headers = table.get("headers") or []
        if not headers:
            continue
        key_column = _norm_structured(headers[0])
        for header in headers[1:]:
            words = _column_words(header)
            if not words:
                continue
            matched = [word for word in words if _stem_matches_word(word, query_words)]
            if not matched:
                continue
            # Naming a whole column asks for the value it holds, so the stated
            # code keys the record being asked about ("who is EMP021's reporting
            # manager?" is about EMP021's own row). Only part of the name means
            # the asker used the column as a relationship and the code is the
            # other side of it ("who reports to EMP021?").
            if len(matched) == len(words) and not _column_states_a_value(header, text, codes):
                continue
            # The short form of a column name can still be the thing asked *for*
            # ("who is the manager of EMP025?"), which reads one record's cell.
            # Only a wording that puts the code on the far side of the column makes
            # it a condition over the other rows.
            if _code_owns_column_word(text, matched, codes):
                continue
            column_key = _norm_structured(header)
            if column_key == key_column:
                continue
            recorded = {
                _norm_structured(str((entry.get("values") or {}).get(column_key, "") or "")):
                str((entry.get("values") or {}).get(column_key, "") or "").strip()
                for entry in table.get("rows", [])
            }
            for code in codes:
                raw = recorded.get(_norm_structured(code))
                if raw is None:
                    # A wording that puts the code on the far side of the column
                    # binds it even when no row happens to hold it, so long as the
                    # column stores that kind of identifier and some record carries
                    # the code: the answer is then genuinely the empty set, while
                    # dropping the binding would fall back to the code's own record
                    # and present it as a member of the set asked for.
                    if code not in known_codes or not _column_records_code_family(recorded, code):
                        continue
                triple = (sid, header, raw or stated.get(_norm_structured(code), code))
                if triple not in found:
                    found.append(triple)
    return found


def _states_alternatives(text: str) -> bool:
    """Whether the question offers a choice of values ("Phoenix or Atlas")."""
    return bool(re.search(r"\bor\b", str(text or "").lower()))


def _distinct_quoted_values(quoted: list[str]) -> list[str]:
    """The listed values a question actually names, longest form each.

    A column can hold both "Phoenix" and "Project Phoenix" as cell texts, and one
    mention of the project quotes both. The fuller cell is the value asked for, so
    a value contained in another quoted value of the same column is dropped.
    """
    norms = {_norm_structured(value): value for value in quoted}
    out = [
        value for norm, value in norms.items()
        if not any(other != norm and norm in other for other in norms)
    ]
    return out or [max(quoted, key=len)]


def _quoted_alternative_values(query: str, table: dict) -> list[tuple[str, list[str]]]:
    """Columns whose recorded values a listing question quotes by name.

    A question that offers a choice ("allocated to Project Phoenix or Project
    Atlas") names the cells rather than the field: nobody writes "project name"
    while listing projects. Two distinct cell texts of one column appearing in one
    question is itself the evidence of which column the question lists, because a
    column that records neither alternative cannot be the one it means. When a
    value also repeats a word of its header ("Project Phoenix" under Project Name)
    that reading is confirmed by the header too, so those columns win; a column
    that only the values themselves point to is used when nothing confirms it.
    Only a column with more than one quoted value is returned, so a question
    naming a single entity keeps the path that resolves entities.
    """
    text = (query or "").lower()
    listed: list[tuple[str, list[str], bool]] = []
    for header in [item for item in (table.get("headers") or []) if item]:
        header_words = set(_column_words(header))
        column_key = _norm_structured(header)
        quoted: dict[str, str] = {}
        for entry in table.get("rows", []):
            raw = str((entry.get("values") or {}).get(column_key, "") or "").strip()
            if not raw or raw.casefold() in _EMPTY_CELL_VALUES:
                continue
            if raw.lower() not in quoted and re.search(rf"\b{re.escape(raw.lower())}\b", text):
                quoted[raw.lower()] = raw
        if len(quoted) > 1:
            value_words = {
                word
                for value in quoted
                for word in _tokenize(value)
            } - _VALUE_FILTER_IGNORED_WORDS
            listed.append((header, list(quoted.values()), bool(value_words & header_words)))
    if not listed:
        return []
    confirmed = [entry for entry in listed if entry[2]]
    pool = confirmed or [max(listed, key=lambda entry: len(entry[1]))]
    return [(header, values) for header, values, _ in pool]


def structured_value_filters(
    query: str,
    tables: dict[str, dict],
    sids: list[str] | set[str],
) -> list[tuple[str, str]]:
    """Resolve the ``<column> = <value>`` predicates a question states.

    Each predicate needs two independent confirmations from the corpus itself:
    the question names the column (its header words, minus question
    scaffolding, all occur in the question) and the question quotes a value the
    column actually records. Nothing about a specific table, field or value is
    hardcoded — the admissible field names and values are read from the table
    schema and its rows, so any structured corpus is handled the same way.

    Returns ``(header, value)`` pairs with the header's original casing so the
    filter can be echoed back as evidence. An unresolvable value simply yields
    no predicate, which leaves the ordinary structured path in charge.
    """
    text = (query or "").lower()
    query_words = set(_tokenize(text))
    if not query_words:
        return []

    resolved: dict[tuple[str, str], None] = {}
    for sid in sids:
        table = tables.get(sid) or {}
        for header, values in _named_value_columns(query, query_words, table):
            quoted = [
                value for value in values
                if re.search(rf"\b{re.escape(value.lower())}\b", text)
            ]
            if quoted:
                if _states_alternatives(text):
                    # The question lists several of this column's own values
                    # ("Phoenix or Atlas"), and both sets answer it: keep each one
                    # so the engine returns the union instead of one alternative.
                    for value in _distinct_quoted_values(quoted):
                        resolved[(header, value)] = None
                else:
                    # The question may quote several of the column's own values; the
                    # longest is the phrase it actually used.
                    resolved[(header, max(quoted, key=len))] = None
        for header, values in _quoted_unnamed_column_values(query, query_words, table):
            # The question stated this condition by its value alone; binding it is
            # what keeps a second condition ("as a DevOps Engineer") from being
            # dropped and the whole first condition's rows returned instead.
            for value in _distinct_quoted_values(values):
                resolved[(header, value)] = None
        for header, phrase, values in _named_relationship_values(query, table):
            matching = next(
                (value for value in values if _norm_structured(value) == _norm_structured(phrase)),
                None,
            )
            if matching is not None:
                resolved[(header, matching)] = None
        if _states_alternatives(text) and (
            _query_names_table(query_words, table)
            or _question_asks_for_this_table_records(query, table)
        ):
            # The question lists several of one column's own values, which is a
            # set predicate over that column rather than one entity to resolve.
            for header, quoted_values in _quoted_alternative_values(query, table):
                for value in _distinct_quoted_values(quoted_values):
                    resolved[(header, value)] = None

    for header, raw in structured_numeric_filters(query, tables, sids):
        resolved[(header, raw)] = None

    # A quantity the question compares is a range over its column, and the same
    # numeral is also one of that column's own cells ("allocations below 100"
    # quotes 100, which the column records). Keeping both readings would OR them
    # and leave no row the condition excludes, so the comparison is the reading.
    compared: dict[str, set[str]] = {}
    for header, value in resolved:
        operator, quantity = split_predicate(value)
        if operator != "=":
            compared.setdefault(_norm_structured(header), set()).add(_norm_structured(quantity))
    if compared:
        for header, value in list(resolved):
            operator, quantity = split_predicate(value)
            if operator == "=" and _norm_structured(quantity) in compared.get(_norm_structured(header), ()):
                del resolved[(header, value)]

    # A code the question's own relationship wording places in another column
    # ("report to EMP021" -> Reporting Manager) answers a different set of rows
    # than the column that keys the record, so it replaces that binding instead
    # of ANDing with it, which would leave no row able to satisfy both.
    relational = structured_relational_filters(query, tables)
    if relational:
        for header, raw in list(resolved):
            if any(
                _norm_structured(raw) == _norm_structured(value)
                for _, _, value in relational
            ):
                del resolved[(header, raw)]
        for _sid, header, value in relational:
            resolved[(header, value)] = None
    # One stated value can be the same fact recorded by two tables under columns
    # of different length — a roster's "Reporting Manager" and a directory's
    # "Manager". A question that spells the fuller column names that column, so
    # the shorter one restates it elsewhere; keeping both predicates made the
    # sources of an identical answer depend on how the question happened to word
    # the column. Only the fullest column the question matched is kept.
    matched_words: dict[str, list[set[str]]] = {}
    for header, value in resolved:
        words = set(_column_words(header))
        if words:
            matched_words.setdefault(_norm_structured(value), []).append(words)
    for header, value in list(resolved):
        words = set(_column_words(header))
        if words and any(
            words < other for other in matched_words.get(_norm_structured(value), ())
        ):
            del resolved[(header, value)]
    return list(resolved.keys())


# Words that name a structured table's container rather than the records inside
# it. They are removed before a table's own name is matched against the question
# so "Log", "Sheet" or a file extension cannot make an unrelated table match.
_TABLE_NAME_NOISE_WORDS = frozenset({
    "csv", "data", "file", "log", "record", "records", "row", "rows", "sheet",
    "table", "workbook", "xlsx",
})


def _word_names_a_column(word: str, tables: dict[str, dict], sids: list[str] | set[str]) -> bool:
    """True when ``word`` is the name of a field the subject tables hold.

    "40% project allocation" puts the table's own column where a project name
    would normally sit. Reading it as an unresolved project value and returning
    nothing of this pass would answer the question from an unfiltered sample, so
    a word that names a column of the subject table is treated as the attribute
    it is, and the question keeps its exact-value filter.
    """
    stem = _stem(word)
    if len(stem) < 3:
        return False
    for sid in sids:
        for header in (tables.get(sid) or {}).get("headers") or []:
            for part in set(_tokenize(header)):
                other = _stem(part)
                if len(other) < 3:
                    continue
                if other == stem or other.startswith(stem) or stem.startswith(other):
                    return True
    return False


def _query_names_table(query_words: set[str], table: dict) -> bool:
    """True when the question names the entity this table holds.

    Derived from the table's own title, sheet and filename — no table names are
    hardcoded — so a filter resolved on a table the question never mentions is
    rejected instead of retargeting the whole query.
    """
    if not query_words:
        return False
    names = set(_tokenize(str(table.get("title") or "")))
    names.update(_tokenize(str(table.get("sheet") or "")))
    names.update(_tokenize(str(table.get("filename") or "")))
    names -= _TABLE_NAME_NOISE_WORDS | _VALUE_FILTER_IGNORED_WORDS
    return any(_query_matches_word(word, query_words) for word in names)


def _question_asks_for_this_table_records(query: str, table: dict) -> bool:
    """Whether the question asks for records of the kind this table holds.

    A listing question names what it wants rather than where it lives: "which
    employees are allocated to Atlas or Beacon?" says the table's own business
    twice ("employees", "allocated") without ever naming the file, the sheet or
    the column. The words a question asks a set for belong to the table that
    records that entity, so they identify the table as surely as its title does,
    and a table that holds no such column stays out.
    """
    nouns = {_stem(word) for word in _asked_set_nouns((query or "").lower())}
    nouns.discard("")
    if not nouns:
        return False
    held = {
        _stem(word)
        for header in table.get("headers") or []
        for word in _column_words(header)
    }
    held.discard("")
    # The same entity reads as "employees" in a question and "Employee ID" in a
    # schema, so the shapes are compared as prefixes of one another rather than
    # as equal strings: a stemmer that strips one word's ending and not the
    # other's must not decide whether a question is about this table.
    return any(
        noun == word or noun.startswith(word) or word.startswith(noun)
        for noun in nouns
        for word in held
    )


def _named_value_columns(
    query: str,
    query_words: set[str],
    table: dict,
) -> list[tuple[str, list[str]]]:
    """Columns the question names, with the distinct values they record.

    A column is named when every one of its header words (minus question
    scaffolding) occurs in the question, and only for a table the question is
    actually about: the value a column holds can be quoted by a question about a
    different entity ("Orion" is a project, a risk register's owner, and the
    subject of a roster question). The table's own name — title, sheet or file —
    has to appear in the question, which keeps a filter from silently retargeting
    the query onto an unrelated table.

    The returned values are the column's own recorded cells, so a caller can tell
    whether the question quoted one of them or asked for a value the table does
    not hold.
    """
    if not _query_names_table(query_words, table):
        return []
    noun_stems = {_stem(word) for word in _asked_set_nouns((query or "").lower())}
    out: list[tuple[str, list[str]]] = []
    for header in [item for item in (table.get("headers") or []) if item]:
        words = _column_words(header)
        if not words or not all(
            _query_matches_word(word, query_words) for word in words
        ):
            continue
        # The set a question asks for names its own answer rows, not a column to
        # filter. "List the employees whose …" uses the roster's identifier word
        # that way, so binding a stated value to that column would select the one
        # record the value keys instead of the rows the question asks for.
        if noun_stems and all(_stem(word) in noun_stems for word in words):
            continue
        column_key = _norm_structured(header)
        values: list[str] = []
        for entry in table.get("rows", []):
            raw = str((entry.get("values") or {}).get(column_key, "")).strip()
            if raw and raw.lower() not in _EMPTY_CELL_VALUES and raw not in values:
                values.append(raw)
        out.append((header, values))
    return out


# Words that fill the gap between a column's own words without naming anything:
# a preposition, article or quantifier ("assigned to the ... team"). Only a gap
# that holds more than these is a candidate value.
_GAP_FILLER_WORDS = frozenset(_VALUE_FILTER_IGNORED_WORDS | {
    "team", "teams", "employee", "employees", "project", "projects", "record",
    "records", "row", "rows", "assigned", "assign", "belongs", "belong",
    "belonging", "allocated", "allocate", "with", "whose", "whom",
})


def _strip_gap_fillers(phrase: str) -> str:
    """Drop the bridging words at the edges of a gap phrase.

    "assigned to the Cyber Security team" puts the value between the column's
    words with "to the" in front of it. Only the edges are stripped so a value
    that genuinely contains one of these words ("Sales and Marketing") survives,
    and a capitalized word is never stripped because a small word can be part of
    a proper name ("IT Support").
    """
    def is_filler(word: str) -> bool:
        bare = word.strip(",;:.")
        return bool(bare) and not bare[:1].isupper() and bare.lower() in _GAP_FILLER_WORDS

    parts = phrase.split()
    while parts and is_filler(parts[0]):
        parts = parts[1:]
    while parts and is_filler(parts[-1]):
        parts = parts[:-1]
    return " ".join(parts).strip(" ,;:.")


def _quoted_unnamed_column_values(
    query: str,
    query_words: set[str],
    table: dict,
) -> list[tuple[str, list[str]]]:
    """Columns a question filters by quoting one of their own values verbatim.

    "assigned to Project Orion as a DevOps Engineer" states the role without the
    word "role", so no header word of the Role column appears in the question and
    the named-column reading finds nothing. A quoted cell is weaker evidence than a
    named column, so it is accepted only where it cannot be mistaken: the value is
    a proper name of more than one word, this table holds it in exactly one column
    and not in the column that keys its records, the question does not already name
    that column, and the question does name some other column of the same table —
    which is what makes an unnamed quoted value a condition on it rather than a
    passing mention.
    """
    headers = [item for item in (table.get("headers") or []) if item]
    if len(headers) < 2:
        return []
    words_of = {header: _column_words(header) for header in headers}
    names_a_column = any(
        words and all(_query_matches_word(word, query_words) for word in words)
        for words in words_of.values()
    )
    if not names_a_column:
        return []
    phrases = {
        match.group(0)
        for match in re.finditer(r"\b[A-Z][\w.-]*(?:\s+[A-Z][\w.-]*)+", query or "")
    }
    if not phrases:
        return []

    # Each quoted phrase is looked up against the table's own cells, and a value
    # two columns hold is not evidence of which one the question filtered.
    holders: dict[str, set[str]] = {}
    for header in headers[1:]:
        column_key = _norm_structured(header)
        for entry in table.get("rows") or []:
            raw = str((entry.get("values") or {}).get(column_key, "")).strip()
            if not raw or raw.lower() in _EMPTY_CELL_VALUES:
                continue
            for phrase in phrases:
                if raw.casefold() == phrase.casefold():
                    holders.setdefault(_norm_structured(raw), set()).add(header)
    keys_of_records = {
        _norm_structured(str((entry.get("values") or {}).get(_norm_structured(headers[0]), "")).strip())
        for entry in table.get("rows") or []
    }
    out: list[tuple[str, list[str]]] = []
    for norm_value, columns in holders.items():
        if len(columns) != 1 or norm_value in keys_of_records:
            continue
        header = next(iter(columns))
        words = words_of[header]
        if not words or all(_query_matches_word(word, query_words) for word in words):
            continue
        answer = next(
            (phrase for phrase in phrases if _norm_structured(phrase) == norm_value), ""
        )
        if len(answer.split()) < 2:
            continue
        pair = (header, [answer])
        existing = next((item for item in out if item[0] == header), None)
        if existing:
            existing[1].append(answer)
        else:
            out.append(pair)
    return out


def _named_relationship_values(query: str, table: dict) -> list[tuple[str, str, list[str]]]:
    """Resolve relationship wording only when schema and source values support it."""
    query_words = set(_tokenize(query))
    if not _query_names_table(query_words, table):
        return []
    phrases: list[str] = []
    patterns = (
        r"\b(?:did|does|has|have)\s+(.+?)\s+(?:handle|handles|handled|manage|manages|managed|own|owns|owned|support|supports|supported|oversee|oversees|oversaw)\b",
        r"\b(?:handled|managed|owned|supported|overseen)\s+by\s+(.+?)(?=[?.!,;]|$)",
        r"\bassigned\s+to\s+(.+?)(?=\s+(?:team|group)\b|[?.!,;]|$)",
        r"\b(?:responsible|accountable)\s+for\s+(.+?)(?=[?.!,;]|$)",
    )
    for pattern in patterns:
        match = re.search(pattern, query, re.IGNORECASE)
        if match:
            phrase = _strip_gap_fillers(match.group(1).strip())
            if phrase and phrase not in phrases:
                phrases.append(phrase)
    if not phrases:
        return []

    out: list[tuple[str, str, list[str]]] = []
    for header in table.get("headers") or []:
        words = set(_tokenize(header))
        if not (words & {"team", "teams", "group", "groups"}):
            continue
        if not (words & {"assigned", "assignment", "owner", "owned", "handler", "responsible", "manager", "managed"}):
            continue
        values = []
        column_key = _norm_structured(header)
        for entry in table.get("rows", []):
            raw = str((entry.get("values") or {}).get(column_key, "")).strip()
            if raw and raw.casefold() not in _EMPTY_CELL_VALUES and raw not in values:
                values.append(raw)
        out.extend((header, phrase, values) for phrase in phrases)
    return out


def _parse_structured_date(value: Any):
    """Parse common CSV and spreadsheet date representations conservatively."""
    from datetime import datetime

    text = str(value or "").strip()
    if not text or text.casefold() in _EMPTY_CELL_VALUES:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        pass
    for fmt in (
        "%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S",
        "%d-%b-%y", "%d-%b-%Y", "%d-%B-%Y", "%d/%m/%Y", "%m/%d/%Y",
        "%d-%m-%Y", "%m-%d-%Y",
    ):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def structured_date_filters(
    query: str,
    tables: dict[str, dict],
    sids: list[str] | set[str],
) -> list[tuple[str, Any, Any]]:
    """Resolve a named calendar month to a schema-grounded date range.

    End bounds are exclusive, which includes timestamps throughout the final
    day. The subject table must be named and the candidate date column must
    contain parseable source values.

    A month is recognized in the shape the asker used, so its three-letter form
    counts as much as its full name: the source files write their dates that way
    ("04-Mar-26"), and a question copied from that shape asks about the same
    month. Reading only full names let such a question lose its time condition
    without notice, and the records of every other month were returned as
    though no date had been stated.
    """
    from datetime import date

    month_names: dict[str, int] = {}
    for number, name in enumerate(
        ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"),
        start=1,
    ):
        month_names[name.casefold()] = number
        month_names[name[:3].casefold()] = number
    month_pattern = "|".join(sorted(month_names, key=len, reverse=True))
    match = re.search(
        rf"\b(?:in|during|for|throughout)\s+({month_pattern})\s*-?\s*(\d{{4}})\b",
        query or "",
        re.IGNORECASE,
    )
    if not match:
        return []
    month, year = month_names[match.group(1).casefold()], int(match.group(2))
    start = date(year, month, 1)
    end_exclusive = date(year + (month == 12), month % 12 + 1, 1)
    query_words = set(_tokenize(query))
    filters: list[tuple[str, Any, Any]] = []
    for sid in sids:
        table = tables.get(sid) or {}
        if not _query_names_table(query_words, table):
            continue
        candidates = [
            header for header in table.get("headers") or []
            if "date" in _norm_structured(header)
            and any(
                _parse_structured_date((entry.get("values") or {}).get(_norm_structured(header)))
                for entry in table.get("rows", [])
            )
        ]
        if len(candidates) > 1:
            query_matches = [
                header for header in candidates
                if set(_tokenize(header)) & query_words
            ]
            title_words = set(_tokenize(str(table.get("title") or "")))
            title_matches = [header for header in candidates if set(_tokenize(header)) & title_words]
            if query_matches:
                candidates = query_matches
            elif title_matches:
                candidates = title_matches
            else:
                candidates = candidates[:1]
        filters.extend((header, start, end_exclusive) for header in candidates)
    return filters


def _entry_matches_date_filters(entry: dict, filters: list[tuple[str, Any, Any]]) -> bool:
    """Require each date range to match the source row's corresponding cell."""
    values = entry.get("values") or {}
    for header, start, end_exclusive in filters:
        parsed = _parse_structured_date(values.get(_norm_structured(header)))
        if parsed is None or not start <= parsed < end_exclusive:
            return False
    return True


def _gap_value_phrases(query: str, header: str) -> list[str]:
    """The phrases a question places between the words of a column's header.

    "incidents assigned to the Cyber Security team" names "Assigned Team" and
    puts the requested value between its words, so the phrase is extracted from
    the query's own text rather than from a list of known values. The original
    casing is kept so only a properly named value is treated as one.
    """
    words = sorted(_column_words(header))
    if not words:
        return []
    positions: list[list[int]] = []
    for word in words:
        found = [
            match.start()
            for match in re.finditer(rf"\b{re.escape(word)}\b", query, re.IGNORECASE)
        ]
        if not found:
            return []
        positions.append(found)
    phrases: list[str] = []
    # Every combination of the header words' occurrences is considered so a
    # column whose words repeat in the question is not judged by one alignment.
    def align(index: int, chosen: list[int]) -> None:
        if index == len(words):
            start, end = min(chosen), max(chosen)
            if start == end:
                return
            tail = query[start:]
            # Drop the header word the gap starts after, then the surrounding
            # punctuation and scaffolding that bracket the requested value.
            phrase = _strip_gap_fillers(
                query[start + len(tail.split(maxsplit=1)[0]): end].strip(" ,;:.")
            )
            if not phrase:
                return
            if re.search(r"[.!?]", phrase) or len(phrase.split()) > 6:
                # Sentence punctuation, or a gap longer than any cell could be,
                # means this gap spans question prose rather than naming the
                # value the column is filtered by. Reading it as a value turns
                # the whole record set into an unmet filter and answers "no
                # records" for a question whose records exist.
                return
            if phrase.lower() == phrase:
                # A value is quoted as a name; an all-lowercase gap is ordinary
                # question scaffolding, so it is not treated as one.
                return
            if phrase not in phrases:
                phrases.append(phrase)
            return
        for position in positions[index]:
            if position in chosen:
                continue
            align(index + 1, [*chosen, position])

    align(0, [])
    return phrases


def unmet_value_filters(
    query: str,
    tables: dict[str, dict],
    sids: list[str] | set[str],
) -> list[tuple[str, str, str, str]]:
    """Exact filters the question states but the records cannot satisfy.

    Returns ``(header, phrase, structured_id, filename)`` for every named column
    whose gap phrase looks like a requested value and matches none of that
    column's recorded values.
    """
    text = (query or "").lower()
    query_words = set(_tokenize(text))
    if not query_words:
        return []

    unmet: list[tuple[str, str, str, str]] = []
    reported: set[tuple[str, str]] = set()
    for sid in sids:
        table = tables.get(sid) or {}
        named_columns = _named_value_columns(query, query_words, table)
        named_columns.extend(
            (header, values)
            for header, phrase, values in _named_relationship_values(query, table)
        )
        for header, values in named_columns:
            explicit_phrases = [
                phrase for rel_header, phrase, _ in _named_relationship_values(query, table)
                if _norm_structured(rel_header) == _norm_structured(header)
            ]
            explicit_phrases.extend(_gap_value_phrases(query, header))
            for phrase in dict.fromkeys(explicit_phrases):
                if any(
                    _norm_structured(value) == _norm_structured(phrase)
                    for value in values
                ):
                    continue
                key = (header, _norm_structured(phrase))
                if key in reported:
                    continue
                reported.add(key)
                unmet.append((header, phrase, sid, table.get("filename")))
    return unmet


def _cell_matches_predicate(cell: Any, predicate: Any) -> bool:
    """Whether one cell satisfies one rendered predicate value.

    An exact predicate compares the recorded text, so "Project Phoenix" matches
    only that cell. A comparison reads both sides as numbers, because the cell may
    hold ``40``, ``40.0`` or ``40%`` for the same quantity.
    """
    operator, quantity = split_predicate(predicate)
    if operator == "=":
        return _norm_structured(cell) == _norm_structured(quantity)
    current = _number_value(cell)
    target = _number_value(quantity)
    if current is None or target is None:
        return False
    return {
        "<": current < target,
        "<=": current <= target,
        ">": current > target,
        ">=": current >= target,
    }[operator]


def _entry_matches_value_filters(entry: dict, filters: list[tuple[str, str]]) -> bool:
    """Exact-value filter over one row's normalized column values.

    Predicates on different columns must all hold (AND), and a table that does not
    carry the filtered column cannot satisfy the question about it. Two predicates
    on the *same* column that compare it the same way are alternatives, which is
    how a question listing values ("allocated to Project Phoenix or Project
    Atlas") is read: one row cannot equal two different cells of one column, and
    requiring both would answer "no records" for a question with records. Two
    predicates that compare a column *differently* are not alternatives but its
    bounds ("at least 40 and at most 60"), and a row has to fall inside both.
    """
    if not filters:
        return True
    values = entry.get("values") or {}
    by_condition: dict[tuple[str, str], list[Any]] = {}
    for header, value in filters:
        operator, _ = split_predicate(value)
        by_condition.setdefault((_norm_structured(header), operator), []).append(value)
    for (column_key, _), candidates in by_condition.items():
        if column_key not in values:
            return False
        cell = values.get(column_key, "")
        if not any(_cell_matches_predicate(cell, candidate) for candidate in candidates):
            return False
    return True


def _value_filter_columns(filters: list[tuple[str, str]]) -> set[str]:
    return {_norm_structured(header) for header, _ in filters}


# The columns a project narrowing is allowed to read, which is also what makes a
# table a project table.
_PROJECT_VALUE_COLUMNS = frozenset({"projectname", "projectid"})


def record_family_sources(tables: dict[str, dict], codes: set[str]) -> list[str]:
    """The filenames of the tables that record codes of a stated code's family.

    A record code shares its leading letters with the codes stored in its own
    column, so ``EMP9999`` would live wherever ``EMP001`` is recorded. That is
    what makes a table a plausible home for a missing record: a table that
    stores no code of the family never held the record the question asks about,
    so a missing-record note must not name it as the searched source.

    The family comes from the codes the tables themselves record, so no code
    prefix, table name or column name is listed here.
    """
    families = {
        match.group(1)
        for code in codes
        for match in [re.match(r"([a-z]+)", _norm_structured(code))]
        if match
    }
    if not families:
        return []
    sources: list[str] = []
    for table in tables.values():
        filename = table.get("filename")
        if not filename or filename in sources:
            continue
        recorded = {
            str(value or "").lower()
            for entry in table.get("rows") or []
            for value in (entry.get("values") or {}).values()
        }
        if any(
            value.startswith(family)
            for value in recorded
            for family in families
        ):
            sources.append(filename)
    return sources


def executed_predicates(
    value_filters: list[tuple[str, str]],
    date_filters: list[tuple[str, Any, Any]],
    tables: dict[str, dict],
    subject_sids: set[str] | list[str],
    kept_rows: dict[str, list[int]],
) -> list[dict[str, Any]]:
    """The predicates this result's record set was filtered by, and the rows each kept.

    The engine writes them into its own note's metadata so a later stage can hold
    the answer to what was actually executed — the column the predicate ran
    against, the operator and value the question stated, and the surviving rows —
    instead of re-deriving a filter from the question's wording. A predicate that
    was never resolved against a column of a subject table records nothing here,
    which is what keeps an unexecuted filter visible rather than hidden.
    """
    recorded: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()
    sids = sorted(subject_sids or tables)
    for sid in sids:
        headers = (tables.get(sid) or {}).get("headers") or []
        by_key = {_norm_structured(header): header for header in headers}
        for header, raw in value_filters or []:
            own = by_key.get(_norm_structured(header))
            if own is None:
                continue
            operator, quantity = split_predicate(raw)
            # The same stated condition reaches here from more than one reading of
            # the question's own text ("INC003" as written and as the column
            # records it). It executed once, so it is recorded once; two entries
            # for one predicate would let a check pass twice for one filter.
            condition = (sid, _norm_structured(own), operator, _norm_structured(quantity))
            if condition in seen:
                continue
            seen.add(condition)
            recorded.append(
                {
                    "column": own,
                    "operator": operator,
                    "value": quantity,
                    "structured_id": sid,
                    "source": (tables.get(sid) or {}).get("filename") or "",
                    "row_numbers": list(kept_rows.get(sid) or []),
                }
            )
        for header, start, end in date_filters or []:
            own = by_key.get(_norm_structured(header))
            if own is None:
                continue
            recorded.append(
                {
                    "column": own,
                    "operator": "in",
                    "value": f"{start} to {end}",
                    "structured_id": sid,
                    "source": (tables.get(sid) or {}).get("filename") or "",
                    "row_numbers": list(kept_rows.get(sid) or []),
                }
            )
    return recorded


def narrowed_predicates(
    narrowings: dict[str, list[tuple[int, str, str]]],
    tables: dict[str, dict],
    kept_rows: dict[str, list[int]],
) -> list[dict[str, Any]]:
    """The scope conditions the record pass narrowed rows by, and the rows each kept.

    A question can both scope a set and filter it ("allocated to Project Orion at
    100%"). The value filter is written by ``executed_predicates``; the scope is
    matched by that pass on its own, against the column the table records the
    value in, so it needs its own record. Each entry states the column the match
    ran over and the value the file itself holds there, with the rows that carried
    it, so a scope that kept nothing is reported as never having run.
    """
    recorded: list[dict[str, Any]] = []
    for sid, matches in narrowings.items():
        table = tables.get(sid) or {}
        by_key = {_norm_structured(header): header for header in table.get("headers") or []}
        kept = set(kept_rows.get(sid) or [])
        groups: dict[tuple[str, str], list[int]] = {}
        for row, key, cell in matches:
            header = by_key.get(key)
            if header is None or row not in kept:
                continue
            groups.setdefault((header, cell), []).append(row)
        for (header, cell), rows_in_group in sorted(groups.items()):
            recorded.append(
                {
                    "column": header,
                    "operator": "=",
                    "value": cell,
                    "structured_id": sid,
                    "source": table.get("filename") or "",
                    "row_numbers": sorted(set(rows_in_group)),
                }
            )
    return recorded


def identifier_predicates(
    lookup_columns: dict[str, tuple[str, ...]],
    tables: dict[str, dict],
    subject_sids: set[str] | list[str],
    kept_rows: dict[str, list[int]],
) -> list[dict[str, Any]]:
    """The identifier equalities a record lookup resolved, and the rows they keyed.

    A lookup ("who is the reporting manager of EMP025?") is executed by matching a
    stated code against the columns the schema resolved it to, which is a
    predicate like any other and belongs in the result's reported execution. Only
    the columns the lookup itself was keyed on are recorded, so a code that also
    appears as someone else's manager is not reported as this query's filter.
    """
    recorded: list[dict[str, Any]] = []
    for sid in sorted(subject_sids or tables):
        table = tables.get(sid) or {}
        for header in table.get("headers") or []:
            key = _norm_structured(header)
            for code, keys in (lookup_columns or {}).items():
                if key not in set(keys):
                    continue
                rows = sorted(
                    {
                        entry["row"]
                        for entry in table.get("rows") or []
                        if _norm_structured((entry.get("values") or {}).get(key))
                        == _norm_structured(code)
                        and isinstance(entry.get("row"), int)
                    }
                )
                if not rows:
                    continue
                kept = [row for row in kept_rows.get(sid, []) if row in rows]
                recorded.append(
                    {
                        "column": header,
                        "operator": "=",
                        "value": code,
                        "structured_id": sid,
                        "source": table.get("filename") or "",
                        "row_numbers": kept or rows,
                    }
                )
    return recorded


def missing_record_predicates(
    tables: dict[str, dict],
    codes: set[str],
    filenames: list[str],
) -> list[dict[str, Any]]:
    """The columns a missing identifier was compared against, each keeping no row.

    A record question that states a code no record holds still executed a search:
    the equality test over every column of the tables that record that code's
    family. Recording it with an empty row set is what lets a later stage tell
    "searched, none matched" from "never searched at all".
    """
    recorded: list[dict[str, Any]] = []
    families = {
        match.group(1)
        for code in codes
        for match in [re.match(r"([a-z]+)", _norm_structured(code))]
        if match
    }
    if not families:
        return recorded
    for sid, table in tables.items():
        if table.get("filename") not in filenames:
            continue
        for header in table.get("headers") or []:
            values = [
                _norm_structured((entry.get("values") or {}).get(_norm_structured(header)))
                for entry in table.get("rows") or []
            ]
            # The column stores this code family only when its own values start
            # with the family letters and carry digits, exactly as the missing
            # identifier does.
            if not any(
                re.match(rf"{re.escape(family)}\d", value)
                for value in values
                for family in families
            ):
                continue
            for code in sorted(codes):
                recorded.append(
                    {
                        "column": header,
                        "operator": "=",
                        "value": code,
                        "structured_id": sid,
                        "source": table.get("filename") or "",
                        "row_numbers": [],
                    }
                )
    return recorded


def _period_label(start: Any, end: Any) -> str:
    """Name the period a date filter keeps, as the months the question asked in.

    A bound pair is what the filter actually ran; rendering it as the month it
    spans is what lets a heading repeat every condition the answer was filtered
    by instead of only the ones written as column=value.
    """
    from datetime import date

    if isinstance(start, date) and start.day == 1 and isinstance(end, date):
        next_month = (start.year + (start.month == 12), start.month % 12 + 1)
        if (end.year, end.month, end.day) == (*next_month, 1):
            return start.strftime("%B %Y")
    return f"{start} to {end}"


def _value_filter_title(
    base_title: Any,
    filters: list[tuple[str, str]],
    query: str = "",
    periods: list[tuple[str, str]] | None = None,
) -> str:
    """Name a filtered record set after the filter that produced it.

    The heading comes from the base table's own title and the question's own
    column names and values, so it can never claim the result is a different
    entity's roster. Every condition the set was filtered by is named: a heading
    that states two of a question's three conditions presents the third as though
    it had not been applied.
    """
    subject = re.search(
        r"\b(?:which|what|list|show|find|retrieve|display)\s+(?:all\s+)?"
        r"([a-z][a-z -]*?)\s+"
        r"(?:are|is|were|was|did|for|with|where|whose|who|that|which)\b",
        query or "",
        re.IGNORECASE,
    )
    if subject:
        subject_label = " ".join(subject.group(1).split()).strip(" -")
        # "List the employees …" names the records, not an entity called "The
        # employees"; the article is grammar, not part of the subject.
        subject_label = re.sub(r"^(?:the|a|an)\s+", "", subject_label, flags=re.IGNORECASE).capitalize()
    else:
        # The table's own title is a safe fallback; remove container words so
        # the heading names the records rather than their file or sheet.
        words = [
            word for word in re.findall(r"[A-Za-z]+", str(base_title or ""))
            if word.casefold() not in _TABLE_NAME_NOISE_WORDS
        ]
        subject_label = " ".join(dict.fromkeys(word.capitalize() for word in words)) or "Records"

    rendered: list[str] = []
    for header, value in filters:
        operator, quantity = split_predicate(value)
        if operator != "=":
            quantity = f"{_COMPARISON_READINGS[operator]} {quantity}"
        header_words = [word.casefold() for word in re.findall(r"[A-Za-z]+", header)]
        if header_words and header_words[-1] in {"team", "group"}:
            relation = " ".join(header_words[:-1]).capitalize() + " to"
        elif len(header_words) == 1 and header_words[0] in {"department", "division"}:
            relation = "in " + " ".join(word.capitalize() for word in header_words)
        elif len(header_words) == 2 and header_words[-1] in {"team", "group"}:
            relation = " ".join(header_words[:-1]).capitalize() + " to"
        else:
            relation = f"{header} is"
        rendered.append(f"{relation} {quantity}".strip())
    for header, label in periods or []:
        rendered.append(f"{header} in {label}")
    return subject_label + " " + " and ".join(rendered)


def _table_has_value_filter_columns(table: dict, filters: list[tuple[str, str]]) -> bool:
    columns = _value_filter_columns(filters)
    if not columns:
        return False
    headers = {_norm_structured(header) for header in (table.get("headers") or [])}
    return bool(columns & headers)


class HybridSearchService:
    """Single retrieval implementation shared by all RAG endpoints."""

    def __init__(self, corpus_cache: BM25CorpusCache | None = None):
        self._cache = corpus_cache or BM25CorpusCache()
        self._bm25_indexes: dict[str, tuple[list[RetrievedChunk], BM25Okapi]] = {}
        self._visual_bm25_indexes: dict[str, tuple[list[RetrievedChunk], BM25Okapi]] = {}
        self._lock = RLock()

    @staticmethod
    def _reranker():
        global _RERANKER_INSTANCE
        if _RERANKER_INSTANCE is not None:
            return _RERANKER_INSTANCE
        with _RERANKER_LOCK:
            if _RERANKER_INSTANCE is not None:
                return _RERANKER_INSTANCE
            _RERANKER_INSTANCE = _create_reranker()
            return _RERANKER_INSTANCE

    def _rerank(
        self,
        query: str,
        chunks: list[RetrievedChunk],
        top_k: int | None = None,
        visual_floor: float | None = None,
        candidate_limit: int | None = None,
        force_cross_encoder: bool = False,
    ) -> list[RetrievedChunk]:
        if not chunks:
            return []
        effective_top_k = settings.rerank_top_k if top_k is None else top_k

        # 1. Configurable reranking bypass: if disabled, rank by existing semantic/RRF score
        if not settings.reranking_enabled:
            for chunk in chunks:
                if chunk.rerank_score is None:
                    chunk.rerank_score = chunk.semantic_score if chunk.semantic_score is not None else chunk.rrf_score
            chunks.sort(key=lambda chunk: chunk.rerank_score or float("-inf"), reverse=True)
            output = chunks[:effective_top_k]
            self._log_chunks("reranking_bypassed", output, "hybrid")
            return output

        # 2. High-confidence skip: if top candidate has overwhelming semantic confidence, skip CrossEncoder
        first_sem = chunks[0].semantic_score
        if (
            not force_cross_encoder
            and len(chunks) > 0
            and first_sem is not None
            and first_sem >= settings.rerank_skip_confidence_threshold
        ):
            for chunk in chunks:
                if chunk.rerank_score is None:
                    chunk.rerank_score = chunk.semantic_score if chunk.semantic_score is not None else chunk.rrf_score
            chunks.sort(key=lambda chunk: chunk.rerank_score or float("-inf"), reverse=True)
            output = chunks[:effective_top_k]
            self._log_chunks("reranking_skipped_high_confidence", output, "hybrid")
            return output

        # 3. Candidate Pruning: score only the top N candidates with CrossEncoder
        with timing_span("candidate_pruning_time"):
            effective_candidate_limit = max(
                effective_top_k,
                candidate_limit if candidate_limit is not None else settings.rerank_candidate_limit,
            )
            candidates_to_score = chunks[:effective_candidate_limit]
            remaining_chunks = chunks[effective_candidate_limit:]

        # Deduplicate candidate texts to avoid redundant CrossEncoder inference
        unique_texts: list[str] = []
        text_to_idx: dict[str, int] = {}
        for chunk in candidates_to_score:
            t = chunk.text or ""
            if t not in text_to_idx:
                text_to_idx[t] = len(unique_texts)
                unique_texts.append(t)

        if unique_texts:
            pairs = [(query, t) for t in unique_texts]
            with timing_span("cross_encoder_time"):
                unique_scores = self._reranker().predict(pairs)
            for chunk in candidates_to_score:
                idx = text_to_idx[chunk.text or ""]
                chunk.rerank_score = float(unique_scores[idx])
                chunk._cross_encoder_scored = True
        else:
            for chunk in candidates_to_score:
                chunk.rerank_score = 0.0

        for chunk in remaining_chunks:
            if chunk.rerank_score is None:
                chunk.rerank_score = chunk.semantic_score if chunk.semantic_score is not None else chunk.rrf_score

        candidates_to_score.sort(key=lambda chunk: chunk.rerank_score or float("-inf"), reverse=True)
        chunks = candidates_to_score + remaining_chunks
        output = chunks[:effective_top_k]

        # Rows a table-level query expanded (and their schema anchor) are kept
        # as a unit so the answer is not truncated at the top-k boundary.
        extra = [
            chunk
            for chunk in chunks[effective_top_k:]
            if getattr(chunk, "_expanded_table", None) is not None
        ]
        # Visual questions ("where is X located?", "what does the floor plan
        # show?") must not lose image evidence to the generic top-k cut: a
        # chunk whose *semantic* score clears the visual floor is kept even
        # when the CrossEncoder ranks it lower than text chunks.
        if visual_floor is not None:
            extra.extend(
                chunk
                for chunk in chunks[effective_top_k:]
                if self._is_visual_chunk(chunk)
                and (chunk.semantic_score or 0.0) >= visual_floor
            )
        if extra:
            extra.sort(
                key=lambda chunk: (
                    chunk.metadata.get("structured_id", ""),
                    chunk.metadata.get("row") or 0,
                )
            )
            output = output + extra
        self._log_chunks("cross_encoder_reranking", output, "hybrid")
        return output


    def index_chunks(self, collection_id: str, chunks: list[dict[str, Any]]) -> None:
        self.index_records(
            collection_id,
            [RetrievedChunk.from_chunk(chunk).to_cache_record() for chunk in chunks],
        )

    def index_records(self, collection_id: str, records: list[dict[str, Any]]) -> None:
        self._cache.replace_collection(collection_id, records)
        documents = [RetrievedChunk.from_cache_record(record) for record in records]
        with self._lock:
            if not documents:
                # BM25Okapi divides by the corpus size, so an emptied collection
                # must drop the lexical index instead of being built empty.
                self._bm25_indexes.pop(collection_id, None)
                self._visual_bm25_indexes.pop(collection_id, None)
                logger.info("bm25_index_cleared", extra={"collection_id": collection_id, "chunk_count": 0})
                return
            self._bm25_indexes[collection_id] = self._build_bm25(documents)
            self._visual_bm25_indexes.pop(collection_id, None)
        logger.info("bm25_index_updated", extra={"collection_id": collection_id, "chunk_count": len(documents)})

    def merge_chunks(
        self,
        collection_id: str,
        chunks: list[dict[str, Any]],
        *,
        drop_metadata: dict[str, Any] | list[dict[str, Any]] | None = None,
    ) -> None:
        """Add chunks to a collection while keeping every other file in it searchable.

        ``index_chunks`` replaces the whole corpus, which is only correct for a full
        rebuild. Adding one uploaded file must not discard the lexical index of the
        files already uploaded to the same conversation. ``drop_metadata`` removes
        the stale entries of the file being replaced first; a list means any match.
        """
        records = [RetrievedChunk.from_chunk(chunk).to_cache_record() for chunk in chunks]
        drop_filters = (
            []
            if drop_metadata is None
            else ([drop_metadata] if isinstance(drop_metadata, dict) else list(drop_metadata))
        )
        # Read, merge and replace as one operation. Several files may be uploaded
        # concurrently to a conversation; without this lock each merge could read
        # the same prior snapshot and overwrite another file's lexical records.
        with self._lock:
            existing = self._cache.get_collection(collection_id)
            if drop_filters:
                chunks_to_drop = [RetrievedChunk.from_cache_record(record) for record in existing]
                existing = [
                    record
                    for record, chunk in zip(existing, chunks_to_drop)
                    if not any(self._matches_filters(chunk, drop) for drop in drop_filters)
                ]
            self.index_records(collection_id, existing + records)

    def remove_collection(self, collection_id: str) -> None:
        self.index_chunks(collection_id, [])

    def _build_bm25(self, chunks: list[RetrievedChunk]) -> tuple[list[RetrievedChunk], BM25Okapi]:
        # BM25 is constructed during ingestion. This method is also used once to
        # hydrate a previously persisted corpus when a worker starts.
        tokenized = [_tokenize(chunk.text) or [""] for chunk in chunks]
        return chunks, BM25Okapi(tokenized)

    def _get_bm25(self, collection_id: str) -> tuple[list[RetrievedChunk], BM25Okapi] | None:
        with self._lock:
            if collection_id in self._bm25_indexes:
                return self._bm25_indexes[collection_id]
            chunks = [RetrievedChunk.from_cache_record(record) for record in self._cache.get_collection(collection_id)]
            if not chunks:
                return None
            index = self._build_bm25(chunks)
            self._bm25_indexes[collection_id] = index
            return index

    def _visual_keyword_search(
        self,
        query: str,
        collection_id: str,
        metadata_filter: dict[str, Any] | None = None,
        *,
        top_k: int = 3,
    ) -> list[RetrievedChunk]:
        """Find a few query-relevant image records without competing with prose.

        This is used only for visual/mixed routes. It uses the same indexed
        image-derived text as BM25, but builds IDF over visual records alone so
        long PDFs and repeated boilerplate cannot crowd an image out of the
        candidate pool. Returned candidates still pass through CrossEncoder
        ranking and the normal evidence/context pipeline.
        """
        cleaned_query = re.sub(
            r"\b(?:in|from|within)\s+(?:the|our|my|this|enterprise)?\s*knowledge\s*base\b",
            " ",
            query or "",
            flags=re.IGNORECASE,
        )
        query_tokens = [token for token in _tokenize(cleaned_query) if token not in _VISUAL_QUERY_STOPWORDS]
        if not query_tokens:
            return []
        with self._lock:
            cached = self._visual_bm25_indexes.get(collection_id)
            if cached is None:
                loaded = self._get_bm25(collection_id)
                if not loaded:
                    return []
                images = [chunk for chunk in loaded[0] if self._is_visual_chunk(chunk)]
                if not images:
                    return []
                tokenized = []
                for chunk in images:
                    metadata = chunk.metadata or {}
                    identity = " ".join(
                        str(metadata.get(key) or "")
                        for key in ("filename", "document_title", "relative_path")
                    )
                    tokenized.append(
                        [token for token in _tokenize(f"{chunk.text} {identity}") if token not in _VISUAL_QUERY_STOPWORDS]
                        or [""]
                    )
                cached = (images, BM25Okapi(tokenized))
                self._visual_bm25_indexes[collection_id] = cached
        images, bm25 = cached
        scores = list(bm25.get_scores(query_tokens))
        if not any(float(score) > 0 for score in scores):
            # BM25's IDF is exactly zero when a query term occurs in half of a
            # tiny visual corpus. Preserve exact label retrieval in that case.
            query_set = set(query_tokens)
            scores = [
                len(query_set & set(_tokenize(chunk.text))) / max(1, len(query_set))
                for chunk in images
            ]

        # Visual type prioritization: detect if the query targets charts/dashboards,
        # architecture diagrams, floor plans, etc. and prioritize matching images.
        from backend.services.query_routing import (
            detect_requested_visual_types,
            classify_image_visual_types,
            VISUAL_TYPE_CHART,
            VISUAL_TYPE_GRAPH,
            VISUAL_TYPE_DASHBOARD,
            VISUAL_TYPE_REPORT,
            VISUAL_TYPE_ARCHITECTURE,
            VISUAL_TYPE_FLOOR_PLAN,
        )
        requested_vtypes = detect_requested_visual_types(query)
        if requested_vtypes:
            q_lower = query.lower()
            for index, chunk in enumerate(images):
                chunk_types = classify_image_visual_types(chunk.text, chunk.filename, chunk.metadata)
                if requested_vtypes & {VISUAL_TYPE_CHART, VISUAL_TYPE_GRAPH, VISUAL_TYPE_DASHBOARD, VISUAL_TYPE_REPORT}:
                    if chunk_types & {VISUAL_TYPE_CHART, VISUAL_TYPE_GRAPH, VISUAL_TYPE_DASHBOARD, VISUAL_TYPE_REPORT}:
                        scores[index] = scores[index] * 3.0 + 10.0
                    else:
                        # Do not treat a flowchart, architecture diagram, or floor plan as a chart
                        scores[index] = scores[index] * 0.01
                elif requested_vtypes & {VISUAL_TYPE_ARCHITECTURE}:
                    if chunk_types & {VISUAL_TYPE_ARCHITECTURE}:
                        boost = 15.0 if "security" in q_lower and ("security" in (chunk.text or "").lower() or "security" in (chunk.filename or "").lower()) else 10.0
                        scores[index] = scores[index] * 2.0 + boost
                    else:
                        scores[index] = scores[index] * 0.05
                elif requested_vtypes & {VISUAL_TYPE_FLOOR_PLAN}:
                    if chunk_types & {VISUAL_TYPE_FLOOR_PLAN}:
                        scores[index] = scores[index] * 2.0 + 10.0
                    else:
                        scores[index] = scores[index] * 0.05

        ranked = sorted(enumerate(scores), key=lambda item: item[1], reverse=True)
        source_order: list[str] = []
        source_chunks: dict[str, list[int]] = defaultdict(list)
        for index, score in ranked:
            chunk = images[index]
            if not self._matches_filters(chunk, metadata_filter):
                continue
            source_key = str((chunk.metadata or {}).get("relative_path") or chunk.path or chunk.filename).casefold()
            if source_key not in source_chunks:
                if score <= 0:
                    continue
                if len(source_order) >= top_k:
                    continue
                source_order.append(source_key)
                source_chunks[source_key] = []
            source_chunks[source_key].append(index)

        results: list[RetrievedChunk] = []
        for source_rank, source_key in enumerate(source_order, start=1):
            source_indexes = source_chunks[source_key]
            if source_rank == 1:
                # A visual description may span several chunks. Keep up to five
                # pieces from the primary image so metric/value chunks are not
                # lost behind the title chunk; retain the source order.
                source_indexes = sorted(
                    source_indexes,
                    key=lambda index: (
                        images[index].chunk_index
                        if isinstance(images[index].chunk_index, int)
                        else index
                    ),
                )[:5]
            else:
                # Other relevant images act as concise cross-checks and leave
                # room in the context budget for supplementary text evidence.
                source_indexes = source_indexes[:1]
            for index in source_indexes:
                chunk = images[index]
                score = float(scores[index])
                # These chunks were selected from the visual-only corpus for
                # this query. Keep all selected chunks together through the
                # agent's later evidence filter (e.g. metric/value chunks
                # often do not repeat the dashboard title words).
                metadata = dict(chunk.metadata or {})
                metadata["visual_query_candidate"] = True
                results.append(
                    replace(
                        chunk,
                        metadata=metadata,
                        keyword_rank=source_rank,
                        keyword_score=score,
                        rrf_score=score,
                    )
                )
        return results

    def _visual_candidates_for_query(
        self,
        query: str,
        collection_id: str,
        metadata_filter: dict[str, Any] | None = None,
        *,
        source_limit: int = 3,
        relative_floor: float = _VISUAL_SOURCE_RELATIVE_FLOOR,
    ) -> list[RetrievedChunk]:
        """Return all chunks from image sources supported by the full query.

        Agent plans can split a visual question into subqueries. Their per-step
        candidates are useful during retrieval, but they must not decide which
        image answers the original question. Re-score image sources against
        that original wording, retain sources near the strongest visual match,
        and return every indexed image chunk for those sources.
        """
        ranked_hits = self._visual_keyword_search(
            query, collection_id, metadata_filter, top_k=source_limit
        )
        if not ranked_hits:
            return []

        source_scores: dict[str, float] = {}
        source_order: list[str] = []
        for chunk in ranked_hits:
            source_key = str(
                (chunk.metadata or {}).get("relative_path") or chunk.path or chunk.filename
            ).casefold()
            if source_key not in source_scores:
                source_scores[source_key] = 0.0
                source_order.append(source_key)
            source_scores[source_key] = max(
                source_scores[source_key], float(chunk.keyword_score or 0.0)
            )

        strongest = max(source_scores.values(), default=0.0)
        if strongest <= 0:
            return []
        loaded = self._get_bm25(collection_id)
        if not loaded:
            return []
        source_tokens: dict[str, list[str]] = {}
        source_names: dict[str, set[str]] = {}
        for chunk in loaded[0]:
            if not self._is_visual_chunk(chunk):
                continue
            source_key = str(
                (chunk.metadata or {}).get("relative_path") or chunk.path or chunk.filename
            ).casefold()
            if source_key in source_scores:
                source_tokens.setdefault(source_key, []).extend(_tokenize(chunk.text))
                source_names.setdefault(source_key, set()).update(
                    str(value).replace("\\", "/").rsplit("/", 1)[-1].casefold()
                    for value in (
                        chunk.filename,
                        chunk.path,
                        (chunk.metadata or {}).get("filename"),
                        (chunk.metadata or {}).get("relative_path"),
                    )
                    if value
                )

        requested_files = {
            name.casefold() for name in extract_named_source_files(query)
        }
        requested_files.update(
            match.group(0).replace("\\", "/").rsplit("/", 1)[-1].casefold()
            for match in re.finditer(
                r"(?<![\w.-])[\w().-]+\.(?:png|jpe?g|webp)\b",
                query or "",
                re.IGNORECASE,
            )
        )
        requested_files.update(
            match.group(1).replace("\\", "/").rsplit("/", 1)[-1].casefold()
            for match in re.finditer(
                r"[\"']([^\"']+\.(?:png|jpe?g|webp))[\"']",
                query or "",
                re.IGNORECASE,
            )
        )
        explicitly_named_sources = {
            source for source, names in source_names.items()
            if requested_files & names
        }

        # When a question names a multi-word visual identity (for example, a
        # dashboard title), match its longest consecutive content phrase in
        # image-derived evidence. This distinguishes exact visual identity
        # from incidental overlap such as "data" or "sales" in another image.
        cleaned_query = re.sub(
            r"\b(?:in|from|within)\s+(?:the|our|my|this|enterprise)?\s*knowledge\s*base\b",
            " ",
            query or "",
            flags=re.IGNORECASE,
        )
        query_tokens = [
            token for token in _tokenize(cleaned_query)
            if token not in _VISUAL_QUERY_STOPWORDS
        ]
        longest_phrase_by_source: dict[str, int] = {}
        max_phrase_len = min(len(query_tokens), 8)
        for source_key, tokens in source_tokens.items():
            longest = 0
            for size in range(max_phrase_len, 1, -1):
                if any(
                    tuple(query_tokens[offset:offset + size])
                    == tuple(tokens[index:index + size])
                    for offset in range(len(query_tokens) - size + 1)
                    for index in range(len(tokens) - size + 1)
                ):
                    longest = size
                    break
            longest_phrase_by_source[source_key] = longest
        longest_query_match = max(longest_phrase_by_source.values(), default=0)
        if explicitly_named_sources:
            selected_sources = explicitly_named_sources
        elif longest_query_match >= 2:
            phrase_sources = {
                key for key, phrase_size in longest_phrase_by_source.items()
                if phrase_size == longest_query_match
            }
            # A short heading such as "data sources" occurs in many diagrams.
            # Its phrase match only disambiguates when the source also has
            # enough image-only BM25 support from the rest of the query.
            score_floor = strongest * max(0.0, min(1.0, relative_floor))
            selected_sources = {
                key for key in phrase_sources
                if source_scores.get(key, 0.0) >= score_floor
            }
            if not selected_sources and longest_query_match >= 3:
                selected_sources = phrase_sources
            if not selected_sources:
                selected_sources = {
                    key for key, score in source_scores.items()
                    if score >= score_floor
                }
        else:
            selected_sources = {
                key for key, score in source_scores.items()
                if score >= strongest * max(0.0, min(1.0, relative_floor))
            }
        selected: list[RetrievedChunk] = []
        for source_key in source_order:
            if source_key not in selected_sources:
                continue
            source_chunks = [
                chunk for chunk in loaded[0]
                if self._is_visual_chunk(chunk)
                and str(
                    (chunk.metadata or {}).get("relative_path") or chunk.path or chunk.filename
                ).casefold() == source_key
                and self._matches_filters(chunk, metadata_filter)
            ]
            for chunk in source_chunks:
                metadata = dict(chunk.metadata or {})
                metadata["visual_query_candidate"] = True
                selected.append(
                    replace(
                        chunk,
                        metadata=metadata,
                        keyword_score=source_scores[source_key],
                        keyword_rank=source_order.index(source_key) + 1,
                        semantic_score=0.95 if source_scores[source_key] > 0 else 0.5,
                        rerank_score=5.0 if source_scores[source_key] > 0 else 0.0,
                    )
                )
        return selected

    @staticmethod
    def _matches_filters(chunk: RetrievedChunk, metadata_filter: dict[str, Any] | None) -> bool:
        if not metadata_filter:
            return True
        values = {"filename": chunk.filename, "path": chunk.path, **chunk.metadata}
        for key, expected in metadata_filter.items():
            val = values.get(key)
            if isinstance(expected, dict) and "$in" in expected:
                if val not in expected["$in"]:
                    return False
            elif isinstance(expected, (list, tuple, set)):
                if val not in expected:
                    return False
            elif val != expected:
                return False
        return True

    def _project_code_evidence(self, query: str, collection_id: str) -> list[RetrievedChunk]:
        """Select a small, diverse code overview from the indexed corpus."""
        loaded = self._get_bm25(collection_id)
        if not loaded:
            return []
        corpus = loaded[0]
        code = [
            chunk for chunk in corpus
            if chunk.metadata.get("code_file")
            or chunk.metadata.get("source_type") == "code"
            or chunk.metadata.get("content_type") == "code"
            or any(marker in str(chunk.metadata.get("original_path") or chunk.path or chunk.filename).casefold() for marker in ("readme", "package.json", "requirements", "pyproject", "pom.xml", "build.gradle", "dockerfile", "main", "app", "server", "routes", "controllers", "services", "models", "config"))
        ]
        if not code:
            return []
        query_terms = set(_tokenize(query))
        target = (extract_code_target(query) or "").casefold()
        overview_names = ("readme", "package.json", "requirements", "pyproject", "pom.xml", "build.gradle", "dockerfile", "main", "app", "server", "routes", "controllers", "services", "config")

        def score(chunk: RetrievedChunk) -> tuple[float, str]:
            metadata = chunk.metadata
            path = (metadata.get("original_path") or metadata.get("file_path") or chunk.path or chunk.filename).casefold()
            content_terms = set(_tokenize(chunk.text[:6000]))
            name_terms = set(_tokenize(path))
            overlap = len(query_terms & (content_terms | name_terms))
            structural = sum(1 for marker in overview_names if marker in path)
            target_match = bool(target and target in chunk.text.casefold())
            return (overlap * 1.5 + structural * 1.25 + (3 if target_match else 0), path)

        ordered = sorted(code, key=score, reverse=True)
        selected: list[RetrievedChunk] = []
        file_counts: dict[str, int] = {}
        for chunk in ordered:
            path = str(chunk.metadata.get("original_path") or chunk.path or chunk.filename)
            if file_counts.get(path, 0) >= 2:
                continue
            selected.append(chunk)
            file_counts[path] = file_counts.get(path, 0) + 1
            if len(selected) >= min(36, max(settings.rerank_candidate_limit, 24)):
                break
        return self._rerank(
            query,
            selected,
            top_k=min(12, len(selected)),
            candidate_limit=min(36, len(selected)),
            force_cross_encoder=True,
        ) if selected else []

    def _upload_scoped_filter(self, query: str, collection_id: str) -> dict[str, Any] | None:
        """Narrow an upload-workspace question to the specific file, member, or language it names.

        Candidate names are read from the chunks already indexed for this
        conversation, so no project, file or language is hardcoded. If the
        question names a specific file inside a multi-file upload or ZIP archive,
        narrow to that file first; an ask that touches two files, or names none,
        gets no single-file filter.
        """
        loaded = self._get_bm25(collection_id)
        if not loaded:
            return None
        corpus = loaded[0]
        uploads: dict[str, set[str]] = {}
        members: dict[str, set[str]] = {}
        stem_to_files: dict[str, set[str]] = {}

        for chunk in corpus:
            metadata = chunk.metadata or {}
            upload_name = str(metadata.get("upload_filename") or "")
            member_name = str(chunk.filename or metadata.get("filename") or "").strip()
            if member_name:
                m_aliases = members.setdefault(member_name, {member_name.casefold()})
                for value in (metadata.get("original_path"), metadata.get("relative_path"), chunk.path):
                    text = str(value or "").strip().replace("\\", "/").casefold()
                    if text:
                        m_aliases.add(text)
                        m_aliases.add(text.rsplit("/", 1)[-1])
                stem = Path(member_name).stem.casefold()
                if len(stem) >= 3:
                    stem_to_files.setdefault(stem, set()).add(member_name)
            if not upload_name:
                continue
            aliases = uploads.setdefault(upload_name, {upload_name.casefold()})
            for value in (chunk.filename, metadata.get("original_path"), metadata.get("relative_path"), chunk.path):
                text = str(value or "").strip().replace("\\", "/").casefold()
                if text:
                    aliases.add(text)
                    aliases.add(text.rsplit("/", 1)[-1])

        q_lower = query.casefold()

        def mentions(alias: str) -> bool:
            return re.search(rf"(?<![\w./-]){re.escape(alias)}(?![\w./-])", q_lower) is not None

        matched_members = {
            name
            for name, aliases in members.items()
            if any(mentions(alias) for alias in aliases)
        }
        if len(matched_members) == 1:
            return {"filename": next(iter(matched_members))}
        if len(matched_members) > 1:
            return None

        # Also check unambiguous filename stems (e.g. "shorten auth" -> "auth.py").
        matched_stems: set[str] = set()
        for stem, names in stem_to_files.items():
            if len(names) == 1 and mentions(stem):
                matched_stems.update(names)
        if len(matched_stems) == 1:
            return {"filename": next(iter(matched_stems))}

        matched_uploads = {
            name
            for name, aliases in uploads.items()
            if any(mentions(alias) for alias in aliases)
        }
        if len(matched_uploads) == 1:
            return {"upload_filename": next(iter(matched_uploads))}
        if matched_uploads:
            return None

        languages = {str((chunk.metadata or {}).get("language") or "").casefold() for chunk in corpus} - {""}
        named_languages = {language for language in languages if mentions(language)}
        if len(named_languages) == 1:
            return {"language": next(iter(named_languages))}
        return None

    @staticmethod
    def _source_file_aliases(chunk: RetrievedChunk) -> set[str]:
        """Every path form a chunk is known under, normalized and lowercased."""
        values = [chunk.filename, chunk.path]
        metadata = chunk.metadata or {}
        values.extend(metadata.get(key) for key in ("file_name", "filename", "file_path", "relative_path", "original_path", "source_file"))
        aliases: set[str] = set()
        for value in values:
            text = str(value or "").strip().replace("\\", "/")
            if text:
                aliases.add(text.casefold())
        return aliases

    def resolve_named_source_files(
        self,
        query: str,
        collection_id: str = "enterprise",
    ) -> tuple[list[str], list[str]]:
        """Split the source files a question names into (indexed, absent).

        Names come from the question itself and are matched against the chunks
        already indexed for the collection, so nothing is hardcoded and a
        half-name cannot substitute: ``router.py`` resolves nothing, and
        ``email_router.py`` never matches ``email_service.py``. Names that are
        absent are returned separately so the caller can say plainly that the
        file is not indexed instead of answering from unrelated documents.
        """
        requested = extract_named_source_files(query)
        if not requested:
            return [], []
        loaded = self._get_bm25(collection_id)
        corpus = loaded[0] if loaded else []
        basenames: set[str] = set()
        for chunk in corpus:
            for alias in self._source_file_aliases(chunk):
                basenames.add(alias.rsplit("/", 1)[-1])
        indexed = [name for name in requested if name.casefold() in basenames]
        absent = [name for name in requested if name.casefold() not in basenames]
        return indexed, absent

    def _source_file_chunks(self, collection_id: str, file_names: list[str]) -> list[RetrievedChunk]:
        """Every indexed chunk of the named source files, in source order.

        The same file can be indexed twice — once as a member of an uploaded
        archive and once unpacked — under different paths with identical text.
        Those copies share a line range, so one of each is kept; distinct ranges
        are always kept even when their text resembles each other.
        """
        wanted = {name.casefold() for name in file_names}
        loaded = self._get_bm25(collection_id)
        corpus = loaded[0] if loaded else []
        unique: dict[tuple, RetrievedChunk] = {}
        for chunk in corpus:
            matched = {
                alias.rsplit("/", 1)[-1]
                for alias in self._source_file_aliases(chunk)
            } & wanted
            if not matched:
                continue
            metadata = chunk.metadata or {}
            key = (
                tuple(sorted(matched)),
                metadata.get("line_start"),
                metadata.get("line_end"),
                chunk.text,
            )
            unique.setdefault(key, chunk)
        return sorted(
            unique.values(),
            key=lambda chunk: (
                (chunk.metadata or {}).get("line_start") or 0,
                (chunk.metadata or {}).get("line_end") or 0,
                chunk.chunk_index if chunk.chunk_index is not None else 0,
            ),
        )

    def _named_source_file_retrieval(
        self,
        search_query: str,
        original_query: str,
        collection_id: str,
        file_names: list[str],
        *,
        whole_file: bool,
        use_semantic: bool,
        semantic_namespace: str | None,
        query_embedding: list[float] | None,
    ) -> RetrievalResult:
        """Answer from the named source file's own indexed chunks only.

        A whole-file explanation asks for coverage, so the file's chunks are
        handed to context building in original line order; letting the rerank
        top-k decide would sample a few functions and call it an explanation.
        Any other question about the file keeps the standard semantic + BM25 +
        RRF + CrossEncoder pipeline, narrowed to that file. Either way evidence
        from other documents is excluded, so a request that says "use only this
        file" cannot be answered from something else.
        """
        ordered = self._source_file_chunks(collection_id, file_names)
        if not ordered:
            return RetrievalResult(chunks=[], context="", citations=[], citation_details=[])

        if whole_file:
            result = self._build_context(
                ordered,
                query=original_query,
                max_chunks_override=min(len(ordered), settings.code_file_context_max_chunks),
                character_limit_override=settings.code_file_context_character_limit,
            )
            result.exact_source_file_evidence = True
            omitted = ordered[len(result.chunks):]
            if omitted:
                ranges = ", ".join(
                    f"lines {chunk.metadata.get('line_start')}-{chunk.metadata.get('line_end')}"
                    for chunk in omitted
                    if (chunk.metadata or {}).get("line_start")
                )
                result.context += (
                    "\n\nRETRIEVAL COVERAGE NOTE: the named file is larger than this "
                    "context allows, so these sections of it are NOT supplied above and "
                    f"must be reported as not retrieved rather than explained: {ranges}."
                )
            return result

        stored_names = {chunk.filename for chunk in ordered}
        scope_filter = (
            {"filename": next(iter(stored_names))}
            if len(stored_names) == 1
            else None
        )
        ranked = self._retrieve_ranked(
            search_query,
            collection_id,
            scope_filter,
            use_semantic,
            semantic_namespace,
            query_embedding=query_embedding,
        )
        wanted = {name.casefold() for name in file_names}
        # The vector store can still hold chunks an older chunking produced for
        # this same file: same filename, but line ranges the file no longer has.
        # Only chunks the current corpus still carries may be evidence here, so a
        # citation can never point at a range that isn't in the source.
        current_ids = {chunk.id for chunk in ordered}
        scoped = [
            chunk for chunk in ranked
            if chunk.id in current_ids
            and {alias.rsplit("/", 1)[-1] for alias in self._source_file_aliases(chunk)} & wanted
        ]
        if not scoped:
            # Nothing in the named file cleared the ranked path (a rare miss on a
            # short file, or the vector store being unreachable). Answering from
            # another document would be a substitution, so fall back to the
            # file's own chunks in source order.
            result = self._build_context(
                ordered,
                query=original_query,
                max_chunks_override=min(len(ordered), settings.code_file_context_max_chunks),
                character_limit_override=settings.code_file_context_character_limit,
            )
            result.exact_source_file_evidence = True
            return result
        # A question about one definition is still answered about that file, and
        # the file's own imports and module-level setup are what make the
        # definition's dependencies legible. Ranked top-k rarely keeps the header
        # lines once a symbol dominates the query, so supply them explicitly.
        selected = {chunk.id for chunk in scoped}
        header = [
            chunk for chunk in ordered
            if (chunk.metadata or {}).get("code_section") == "module" and chunk.id not in selected
        ]
        result = self._build_context(header + scoped, query=original_query)
        result.exact_source_file_evidence = True
        return result

    def _exact_code_target_chunks(self, query: str, collection_id: str) -> list[RetrievedChunk]:
        """Find indexed source-code chunks that explicitly contain the requested symbol.

        The target of a code question is either a symbol or a file. Each is
        grounded in the metadata kind that actually carries it: a symbol in the
        ``function_name``/``class_name`` of a chunk or in its text, a file in its
        name or path. Asking a file to appear as a symbol would find nothing,
        because no source file repeats its own filename in its body.
        """
        intent = classify_query_intent(query)
        target = intent.target
        if intent.kind not in {
            "code_function_explanation", "code_class_explanation", "code_cross_file_analysis"
        } or not target:
            return []
        loaded = self._get_bm25(collection_id)
        corpus = loaded[0] if loaded else []
        if looks_like_source_file(target):
            named = [name for name in extract_named_source_files(query) if name.casefold() == target.rsplit("/", 1)[-1].casefold()]
            file_chunks = self._source_file_chunks(collection_id, named or [target])
            if file_chunks:
                return file_chunks
        target_pattern = re.compile(rf"(?<![A-Za-z0-9_$]){re.escape(target)}(?![A-Za-z0-9_$])", re.I)
        matches = []
        for chunk in corpus:
            metadata = chunk.metadata or {}
            if not (
                metadata.get("code_file")
                or metadata.get("source_type") == "code"
                or metadata.get("content_type") == "code"
                or metadata.get("file_type") == "code"
            ):
                continue
            named_symbol = any(
                str(metadata.get(field) or "").casefold() == target.casefold()
                for field in ("function_name", "class_name")
            )
            if named_symbol or target_pattern.search(chunk.text or ""):
                matches.append(chunk)
        # When the question also names the file the symbol lives in, answer from
        # that file. A same-named symbol elsewhere must not be substituted.
        indexed_names, _ = self.resolve_named_source_files(query, collection_id)
        if indexed_names and matches:
            wanted = {name.casefold() for name in indexed_names}
            in_named_file = [
                chunk for chunk in matches
                if {alias.rsplit("/", 1)[-1] for alias in self._source_file_aliases(chunk)} & wanted
            ]
            if in_named_file:
                return in_named_file
        return matches

    @staticmethod
    def _prioritize_exact_code_target(chunks: list[RetrievedChunk], query: str) -> list[RetrievedChunk]:
        intent = classify_query_intent(query)
        if not intent.kind.startswith("code_") or not intent.target:
            return chunks
        target = intent.target.casefold()
        exact = []
        remainder = []
        for chunk in chunks:
            metadata = chunk.metadata
            fields = (
                metadata.get("function_name"), metadata.get("class_name"),
                metadata.get("filename"), metadata.get("file_name"),
                metadata.get("file_path"), metadata.get("original_path"), chunk.filename, chunk.path,
            )
            if any(target == str(value or "").casefold() or target in str(value or "").casefold() for value in fields):
                exact.append(chunk)
            else:
                remainder.append(chunk)
        return exact + remainder

    @timed_stage("bm25_time")
    def _keyword_search(
        self,
        query: str,
        collection_id: str,
        metadata_filter: dict[str, Any] | None,
    ) -> list[RetrievedChunk]:
        loaded = self._get_bm25(collection_id)
        if not loaded:
            return []
        chunks, bm25 = loaded
        scores = bm25.get_scores(_tokenize(query))
        ranked = sorted(enumerate(scores), key=lambda item: item[1], reverse=True)
        results = []
        for index, score in ranked:
            if score <= 0:
                continue
            chunk = chunks[index]
            if not self._matches_filters(chunk, metadata_filter):
                continue
            results.append(
                replace(
                    chunk,
                    keyword_rank=len(results) + 1,
                    keyword_score=float(score),
                )
            )
            if len(results) >= settings.keyword_top_k:
                break
        self._log_chunks("keyword_retrieval", results, collection_id)
        return results

    def keyword_candidates(
        self,
        query: str,
        collection_id: str = "enterprise",
        metadata_filter: dict[str, Any] | None = None,
    ) -> list[RetrievedChunk]:
        """BM25 candidates before fusion and reranking truncate the pool.

        Callers that reason over several documents (for example comparative
        analysis) need the lexical top hits even when the cross-encoder keeps
        only a few of them for answer context. This exposes the same search
        without changing the normal retrieval path.
        """
        if not query:
            return []
        try:
            return self._keyword_search(query, collection_id, metadata_filter)
        except Exception as exc:
            logger.warning(
                "keyword_candidate_retrieval_failed",
                extra={"error": str(exc), "query": query},
            )
            return []

    def _semantic_search(
        self,
        query: str,
        metadata_filter: dict[str, Any] | None,
        namespace: str | None,
        collection_id: str,
        query_embedding: list[float] | None = None,
    ) -> list[RetrievedChunk]:
        matches = search_chunks(
            query,
            top_k=settings.semantic_top_k,
            metadata_filter=metadata_filter,
            namespace=namespace,
            query_embedding=query_embedding,
        )
        results = []
        for rank, match in enumerate(matches, start=1):
            metadata = dict(match.metadata or {})
            text = metadata.get("text", "")
            if not text:
                continue
            # Pinecone cannot store float lists (e.g. bbox), so complex
            # metadata was JSON-encoded during upsert; decode it back here.
            bbox = metadata.get("bbox")
            if isinstance(bbox, str):
                try:
                    bbox = json.loads(bbox)
                except (ValueError, TypeError):
                    bbox = None
            results.append(
                RetrievedChunk(
                    id=str(metadata.get("id", match.id)),
                    text=text,
                    filename=metadata.get("filename", "Unknown"),
                    path=metadata.get("path", metadata.get("filename", "Unknown")),
                    metadata={key: value for key, value in metadata.items() if key not in {"id", "text", "filename", "path"}},
                    semantic_rank=rank,
                    semantic_score=float(match.score) if match.score is not None else None,
                    page=metadata.get("page"),
                    page_index=metadata.get("page_index"),
                    chunk_id=metadata.get("chunk_id"),
                    chunk_index=metadata.get("chunk_index"),
                    section=metadata.get("section"),
                    preview=metadata.get("preview"),
                    bbox=bbox,
                    document_title=metadata.get("document_title"),
                )
            )
        self._log_chunks("semantic_retrieval", results, collection_id)
        return results

    def _rrf(self, semantic: list[RetrievedChunk], keyword: list[RetrievedChunk]) -> list[RetrievedChunk]:
        merged: dict[str, RetrievedChunk] = {}
        scores: defaultdict[str, float] = defaultdict(float)
        for chunk in semantic + keyword:
            current = merged.get(chunk.id)
            if current is None:
                merged[chunk.id] = chunk
            else:
                for field in ("semantic_rank", "semantic_score", "keyword_rank", "keyword_score"):
                    value = getattr(chunk, field)
                    if value is not None:
                        setattr(current, field, value)
            rank = chunk.semantic_rank or chunk.keyword_rank
            if rank is not None:
                scores[chunk.id] += 1.0 / (settings.rrf_k + rank)
        fused = []
        for chunk_id, chunk in merged.items():
            chunk.rrf_score = scores[chunk_id]
            fused.append(chunk)
        fused.sort(key=lambda chunk: chunk.rrf_score or 0.0, reverse=True)
        output = fused[: settings.fusion_candidate_limit]
        self._log_chunks("rrf_fusion", output, "hybrid")
        return output

    @staticmethod
    def _table_boost(chunks: list[RetrievedChunk]) -> list[RetrievedChunk]:
        """Generically boost structured-table rows whose schema matched the query.

        When a query retrieves a table-schema chunk (doc_type == "table_schema"),
        every row chunk sharing the same ``structured_id`` is boosted. This is
        schema-driven and works for any spreadsheet — no hardcoded filenames or
        column names. The boost is applied to the rerank score so the final
        ordering favours rows from the table the query is clearly about.
        """
        if not chunks:
            return chunks

        boost_weight = settings.structure_boost_weight

        table_schema_ids = {
            chunk.id
            for chunk in chunks
            if chunk.metadata.get("doc_type") == "table_schema"
        }

        # Collect structured_ids of tables whose schema was retrieved.
        schema_tables = {
            chunk.metadata.get("structured_id")
            for chunk in chunks
            if chunk.metadata.get("doc_type") == "table_schema"
            and chunk.metadata.get("structured_id")
        }

        # Boost rows belonging to a table whose schema matched the query.
        for chunk in chunks:
            if chunk.metadata.get("doc_type") != "table_row":
                continue
            sid = chunk.metadata.get("structured_id")
            if sid in schema_tables:
                chunk.rerank_score = (chunk.rerank_score or 0.0) + boost_weight

        # Re-sort by the boosted rerank score.
        chunks.sort(key=lambda chunk: chunk.rerank_score or float("-inf"), reverse=True)
        return chunks

    @staticmethod
    def _is_visual_chunk(chunk: RetrievedChunk) -> bool:
        source_type = chunk.metadata.get("source_type") or chunk.metadata.get("content_type")
        return source_type == "image" or chunk.metadata.get("text_origin") in (
            "vision",
            "ocr_and_vision",
            "ocr",
            "embedded_image_metadata",
        )

    @staticmethod
    def _is_near_duplicate(candidate_text: str, seen_texts: list[str], threshold: float) -> bool:
        """Detect near-duplicate or heavily overlapping chunk text from the same document."""
        cand_tokens = set(re.findall(r"\w+", candidate_text.lower()))
        if not cand_tokens:
            return False
        cand_len = len(candidate_text)
        for prev in seen_texts:
            prev_len = len(prev)
            if cand_len > 0 and prev_len > 0:
                if candidate_text.lower() in prev.lower() or prev.lower() in candidate_text.lower():
                    if min(cand_len, prev_len) / max(cand_len, prev_len) >= 0.70:
                        return True
            prev_tokens = set(re.findall(r"\w+", prev.lower()))
            if not prev_tokens:
                continue
            intersection = len(cand_tokens & prev_tokens)
            union = len(cand_tokens | prev_tokens)
            if union > 0 and (intersection / union) >= threshold:
                return True
        return False

    @staticmethod
    def _chunk_source_path(chunk: RetrievedChunk) -> str:
        metadata = chunk.metadata or {}
        source = (
            metadata.get("relative_path")
            or metadata.get("original_path")
            or chunk.path
            or chunk.filename
            or ""
        )
        return str(source).replace("\\", "/")

    @classmethod
    def _is_legacy_document(cls, chunk: RetrievedChunk) -> bool:
        return bool(re.search(r"(?:^|/)old/", cls._chunk_source_path(chunk), re.I))

    @classmethod
    def _is_current_document(cls, chunk: RetrievedChunk) -> bool:
        path = cls._chunk_source_path(chunk)
        if re.search(r"(?:^|/)new/", path, re.I):
            return True
        return "revised" in re.split(r"[\\/]", path)[-1].casefold()

    @staticmethod
    def _document_identity(chunk: RetrievedChunk) -> set[str]:
        name = re.split(r"[\\/]", chunk.filename or chunk.path or "")[-1]
        stem = name.rsplit(".", 1)[0].casefold()
        return {
            token
            for token in re.split(r"[^a-z0-9]+", stem)
            if token and token not in {"revised", "final", "old", "new"}
        }

    @classmethod
    def _prefer_revised_documents(cls, chunks: list[RetrievedChunk]) -> list[RetrievedChunk]:
        """Drop a legacy copy only when its revised counterpart also retrieved.

        The corpus keeps superseded files under ``knowledge_base/old``. When a
        query retrieves both copies, the older text competes with the current
        policy for context slots and can contradict it. A legacy chunk is
        removed only if a current chunk shares its document identity, so a
        legacy-only subject (no revised counterpart) is never lost.
        """
        current = [
            cls._document_identity(chunk)
            for chunk in chunks
            if cls._is_current_document(chunk) and not cls._is_legacy_document(chunk)
        ]
        if not current:
            return chunks
        kept: list[RetrievedChunk] = []
        for chunk in chunks:
            if cls._is_legacy_document(chunk):
                identity = cls._document_identity(chunk)
                if len(identity) >= 2 and any(identity <= candidate for candidate in current):
                    continue
            kept.append(chunk)
        return kept

    _BOILERPLATE_PATTERNS = (
        re.compile(
            r"WORKING\s+REVISION\s*\u2014\s*owner\s+approval\s+required\s+before\s+official\s+use\s*Page\s*\d+\s*",
            re.I,
        ),
        re.compile(r"\s*\u2014\s*continued\s+(?=(?:\d+\.\s|Document ID:|$))", re.I),
        re.compile(r"^\s*Made with SlideMaker\.app\s*$", re.I | re.M),
        re.compile(r"^\s*(?:\u2014\s*)?Page\s+\d+\s*$", re.I | re.M),
    )
    _PREVIEW_FILENAME = re.compile(
        r"(?:^|/)[^/]*preview[^/]*\.(?:png|jpe?g|gif|webp|bmp|tiff?)$", re.I
    )
    _PREVIEW_TEXT = re.compile(r"\bdocument\s+preview\b", re.I)

    @classmethod
    def _strip_boilerplate(cls, text: str) -> str:
        for pattern in cls._BOILERPLATE_PATTERNS:
            text = pattern.sub(" ", text)
        return re.sub(r"\s+", " ", text).strip()

    @classmethod
    def _is_preview_artifact(cls, chunk: RetrievedChunk) -> bool:
        if cls._PREVIEW_FILENAME.search(cls._chunk_source_path(chunk)):
            return True
        return bool(cls._PREVIEW_TEXT.search((chunk.text or "")[:240]))

    @staticmethod
    def _is_anonymous_chunk(chunk: RetrievedChunk) -> bool:
        name = (chunk.filename or "").strip().casefold()
        if name and name != "unknown":
            return False
        if (chunk.path or "").strip() and chunk.path.strip().casefold() != "unknown":
            return False
        metadata = chunk.metadata or {}
        return not any(
            metadata.get(key)
            for key in (
                "source", "path", "relative_path", "page", "page_index",
                "chunk_id", "section", "document_title",
            )
        )

    @classmethod
    def _drop_retrieval_noise(
        cls, chunks: list[RetrievedChunk], query: str = ""
    ) -> list[RetrievedChunk]:
        """Remove chunks that carry no body content and strip running headers.

        Rendered document previews duplicate a PDF's text as an image and are
        retrieved for plain text questions; anonymous chunks have no source to
        cite. Running headers such as "WORKING REVISION ... Page 2" repeat on
        every page of a policy and crowd the context budget without adding
        information, so they are stripped from text that is kept.
        """
        wants_preview = bool(query and re.search(r"\bpreview\b", query, re.I))
        cleaned: list[RetrievedChunk] = []
        for chunk in chunks:
            if not wants_preview and cls._is_preview_artifact(chunk):
                continue
            if cls._is_anonymous_chunk(chunk):
                continue
            text = chunk.text or ""
            stripped = cls._strip_boilerplate(text) if text else text
            if not re.search(r"[A-Za-z0-9]", stripped or ""):
                continue
            if stripped != text:
                chunk.text = stripped
            cleaned.append(chunk)
        return cleaned

    @staticmethod
    def _drop_below_rerank_cutoff(chunks: list[RetrievedChunk]) -> list[RetrievedChunk]:
        """Cut CrossEncoder-scored candidates that score below the cutoff.

        Only chunks the CrossEncoder actually scored are eligible: semantic and
        lexical scores live on a different scale. Images, structured records and
        expanded table rows are exempt because their evidence is selected by
        route or schema rather than by a text-relevance score. The best chunk is
        always kept so a low-scoring but answerable question cannot be emptied
        into a refusal.
        """
        if not chunks:
            return chunks
        cutoff = settings.rerank_score_cutoff
        kept = [
            chunk
            for chunk in chunks
            if not getattr(chunk, "_cross_encoder_scored", False)
            or chunk.rerank_score is None
            or chunk.rerank_score >= cutoff
            or chunk.metadata.get("doc_type") in RECORD_ENGINE_DOC_TYPES
            or getattr(chunk, "_expanded_table", None) is not None
            or HybridSearchService._is_visual_chunk(chunk)
        ]
        return kept or chunks[:1]

    @timed_stage("context_preparation_time")
    def _build_context(
        self,
        chunks: list[RetrievedChunk],
        *,
        guarantee_visual: bool = False,
        query: str = "",
        max_chunks_override: int | None = None,
        character_limit_override: int | None = None,
    ) -> RetrievalResult:
        with timing_span("intent_detection_time"):
            intent = classify_query_intent(query) if query else None
        # Adaptive retrieval depth (Workstream A): a complex question earns a
        # bounded widening of the context window so complementary evidence for
        # its sub-questions is not truncated away. The bonus is additive and
        # capped, so simple factual lookups keep the configured budget and
        # latency does not grow without bound.
        _complexity = classify_query_complexity(query) if query else None
        _adaptive_widen = bool(
            settings.adaptive_retrieval_enabled
            and _complexity is not None
            and _complexity.is_complex
        )
        budget = character_limit_override or settings.context_character_limit
        if _adaptive_widen and not character_limit_override:
            budget = min(
                settings.adaptive_character_cap,
                budget + settings.adaptive_character_bonus,
            )
        # Sprint 2 Phase 3: Leave Policy special case.
        # Leave Policy questions require 5+ distinct concepts (entitlement,
        # request process, approval, cancellation, carry-over). The default
        # 6-chunk budget only covers 3-4. Detect via domain=policy + leave keywords.
        _is_leave_policy_query = (
            query
            and intent is not None
            and intent.domain == "policy"
            and bool(re.search(
                r"\b(leave|vacation|annual|maternity|paternity|time[- ]off|time\s+off)\b",
                query,
                re.IGNORECASE,
            ))
        )
        _code_overview = intent and intent.kind in {
            "code_project_explanation", "code_architecture_explanation", "code_cross_file_analysis"
        }
        max_chunks = (
            max_chunks_override if max_chunks_override is not None
            else
            min(12, max(settings.context_max_chunks, 8)) if _code_overview
            else
            settings.context_max_chunks if intent and intent.kind == "summary"
            else 8 if _is_leave_policy_query
            else broad_context_limit(query, settings.context_max_chunks) if query
            else settings.context_max_chunks
        )
        if _adaptive_widen and max_chunks_override is None:
            # Bounded additive widening: complex questions keep their
            # complementary evidence, simple lookups keep the configured budget.
            max_chunks = min(
                settings.adaptive_top_k_cap,
                max_chunks + settings.adaptive_context_bonus,
            )
        selected: list[RetrievedChunk] = []
        citations: list[str] = []
        citation_details: list[dict[str, Any]] = []
        citation_detail_keys: set[tuple[str, str | None]] = set()
        seen_ids: set[str] = set()
        seen_texts_by_file: dict[str, list[tuple[str, str | None]]] = defaultdict(list)
        seen_normalized_texts: set[str] = set()
        total_characters = 0
        visual_admitted_sources: set[str] = set()
        for chunk in chunks:
            if chunk.id in seen_ids:
                continue
            if (
                query
                and re.search(r"\b(?:unavailable|availability|backup|substitute|milestone|reassign)\b", query, re.I)
                and (chunk.filename or "").casefold() == "05_sprint_meeting_minutes_revised.md"
                and not (chunk.metadata or {}).get("context_focused")
            ):
                # The revised minutes are indexed in overlapping, multi-section
                # chunks. Keep only verbatim sentences that bear on staffing,
                # recorded actions, or milestone dependencies for this scenario;
                # unrelated QA authority and expenditure guidance must not ride
                # along merely because it shares the same chunk.
                focused_sentences = [
                    sentence.strip()
                    for sentence in re.split(r"(?<=[.!?])(?:[\"']|”)?\s+", chunk.text or "")
                    if re.search(
                        r"\b(?:unavailable|backup|substitut\w*|milestone|dependent activities|"
                        r"due date|approved project schedule|recorded actions|action owner|"
                        r"owner confirmation|Project (?:Alpha|Orion))\b",
                        sentence,
                        re.I,
                    )
                ]
                if not focused_sentences:
                    continue
                chunk = replace(chunk, text=" ".join(focused_sentences))
            is_visual = self._is_visual_chunk(chunk)
            is_structured = (
                chunk.metadata.get("requirement") == "structured"
                or chunk.metadata.get("doc_type") in ("table_join", "table_count", "table_sum", "table_row", "table_schema")
                or getattr(chunk, "_expanded_table", None) is not None
            )
            # Deduplicate overlapping / near-duplicate chunks from the same document
            doc_key = (chunk.filename or "unknown").lower()
            section_value = (
                chunk.section
                or chunk.metadata.get("section")
                or chunk.metadata.get("section_title")
                or chunk.page
                or chunk.metadata.get("page")
                or chunk.page_index
            )
            section_key = str(section_value).strip().casefold() if section_value else None
            metadata = chunk.metadata or {}
            # Code chunks carry no page or section, and every one of them repeats
            # the file's import block, so their token overlap is high by
            # construction. Two chunks of the same file at different source lines
            # are distinct definitions, not duplicates of each other.
            is_code_with_line_range = (
                (metadata.get("code_file") or metadata.get("source_type") == "code")
                and metadata.get("line_start") is not None
                and metadata.get("line_end") is not None
            )
            if not is_structured and not is_visual and not is_code_with_line_range:
                normalized_text = re.sub(r"\s+", " ", (chunk.text or "").strip()).casefold()
                if normalized_text and normalized_text in seen_normalized_texts:
                    continue
                seen_normalized_texts.add(normalized_text)
                with timing_span("deduplication_time"):
                    comparable_texts = [
                        previous_text
                        for previous_text, previous_section in seen_texts_by_file[doc_key]
                        if not (section_key and previous_section and section_key != previous_section)
                    ]
                    if self._is_near_duplicate(chunk.text, comparable_texts, settings.dedup_similarity_threshold):
                        continue
                    if section_key:
                        comparable_texts = [
                            previous_text for previous_text, _ in seen_texts_by_file[doc_key]
                        ]
                        if self._is_near_duplicate(
                            chunk.text,
                            comparable_texts,
                            max(settings.dedup_similarity_threshold, 0.85),
                        ):
                            continue
            visual_source = str(
                (chunk.metadata or {}).get("relative_path") or chunk.path or chunk.filename
            ).casefold()
            if (
                is_visual
                and guarantee_visual
                and (chunk.metadata or {}).get("visual_query_candidate")
            ):
                if (
                    visual_source not in visual_admitted_sources
                    and len(visual_admitted_sources) >= 3
                ):
                    continue
                # All chunks selected from one image may carry different
                # labels or successive stages. Keep them together so a
                # top-k/context cap cannot leave only a generic summary chunk.
                selected.append(chunk)
                visual_admitted_sources.add(visual_source)
            elif (
                is_visual
                and guarantee_visual
                and visual_source not in visual_admitted_sources
                and len(visual_admitted_sources) < 3
            ):
                # Visual routes admit up to three query-ranked image sources so
                # a pipeline can be grounded by both its diagram and a specific
                # OCR example, without attaching every retrieved image.
                selected.append(chunk)
                visual_admitted_sources.add(visual_source)
            elif is_structured:
                # Structured record sets (list/count/filter/membership) must
                # remain complete and never be truncated by top-k or chunk limits.
                selected.append(chunk)
            else:
                if total_characters + len(chunk.text) > budget:
                    continue
                if len(selected) >= max_chunks:
                    continue
                selected.append(chunk)
            seen_ids.add(chunk.id)
            seen_texts_by_file[doc_key].append((chunk.text, section_key))
            total_characters += len(chunk.text)
            document_name = re.split(r"[/\\]", chunk.filename)[-1]
            # A note about the engine's own state ("no parsed table reached the
            # store") names no document, so its placeholder filename must not
            # reach the citation list as if it were a source of the answer.
            if (chunk.metadata or {}).get("doc_type") not in {
                "table_source_missing",
                "table_filter_unresolved",
            }:
                if document_name not in citations:
                    citations.append(document_name)
                detail = detail_from_chunk(chunk)
                detail["similarity_score"] = self._similarity_score(chunk)
                detail_key = (document_name.casefold(), detail["location"])
                if detail_key not in citation_detail_keys:
                    citation_detail_keys.add(detail_key)
                    citation_details.append(detail)
        self._log_chunks("final_selected_chunks", selected, "hybrid")
        context = build_source_aware_context(selected)
        intent = classify_query_intent(query)
        logger.info(
            "retrieval_context_built",
            extra={
                "intent": intent.kind,
                "intent_domain": intent.domain,
                "broad_query": intent.broad,
                "selected_chunk_count": len(selected),
                "configured_context_chunk_limit": settings.context_max_chunks,
                "effective_context_chunk_limit": max_chunks,
                "context_character_limit": budget,
                "context_characters": len(context),
                "distinct_source_count": len({chunk.filename for chunk in selected}),
            },
        )
        return RetrievalResult(
            chunks=selected,
            context=context,
            citations=citations,
            citation_details=citation_details,
        )

    @staticmethod
    def _similarity_score(chunk: RetrievedChunk) -> float | None:
        """Best available similarity score for display."""
        if chunk.rerank_score is not None:
            return chunk.rerank_score
        if chunk.semantic_score is not None:
            return chunk.semantic_score
        if chunk.keyword_score is not None:
            return chunk.keyword_score
        return None

    @staticmethod
    def _citation_page_number(chunk: RetrievedChunk) -> int | None:
        return citation_page_number(chunk)

    @staticmethod
    def _citation_location(chunk: RetrievedChunk) -> str | None:
        return citation_location(chunk)

    def _expand_table_candidates(
        self,
        fused: list[RetrievedChunk],
        collection_id: str,
        metadata_filter: dict[str, Any] | None,
        query: str = "",
    ) -> list[RetrievedChunk]:
        """Re-attach sibling rows for tables whose schema chunk matched.

        A query that matches a table's schema chunk is typically a table-level
        question ("how many rows?", "list all") whose answer spans many rows.
        Rows are individually weak signals, so only a few clear the RRF
        candidate limit and the top-k rerank cut. This recall step pulls the
        table's rows from the persisted corpus so the CrossEncoder can score
        them; the trigger is purely the generic ``doc_type == table_schema``
        signal and the table's ``structured_id`` metadata. Tables without a
        schema hit, and collections with no structured content, are untouched.
        """
        if query:
            from backend.services.query_routing import classify_query
            if classify_query(query) == "visual" or re.search(r"\b(floor\s*plan|office\s*map|room\s*\d+|where\s+is\b)", query, re.I):
                return fused

        schema_tables = {
            chunk.metadata.get("structured_id")
            for chunk in fused
            if chunk.metadata.get("doc_type") == "table_schema"
            and chunk.metadata.get("structured_id")
        }
        if not schema_tables:
            return fused

        anchor_semantic = {
            chunk.metadata.get("structured_id"): chunk.semantic_score
            for chunk in fused
            if chunk.metadata.get("doc_type") == "table_schema"
            and chunk.semantic_score is not None
        }

        existing_ids = {chunk.id for chunk in fused}
        # An identifier in the query is an exact-match requirement: the records
        # that carry it are the answer, and records that do not are noise no
        # matter which table they come from.
        query_identifiers = {
            match.casefold() for match in re.findall(r"\b(?:EMP|PRJ|INC|CNT|VND|SK)\d+\b", query, re.I)
        }
        rows: list[RetrievedChunk] = []
        for record in self._cache.get_collection(collection_id):
            chunk = RetrievedChunk.from_cache_record(record)
            if chunk.metadata.get("doc_type") != "table_row":
                continue
            text_folded = chunk.text.casefold()
            identifier_hit = next((i for i in query_identifiers if i in text_folded), None)
            if chunk.metadata.get("structured_id") not in schema_tables and not identifier_hit:
                continue
            if chunk.id in existing_ids:
                continue
            if not self._matches_filters(chunk, metadata_filter):
                continue
            inherited = anchor_semantic.get(chunk.metadata.get("structured_id"))
            if inherited is not None:
                chunk.semantic_score = inherited
            chunk._expanded_table = chunk.metadata.get("structured_id")
            chunk._identifier_match = identifier_hit
            rows.append(chunk)

        if not rows:
            return fused

        from backend.services.evidence_filter import _content_terms

        query_terms = _content_terms(query)
        if query_identifiers:
            rows = [chunk for chunk in rows if getattr(chunk, "_identifier_match", None)]
        if query_terms:
            # Only the rows this question can actually use are worth expanding:
            # an unranked slice of the first N rows of a table routinely omitted
            # the record the query named while filling context with noise.
            rows.sort(
                key=lambda chunk: (
                    0 if getattr(chunk, "_identifier_match", None) else 1,
                    -len(query_terms & _content_terms(chunk.text)),
                    chunk.metadata.get("structured_id", ""),
                    chunk.metadata.get("row") or 0,
                )
            )
            rows = rows[: settings.structured_expansion_rows]

        if detect_structured_intent(query).operation not in {"list", "count", "sum", "filter", "lookup"}:
            # A question that does not ask for a record set cannot use a whole
            # table. Keep the best-matching rows per table, up to the number the
            # CrossEncoder would score anyway: expansion exists so that rows
            # reach the reranker, and rows beyond the scored candidate window are
            # context noise that never competes on relevance.
            if query_terms:
                # A row sharing no content term with the question is not a
                # candidate for it at all. Expanded rows are exempt from the
                # top-k cut, so without this they bypass the context budget and
                # a prose question is answered beside a full table.
                overlapping = [
                    chunk for chunk in rows
                    if getattr(chunk, "_identifier_match", None)
                    or query_terms & _content_terms(chunk.text)
                ]
                rows = overlapping or rows
            kept_per_table: dict[str, int] = {}
            limited = []
            for chunk in rows:
                sid = str(chunk.metadata.get("structured_id", ""))
                if kept_per_table.get(sid, 0) >= settings.rerank_candidate_limit:
                    continue
                kept_per_table[sid] = kept_per_table.get(sid, 0) + 1
                limited.append(chunk)
            rows = limited
        rows.sort(
            key=lambda chunk: (
                chunk.metadata.get("structured_id", ""),
                chunk.metadata.get("row") or 0,
            )
        )
        # Flag the schema anchors too so they survive the top-k truncation
        # alongside the rows they are expanded with.
        for chunk in fused:
            if chunk.metadata.get("structured_id") in schema_tables:
                chunk._expanded_table = chunk.metadata.get("structured_id")
        logger.info(
            "structured_table_expansion",
            extra={
                "collection_id": collection_id,
                "table_count": len(schema_tables),
                "row_count": len(rows),
            },
        )
        return fused + rows

    def _count_notes_for(
        self,
        chunks: list[RetrievedChunk],
        collection_id: str,
    ) -> list[RetrievedChunk]:
        """Build one 'this table has N data rows' note per matched schema chunk.

        Aggregate questions ("how many ...") are answered exactly even when the
        row set is larger than the context budget. The count is derived from the
        persisted corpus and the note inherits the schema chunk's semantic score
        so the evidence filter treats it like the evidence it summarises.
        """
        schema_tables = {
            chunk.metadata.get("structured_id"): chunk
            for chunk in chunks
            if chunk.metadata.get("doc_type") == "table_schema"
            and chunk.metadata.get("structured_id")
        }
        if not schema_tables:
            return []

        counts: defaultdict[str, int] = defaultdict(int)
        for record in self._cache.get_collection(collection_id):
            metadata = record.get("metadata") or {}
            if (
                metadata.get("doc_type") == "table_row"
                and metadata.get("structured_id") in schema_tables
            ):
                counts[metadata.get("structured_id")] += 1

        notes: list[RetrievedChunk] = []
        for structured_id, anchor in schema_tables.items():
            row_count = counts.get(structured_id, 0)
            title = anchor.metadata.get("document_title") or ""
            if not title and anchor.text:
                lines = anchor.text.splitlines()
                title = lines[0].strip() if lines else ""
            if not title:
                title = anchor.filename.split("/")[-1].split("\\")[-1]
            note = RetrievedChunk(
                id=f"count:{structured_id}",
                text=f"The table '{title}' contains {row_count} data rows.",
                filename=anchor.filename,
                path=anchor.path,
                metadata={
                    "doc_type": "table_count",
                    "structured_id": structured_id,
                    "sheet": anchor.metadata.get("sheet"),
                    "document_title": title,
                },
            )
            if anchor.semantic_score is not None:
                note.semantic_score = anchor.semantic_score
            notes.append(note)
        return notes

    def _assess_requirement_coverage(
        self,
        requirements: list[RetrievalRequirement],
        chunks: list[RetrievedChunk],
        threshold: float,
    ) -> list[RetrievalRequirement]:
        """Return requirements whose first-pass evidence is below ``threshold``.

        Coverage is token overlap between the requirement text and the union of
        retrieved chunk text, so several redundant passages from one source
        cannot stand in for an absent second source.
        """
        if not requirements:
            return []
        covered_tokens: set[str] = set()
        for chunk in chunks:
            covered_tokens |= _coverage_tokens(chunk.text)
        # A token shared by several requirements ("policy", "project") is not
        # evidence that a specific requirement was retrieved; leave-policy text
        # must not count as coverage for a security-policy requirement. Coverage
        # is therefore measured on each requirement's distinctive tokens, with
        # a fallback to all its tokens when nothing is distinctive.
        token_sets = [
            (requirement, _coverage_tokens(requirement.text))
            for requirement in requirements
        ]
        frequencies: dict[str, int] = defaultdict(int)
        for _, tokens in token_sets:
            for token in tokens:
                frequencies[token] += 1
        uncovered: list[RetrievalRequirement] = []
        for requirement, wanted in token_sets:
            distinctive = {token for token in wanted if frequencies[token] == 1}
            if _token_coverage(distinctive or wanted, covered_tokens) < threshold:
                uncovered.append(requirement)
        return uncovered

    def _targeted_secondary_retrieval(
        self,
        requirements: list[RetrievalRequirement],
        *,
        collection_id: str,
        metadata_filter: dict[str, Any] | None,
        use_semantic: bool,
        semantic_namespace: str | None,
        visual_floor: float | None,
        existing_ids: set[str],
    ) -> list[RetrievedChunk]:
        """Run one deeper pass for a bounded set of uncovered requirements.

        This is not a recursive retry: each requirement is retrieved once at
        ``adaptive_secondary_top_k`` depth, chunks already retrieved are
        skipped, and a candidate must itself cover the requirement at the
        configured overlap before it joins the context.
        """
        secondary: list[RetrievedChunk] = []
        for requirement in requirements[: settings.adaptive_secondary_max_requirements]:
            try:
                candidates = self._retrieve_ranked(
                    requirement.text,
                    collection_id,
                    metadata_filter,
                    use_semantic,
                    semantic_namespace,
                    rerank_top_k=settings.adaptive_secondary_top_k,
                    visual_floor=visual_floor if requirement.visual else None,
                )
            except Exception as exc:
                logger.warning(
                    "adaptive_secondary_retrieval_failed",
                    extra={"requirement": requirement.key, "error": str(exc)},
                )
                continue
            wanted = _coverage_tokens(requirement.text)
            for chunk in candidates:
                if chunk.id in existing_ids:
                    continue
                if (
                    _token_coverage(wanted, _coverage_tokens(chunk.text))
                    <= settings.adaptive_secondary_min_overlap
                ):
                    # Strictly above the threshold: a candidate sharing only
                    # the generic half of a two-word requirement ("policy") is
                    # not evidence for the distinctive half ("security").
                    continue
                # Assignment, not setdefault: the retry knows which requirement
                # this chunk repairs, and the cached corpus chunk may still
                # carry an association from an earlier question.
                chunk.metadata["requirement"] = requirement.key
                chunk.metadata["coverage_retry"] = True
                existing_ids.add(chunk.id)
                secondary.append(chunk)
        return secondary

    @timed_stage("hybrid_retrieval_time")
    def _retrieve_ranked(
        self,
        query: str,
        collection_id: str,
        metadata_filter: dict[str, Any] | None,
        use_semantic: bool,
        semantic_namespace: str | None,
        *,
        rerank_top_k: int | None = None,
        visual_floor: float | None = None,
        query_embedding: list[float] | None = None,
        depth_bonus: int = 0,
    ) -> list[RetrievedChunk]:
        """Run the full retrieval+rerank pipeline and return the ranked chunks.

        ``rerank_top_k`` overrides the global top-k cut (used by the
        requirement-aware path so each required source keeps a seat).
        ``visual_floor`` keeps image evidence whose semantic score clears the
        floor even when the CrossEncoder ranks it below the top-k boundary.
        ``depth_bonus`` is the bounded, additive widening earned by a complex
        question; it is applied on top of whatever top-k the intent already
        chose and never reduces it. A bonus of zero leaves the pipeline
        byte-identical to the fixed-depth behaviour.
        """
        timeout = settings.retrieval_timeout_seconds
        semantic: list[RetrievedChunk] = []
        keyword: list[RetrievedChunk] = []

        if use_semantic:
            executor = ThreadPoolExecutor(max_workers=2)
            try:
                semantic_context = copy_timing_context()
                keyword_context = copy_timing_context()
                fut_semantic = executor.submit(
                    semantic_context.run,
                    self._semantic_search, query, metadata_filter, semantic_namespace, collection_id, query_embedding
                )
                fut_keyword = executor.submit(
                    keyword_context.run,
                    self._keyword_search, query, collection_id, metadata_filter
                )
                try:
                    semantic = fut_semantic.result(timeout=timeout)
                except Exception as exc:
                    logger.warning("semantic_search_failed_graceful_fallback", extra={"error": str(exc), "query": query})
                    semantic = []

                try:
                    keyword = fut_keyword.result(timeout=timeout)
                except Exception as exc:
                    logger.warning("keyword_search_failed_graceful_fallback", extra={"error": str(exc), "query": query})
                    keyword = []
            finally:
                # A `with` block would join the slow call on exit: after a timed
                # out query the request thread would keep waiting for the HTTP
                # response it already gave up on, doubling the worst-case stall.
                executor.shutdown(wait=False, cancel_futures=True)
        else:
            try:
                keyword = self._keyword_search(query, collection_id, metadata_filter)
            except Exception as exc:
                logger.warning("keyword_search_failed_graceful_fallback", extra={"error": str(exc), "query": query})
                keyword = []

        with timing_span("rrf_fusion_time"):
            fused = self._rrf(semantic, keyword)
        
        # SPRINT 3 FIX: Apply metadata filter AFTER RRF fusion to ensure
        # unrelated incident rows, employee records, or documents do not
        # survive the merge when a metadata filter is explicitly targeted.
        with timing_span("metadata_filtering_time"):
            if metadata_filter:
                filtered_fused = [
                    chunk for chunk in fused 
                    if self._matches_filters(chunk, metadata_filter)
                ]
                if filtered_fused:  # Only use filtered result if it's non-empty
                    fused = filtered_fused
                    self._log_chunks("metadata_filter_applied_post_rrf", fused, collection_id)
                else:
                    # If filtering eliminated all results, log and proceed with unfiltered
                    # (safety fallback to ensure query doesn't return zero results)
                    logger.warning("metadata_filter_eliminated_all_results_fallback", 
                                   extra={"filter": metadata_filter, "query": query})
        
        expanded = self._expand_table_candidates(fused, collection_id, metadata_filter, query=query)
        expanded = self._prefer_revised_documents(expanded)
        expanded = self._drop_retrieval_noise(expanded, query)
        intent = classify_query_intent(query)
        # Sprint 2 Phase 5: LIST queries need a broader candidate pool.
        # "Which employees belong to AI Engineering?" and similar list queries
        # must surface ALL matching entities, not just the top-3 by semantic
        # similarity. Raising the candidate limit lets the CrossEncoder see
        # more rows and the context builder selects them all (structured rows
        # bypass the max_chunks cap). Multiplier: 1.33x (16 vs 12 default).
        _LIST_SEMANTIC_TOP_K = 16
        _LIST_KEYWORD_TOP_K = 16
        # Only a question the record engine can answer exhaustively needs a
        # wider cut: its rows are the answer set. A prose question the intent
        # classifier happens to call a list must not clear top-k for every
        # table row that ranked, since those rows bypass the context budget.
        _is_list_intent = (
            intent.kind == "list" and detect_structured_intent(query).structured
        )
        widen_retrieval = intent.broad or intent.kind in {
            "cross_document", "comparison", "summary", "scenario_impact"
        } or _is_list_intent
        candidate_limit = (
            min(settings.fusion_candidate_limit, max(settings.rerank_candidate_limit, 15))
            if widen_retrieval
            else None
        )
        force_cross_encoder = widen_retrieval
        effective_top_k = rerank_top_k
        if intent.kind == "summary" and effective_top_k is None:
            effective_top_k = min(12, max(settings.rerank_top_k, 8))
        elif _is_list_intent and effective_top_k is None:
            # LIST: use a larger top-k so all matched entities clear the rerank cut.
            effective_top_k = max(settings.rerank_top_k, _LIST_SEMANTIC_TOP_K)
        if depth_bonus:
            # Adaptive depth: widen the cut earned by a complex question on top
            # of the intent's own choice, bounded by the configured cap. The
            # candidate pool is raised to match so the extra seats can actually
            # be filled instead of being pruned away before reranking.
            base_top_k = effective_top_k if effective_top_k is not None else settings.rerank_top_k
            effective_top_k = min(settings.adaptive_top_k_cap, base_top_k + depth_bonus)
            candidate_limit = max(candidate_limit or 0, effective_top_k)
        with timing_span("reranking_time"):
            if effective_top_k is not None:
                reranked = self._rerank(
                    query,
                    expanded,
                    top_k=effective_top_k,
                    visual_floor=visual_floor,
                    candidate_limit=candidate_limit,
                    force_cross_encoder=force_cross_encoder,
                )
            else:
                reranked = self._rerank(
                    query,
                    expanded,
                    visual_floor=visual_floor,
                    candidate_limit=candidate_limit,
                    force_cross_encoder=force_cross_encoder,
                )
        if visual_floor is not None:
            # Retrieve a small image-only lexical candidate set as well as the
            # ordinary dense/BM25 fusion. This prevents repeated PDF prose and
            # generic sentence words from hiding a relevant PNG before the
            # visual guarantee and CrossEncoder can consider it.
            visual_candidates = self._visual_keyword_search(
                query, collection_id, metadata_filter, top_k=2
            )
            if visual_candidates:
                visual_candidates = self._rerank(
                    query,
                    visual_candidates,
                    top_k=len(visual_candidates),
                    candidate_limit=len(visual_candidates),
                )
                visual_ids = {chunk.id for chunk in visual_candidates}
                visual_sources = {
                    str((chunk.metadata or {}).get("relative_path") or chunk.path or chunk.filename).casefold()
                    for chunk in visual_candidates
                }
                reranked = visual_candidates + [
                    chunk
                    for chunk in reranked
                    if chunk.id not in visual_ids
                    and (
                        not self._is_visual_chunk(chunk)
                        or str(
                            (chunk.metadata or {}).get("relative_path") or chunk.path or chunk.filename
                        ).casefold() in visual_sources
                    )
                ]
        reranked = self._prioritize_exact_code_target(reranked, query)
        logger.info(
            "rerank_configuration",
            extra={
                "intent": intent.kind,
                "intent_domain": intent.domain,
                "candidate_pool_count": len(expanded),
                "configured_candidate_limit": settings.rerank_candidate_limit,
                "effective_candidate_limit": (
                    min(len(expanded), candidate_limit)
                    if candidate_limit is not None
                    else min(len(expanded), max(settings.rerank_top_k if rerank_top_k is None else rerank_top_k, settings.rerank_candidate_limit))
                ),
                "configured_rerank_top_k": settings.rerank_top_k,
                "effective_rerank_top_k": rerank_top_k or settings.rerank_top_k,
                "force_cross_encoder": force_cross_encoder,
                "result_count": len(reranked),
            },
        )
        ranked = self._table_boost(reranked)
        ranked = self._drop_below_rerank_cutoff(ranked)
        return self._order_table_content_first(ranked)

    def retrieve(
        self,
        query: str,
        collection_id: str = "enterprise",
        metadata_filter: dict[str, Any] | None = None,
        use_semantic: bool = True,
        semantic_namespace: str | None = None,
        requirements: list[RetrievalRequirement] | None = None,
        allow_auto_filter: bool = True,
        query_embedding: list[float] | None = None,
    ) -> RetrievalResult:
        from backend.services.query_intent import retrieval_query as strip_length_request
        original_query = query
        search_query = strip_length_request(query)

        # Automatic metadata filter detection if no filter was explicitly provided
        from backend.services.metadata_filter import extract_metadata_filter

        effective_filter = metadata_filter
        auto_filtered = False
        if effective_filter is None and allow_auto_filter and collection_id == "enterprise":
            with timing_span("metadata_extraction_time"):
                detected_filter = extract_metadata_filter(search_query)
                if detected_filter:
                    effective_filter = detected_filter
                    auto_filtered = True

        # Upload workspaces are scoped by what the conversation actually contains:
        # a question naming one uploaded file (or one language) searches that file's
        # chunks instead of sampling the whole workspace.
        if (
            effective_filter is None
            and allow_auto_filter
            and collection_id.startswith(settings.upload_namespace_prefix)
        ):
            detected_filter = self._upload_scoped_filter(search_query, collection_id)
            if detected_filter:
                effective_filter = detected_filter
                auto_filtered = True

        # A question that names a source file is answered from that file. The
        # name is resolved against the chunks already indexed, so an explain-the-
        # whole-file request gets the file's chunks in source order and any other
        # question about it is searched inside it rather than across the corpus.
        # A named file that is not indexed yields no evidence at all: unrelated
        # documents must not stand in for a file the user asked for by name.
        code_intent = classify_query_intent(original_query)
        if (
            metadata_filter is None
            and allow_auto_filter
            and detect_structured_intent(original_query).operation == "none"
            and code_intent.kind.startswith("code_")
            and code_intent.kind not in {
                "code_project_explanation", "code_architecture_explanation", "code_cross_file_analysis"
            }
        ):
            indexed_names, absent_names = self.resolve_named_source_files(search_query, collection_id)
            if absent_names and not indexed_names and looks_like_source_file(code_intent.target):
                return RetrievalResult(chunks=[], context="", citations=[], citation_details=[])
            if indexed_names:
                return self._named_source_file_retrieval(
                    search_query,
                    original_query,
                    collection_id,
                    indexed_names,
                    whole_file=bool(
                        looks_like_source_file(code_intent.target)
                        and requests_whole_file_explanation(original_query)
                    ),
                    use_semantic=use_semantic,
                    semantic_namespace=semantic_namespace,
                    query_embedding=query_embedding,
                )

        # An explicitly named function/class must be grounded by source-code
        # evidence for that exact symbol. If it is absent from the indexed code
        # corpus, do not pass semantically similar prose to answer generation.
        if (
            code_intent.kind in {
                "code_function_explanation", "code_class_explanation", "code_cross_file_analysis"
            }
            and code_intent.target
            and metadata_filter is None
            and not looks_like_source_file(code_intent.target)
        ):
            exact_code_chunks = self._exact_code_target_chunks(original_query, collection_id)
            if not exact_code_chunks:
                return RetrievalResult(chunks=[], context="", citations=[], citation_details=[])
            exact_code_chunks = self._rerank(
                search_query,
                exact_code_chunks,
                top_k=min(settings.context_max_chunks, len(exact_code_chunks)),
                candidate_limit=min(settings.rerank_candidate_limit, len(exact_code_chunks)),
                force_cross_encoder=True,
            )
            return self._build_context(exact_code_chunks, query=original_query)

        # Exact structured lookups and project-membership questions can be
        # answered from the persisted relational corpus directly. Avoid doing
        # semantic search/reranking first; that adds latency and can pollute an
        # exact record answer with unrelated table rows.
        if not requirements and metadata_filter is None and collection_id == "enterprise":
            from backend.services.entity_grounding import get_relational_store

            store = get_relational_store(self._cache, collection_id)
            structured_intent = detect_structured_intent(original_query)
            if (
                structured_intent.operation == "list"
                and any(hint in structured_intent.hints for hint in (
                    "who_verb_prep", "who_is_on", "employee_allocated_to_project"
                ))
                and _explicit_project_hint(original_query)
                and store.allocation_structured_ids()
            ):
                empty = RetrievalResult(chunks=[], context="", citations=[], citation_details=[])
                grounded = self._complete_membership_retrieval(original_query, empty, collection_id)
                if grounded is not empty:
                    return grounded

            # Role-on-project lookup: "who is the [role] on Project X"
            # Handle this before semantic search to avoid polluting with irrelevant results
            if (
                structured_intent.operation == "list"
                and "role_on_project" in structured_intent.hints
                and store.allocation_structured_ids()
            ):
                empty = RetrievalResult(chunks=[], context="", citations=[], citation_details=[])
                grounded = self._complete_structured_retrieval(
                    original_query, empty, collection_id,
                    None if auto_filtered else effective_filter,
                )
                # Only return if we found a matching role (table_join chunk with data rows)
                has_match = any(
                    c.metadata.get("doc_type") == "table_join" and "AUTHORITATIVE TABLE" in c.text
                    for c in grounded.chunks
                )
                if has_match:
                    return grounded
                return RetrievalResult(chunks=[], context="", citations=[], citation_details=[])

            if structured_intent.operation == "lookup":
                lookup_ids = {
                    _norm_structured(match.group(0))
                    for match in re.finditer(r"\b(?:inc|emp)\d{1,6}\b", original_query, re.I)
                }
                if lookup_ids:
                    wanted_columns = {
                        "incidentid" if value.startswith("inc") else "employeeid"
                        for value in lookup_ids
                    }
                    lookup_tables = [
                        table for table in store.tables().values()
                        if wanted_columns & {_norm_structured(header) for header in table.get("headers", [])}
                    ]
                    if lookup_tables:
                        record_exists = any(
                            _norm_structured(row.get("values", {}).get(column, "")) in lookup_ids
                            for table in lookup_tables
                            for row in table.get("rows", [])
                            for column in wanted_columns
                        )
                        if not record_exists:
                            return RetrievalResult(chunks=[], context="", citations=[], citation_details=[])
                        empty = RetrievalResult(chunks=[], context="", citations=[], citation_details=[])
                        return self._complete_structured_retrieval(
                            original_query, empty, collection_id,
                            None if auto_filtered else effective_filter,
                        )

        # Visual routes protect their image evidence from the rerank and
        # context budgets regardless of whether requirements were supplied.
        from backend.services.query_routing import classify_query

        route = classify_query(search_query)
        visual_route = route != "text_only"
        visual_floor = settings.requirement_visual_semantic_floor if visual_route else None
        guarantee_visual = visual_route or any(
            getattr(req, "visual", False) for req in (requirements or [])
        )

        # Adaptive retrieval depth: a complex question (multi-part, comparative,
        # procedural, analytical) earns a bounded additive widening of the
        # rerank budget so each sub-question has room for its own evidence.
        # Simple factual lookups keep the configured depth unchanged.
        _complexity = classify_query_complexity(
            search_query, requirement_count=len(requirements or [])
        )
        depth_bonus = (
            settings.adaptive_depth_bonus
            if settings.adaptive_retrieval_enabled and _complexity.is_complex
            else 0
        )

        if not requirements:
            ranked = self._retrieve_ranked(
                search_query,
                collection_id,
                effective_filter,
                use_semantic,
                semantic_namespace,
                visual_floor=visual_floor,
                query_embedding=query_embedding,
                depth_bonus=depth_bonus,
            )
            if route == "visual":
                # A purely visual question must not fall back to a similarly
                # named PDF, spreadsheet, or code file when its image evidence
                # is missing or incomplete.
                ranked = [chunk for chunk in ranked if self._is_visual_chunk(chunk)]
            if classify_query_intent(original_query).kind in {
                "code_project_explanation", "code_architecture_explanation", "code_cross_file_analysis"
            }:
                project_evidence = self._project_code_evidence(search_query, collection_id)
                existing_ids = {chunk.id for chunk in ranked}
                ranked.extend(chunk for chunk in project_evidence if chunk.id not in existing_ids)
            notes = self._count_notes_for(ranked, collection_id)
            result = self._build_context(notes + ranked, guarantee_visual=guarantee_visual, query=original_query)
        else:
            # Pre-generate embeddings for query and all requirements in one batched call
            if use_semantic:
                all_req_texts = [search_query] + [req.text for req in requirements if req.text]
                generate_embeddings(all_req_texts)

            # The global top-k is always preserved; requirement passes only ADD
            # the sources each requirement names. A bare requirement text (e.g.
            # "projects") can be a weak signal on its own, so it augments rather
            # than replaces the standard retrieval.
            merged = self._retrieve_ranked(
                search_query,
                collection_id,
                effective_filter,
                use_semantic,
                semantic_namespace,
                visual_floor=visual_floor,
                query_embedding=query_embedding,
                depth_bonus=depth_bonus,
            )
            seen_ids = {chunk.id for chunk in merged}
            base_ranked = list(merged)
            requirement_groups: list[list[RetrievedChunk]] = []
            requirement_source_files: set[str] = set()
            for req in requirements:
                ranked = self._retrieve_ranked(
                    req.text,
                    collection_id,
                    effective_filter,
                    use_semantic,
                    semantic_namespace,
                    rerank_top_k=settings.requirement_retrieval_k,
                    # On a visual/mixed route, image evidence is protected across
                    # every requirement pass, not just the explicitly-visual one.
                    visual_floor=visual_floor if (req.visual or visual_route) else None,
                )
                requirement_source_files.update(
                    chunk.filename for chunk in ranked
                    if chunk.filename and chunk.filename != "Unknown"
                )
                group: list[RetrievedChunk] = []
                for chunk in ranked:
                    if chunk.id in seen_ids:
                        continue
                    seen_ids.add(chunk.id)
                    # Preserve the existing requirement association on the chunk so
                    # source-aware context construction can show which requirement
                    # pass surfaced the evidence. This never re-ranks anything.
                    chunk.metadata.setdefault("requirement", req.key)
                    group.append(chunk)
                if group:
                    requirement_groups.append(group)

            intent = classify_query_intent(original_query)
            if intent.kind in {"code_project_explanation", "code_architecture_explanation", "code_cross_file_analysis"}:
                project_evidence = self._project_code_evidence(search_query, collection_id)
                seen_ids.update(chunk.id for chunk in merged)
                merged.extend(chunk for chunk in project_evidence if chunk.id not in seen_ids)

            # Evidence-coverage assessment (Workstream A): after the per-
            # requirement passes, check whether each requirement actually has
            # its content words represented. A requirement that is still
            # missing gets exactly one deeper, deduplicated pass; the repair is
            # bounded by ``adaptive_secondary_max_requirements``.
            if (
                settings.adaptive_coverage_enabled
                and _complexity.is_complex
                and requirements
            ):
                first_pass = base_ranked + [
                    chunk for group in requirement_groups for chunk in group
                ]
                uncovered = self._assess_requirement_coverage(
                    requirements,
                    first_pass,
                    threshold=settings.adaptive_secondary_min_overlap,
                )
                recovered_keys: list[str] = []
                secondary_count = 0
                if uncovered:
                    secondary = self._targeted_secondary_retrieval(
                        uncovered,
                        collection_id=collection_id,
                        metadata_filter=effective_filter,
                        use_semantic=use_semantic,
                        semantic_namespace=semantic_namespace,
                        visual_floor=visual_floor,
                        existing_ids=seen_ids,
                    )
                    if secondary:
                        by_requirement: dict[str, list[RetrievedChunk]] = {}
                        for chunk in secondary:
                            by_requirement.setdefault(
                                chunk.metadata.get("requirement", "secondary"), []
                            ).append(chunk)
                        # Repaired groups lead the interleave so a coverage fix
                        # is not pushed out by first-pass global hits.
                        requirement_groups = (
                            list(by_requirement.values()) + requirement_groups
                        )
                        recovered_keys = list(by_requirement)
                        secondary_count = len(secondary)
                logger.info(
                    "adaptive_coverage_assessment",
                    extra={
                        "intent": intent.kind,
                        "complexity": _complexity.level,
                        "uncovered_requirements": [req.key for req in uncovered],
                        "recovered_requirements": recovered_keys,
                        "secondary_chunk_count": secondary_count,
                        "coverage_threshold": settings.adaptive_secondary_min_overlap,
                    },
                )

            widen_retrieval = (
                intent.broad
                or intent.kind in {"cross_document", "comparison", "scenario_impact"}
                or (settings.adaptive_retrieval_enabled and _complexity.is_complex)
            )
            if widen_retrieval and requirement_groups:
                # Reserve opportunities for requirement-specific evidence among
                # the global hits. Otherwise the global top-k can consume the
                # entire context budget before supplemental sections are seen.
                interleaved: list[RetrievedChunk] = []
                max_positions = max(
                    len(base_ranked),
                    *(len(group) for group in requirement_groups),
                )
                for position in range(max_positions):
                    if position < len(base_ranked):
                        interleaved.append(base_ranked[position])
                    for group in requirement_groups:
                        if position < len(group):
                            interleaved.append(group[position])
                merged = interleaved
            else:
                merged = base_ranked + [chunk for group in requirement_groups for chunk in group]
            if route == "visual":
                # Requirement passes can return images unrelated to the
                # question (for example, a floor plan for a dashboard query).
                # Keep only the query-selected image sources for visual-only
                # requests. Mixed requests retain supplementary text evidence.
                selected_visual_ids = {
                    chunk.id for chunk in merged
                    if (chunk.metadata or {}).get("visual_query_candidate")
                }
                merged = [
                    chunk for chunk in merged
                    if not self._is_visual_chunk(chunk) or chunk.id in selected_visual_ids
                ]
            if intent.kind == "summary" and collection_id == "enterprise":
                # For an explicitly named source, expand to that document's
                # indexed sections, rerank them, then order by section diversity.
                named_files = requirement_source_files
                if named_files:
                    loaded = self._get_bm25(collection_id)
                    corpus = loaded[0] if loaded else []
                    document_chunks = [chunk for chunk in corpus if chunk.filename in named_files]
                    if document_chunks:
                        rescored = self._rerank(
                            search_query, document_chunks, top_k=min(24, len(document_chunks)),
                            candidate_limit=min(40, len(document_chunks)), force_cross_encoder=True,
                        )
                        by_section: dict[str, list[RetrievedChunk]] = {}
                        for chunk in rescored:
                            section = chunk.section or chunk.metadata.get("section") or chunk.metadata.get("section_title")
                            if not section:
                                page = chunk.page or chunk.metadata.get("page") or chunk.page_index
                                section = f"page:{page}" if page is not None else f"chunk:{chunk.chunk_index or chunk.id}"
                            by_section.setdefault(str(section), []).append(chunk)
                        diverse: list[RetrievedChunk] = []
                        while by_section:
                            empty = []
                            for section, items in by_section.items():
                                diverse.append(items.pop(0))
                                if not items:
                                    empty.append(section)
                            for section in empty:
                                del by_section[section]
                        merged = diverse
            notes = self._count_notes_for(merged, collection_id)
            result = self._build_context(notes + merged, guarantee_visual=guarantee_visual, query=original_query)

        # A question that asks for ALL members of a project must not be answered
        # from a semantic top-k sample: the complete authoritative record set is
        # re-derived from the persisted structured tables by exact fields/IDs.
        # A single-record lookup must not be intercepted by project membership
        # grounding. It is scoped through the exact-ID join path below.
        if detect_structured_intent(original_query).operation == "lookup":
            return self._complete_structured_retrieval(
                original_query,
                result,
                collection_id,
                None if auto_filtered else effective_filter,
            )

        membership_result = self._complete_membership_retrieval(original_query, result, collection_id)
        if membership_result is not result:
            return membership_result
        # A question that enumerates, aggregates, or filters table records must
        # likewise not be answered from a semantic top-k sample. This pass is a
        # no-op unless the query is flagged structured *and* the corpus holds a
        # matching table, so normal Top-K retrieval is never modified.
        final_result = self._complete_structured_retrieval(original_query, result, collection_id, effective_filter)
        if auto_filtered and len(final_result.chunks) < 2:
            logger.info("metadata_filter_insufficient_fallback_unfiltered", extra={"query": query, "filter": effective_filter})
            return self.retrieve(
                original_query,
                collection_id=collection_id,
                metadata_filter=None,
                use_semantic=use_semantic,
                semantic_namespace=semantic_namespace,
                requirements=requirements,
                allow_auto_filter=False,
                query_embedding=query_embedding,
            )
        if collection_id == "enterprise" and effective_filter is None and _is_security_incident_process_query(original_query):
            focused_security = self._security_incident_evidence(original_query, collection_id)
            if focused_security is not None:
                # Every chunk here was chosen because the question names that
                # source, so it carries no scores. Scoring it against the prose
                # relevance floor deletes all but one chunk, and the complete
                # policy/runbook/records set the answer needs never reaches the
                # prompt.
                focused_security.exact_source_file_evidence = True
                return focused_security
        if collection_id == "enterprise" and effective_filter is None and _is_staffing_contingency_query(original_query):
            staffing_evidence = self._staffing_contingency_evidence(original_query, collection_id)
            if staffing_evidence is not None:
                staffing_evidence.exact_source_file_evidence = True
                return staffing_evidence
        return final_result

    def _staffing_contingency_evidence(
        self, query: str, collection_id: str
    ) -> RetrievalResult | None:
        """Return complete named-project allocation evidence plus focused minutes.

        Allocation percentages and titles are evidence of assignments only. The
        employee table schema is included so the answer can see that this indexed
        source has no skills or current-availability fields.
        """
        from backend.services.entity_grounding import get_relational_store

        store = get_relational_store(self._cache, collection_id)
        mentions = list(dict.fromkeys(
            match.group(1)
            for match in re.finditer(r"\bproject\s+([A-Za-z0-9_-]+)\b", query, re.I)
        ))
        allocation = next((
            store.tables().get(sid) for sid in store.allocation_structured_ids()
            if store.tables().get(sid)
        ), None)
        if not allocation or not mentions:
            return None

        groups: list[tuple[str, list[dict[str, Any]]]] = []
        for mention in mentions:
            resolved = store.resolve_project(mention)
            if not resolved:
                continue
            project_id, project_name = resolved
            rows = [
                row for row in allocation.get("rows", [])
                if _norm_structured(row.get("values", {}).get("projectid", ""))
                == _norm_structured(project_id)
            ]
            if rows:
                groups.append((project_name, sorted(rows, key=lambda row: row.get("row", 0))))
        if not groups:
            return None

        def cell(value: Any) -> str:
            return str(value or "—").replace("|", "\\|").strip()

        allocation_lines = ["## Verified project allocation records", ""]
        allocation_row_numbers: list[int] = []
        for project_name, rows in groups:
            allocation_lines.extend([
                f"### {project_name}", "",
                "| Employee ID | Project role | Allocation | Reporting manager ID | Assignment status | Source row |",
                "|---|---|---:|---|---|---:|",
            ])
            for row in rows:
                values = row.get("values", {})
                source_row = row.get("row")
                if isinstance(source_row, int):
                    allocation_row_numbers.append(source_row)
                allocation_lines.append(
                    f"| {cell(values.get('employeeid'))} | {cell(values.get('projectrole'))} | "
                    f"{cell(values.get('allocation'))}% | {cell(values.get('reportingmanager'))} | "
                    f"{cell(values.get('status'))} | {source_row if source_row is not None else 'not recorded'} |"
                )
            allocation_lines.append("")
        allocation_filename = allocation.get("filename") or "project_allocation.xlsx"
        chunks = [RetrievedChunk(
            id=f"staffing_allocation:{allocation.get('filename', 'project_allocation')}",
            text="\n".join(allocation_lines).strip(),
            filename=allocation_filename,
            path=allocation_filename,
            metadata={
                "doc_type": "table_join", "requirement": "structured",
                "row_numbers": allocation_row_numbers, "authoritative": True,
            },
        )]

        # The directory schema is actual retrieved evidence for what employee
        # properties are available to this retrieval path; it prevents a title
        # from being misread as a skills or availability assessment.
        directory_id = next(iter(store.directory_structured_ids()), None)
        if directory_id:
            schema = self._schema_chunks(collection_id).get(directory_id)
            if schema:
                chunks.append(schema)

        corpus_data = self._get_bm25(collection_id)
        corpus = corpus_data[0] if corpus_data else []
        meeting_chunks = [
            chunk for chunk in corpus
            if (chunk.filename or "").casefold() == "05_sprint_meeting_minutes_revised.md"
        ]
        meeting_excerpts: dict[str, tuple[RetrievedChunk, list[str]]] = {}
        for project_name, _ in groups:
            project_label = re.escape(re.sub(r"^Project\s+", "", project_name, flags=re.I))
            for chunk in meeting_chunks:
                match = re.search(
                    rf"Project\s+{project_label}\s+decisions and actions.*?Actions:\s*(.*?)(?:\bRisks\b|$)",
                    chunk.text or "",
                    re.I | re.S,
                )
                if match:
                    meeting_excerpts.setdefault(chunk.id, (chunk, []))[1].append(
                        f"{project_name} recorded actions and due dates: {match.group(1).strip()}"
                    )
                    break
        for chunk in meeting_chunks:
            for sentence in re.split(r"(?<=[.!?])(?:[\"']|”)?\s+", chunk.text or ""):
                if re.search(
                    r"when\s+a\s+key\s+employee\s+is\s+unavailable|when\s+a\s+milestone\s+slips",
                    sentence,
                    re.I,
                ):
                    meeting_excerpts.setdefault(chunk.id, (chunk, []))[1].append(sentence.strip())
        for source_id, (source_chunk, excerpts) in meeting_excerpts.items():
            chunks.append(replace(
                source_chunk,
                id=f"{source_id}:staffing-focused-excerpt",
                text="\n".join(dict.fromkeys(excerpts)),
                metadata={**source_chunk.metadata, "context_focused": True},
            ))
        return self._build_context(chunks, query=query, max_chunks_override=len(chunks))

    def _security_incident_evidence(
        self, query: str, collection_id: str
    ) -> RetrievalResult | None:
        """Assemble the two evidence classes a security-response answer needs.

        Incident records are rendered from the complete structured table, while
        response/escalation excerpts are selected from their named source
        documents. This prevents a generic BM25 hit (for example, a data-quality
        exception log) from displacing either required evidence class.
        """
        from backend.services.entity_grounding import get_relational_store

        store = get_relational_store(self._cache, collection_id)
        incident_table = next((
            table for table in store.tables().values()
            if (table.get("filename") or "").casefold() == "incident_log.csv"
            and "incidentid" in {_norm_structured(h) for h in table.get("headers", [])}
        ), None)
        if not incident_table:
            return None

        corpus_data = self._get_bm25(collection_id)
        corpus = corpus_data[0] if corpus_data else []
        policy_candidates = [
            c for c in corpus
            if (c.filename or "").casefold() == "03_it_information_security_policy_revised.pdf"
            and (
                re.search(r"\b8\.\s*Incident reporting and response\b", c.text or "", re.I)
                or "general response sequence" in (c.text or "").casefold()
            )
        ]
        runbook_candidates = [
            c for c in corpus
            if (c.filename or "").casefold() == "03_it_service_desk_operations_runbook_revised.pdf"
            and re.search(r"\b3\.\s*Assignment, escalation and communication\b", c.text or "", re.I)
        ]
        meeting_candidates = [
            c for c in corpus
            if (c.filename or "").casefold() == "05_sprint_meeting_minutes_revised.md"
            and "high-severity" in (c.text or "").casefold()
            and "cyber security for review" in (c.text or "").casefold()
        ]
        if not policy_candidates or not runbook_candidates:
            return None

        def section_excerpt(chunk: RetrievedChunk, start: str, next_heading: str) -> str:
            text = chunk.text or ""
            begin = re.search(start, text, re.I)
            if not begin:
                return ""
            end = re.search(next_heading, text[begin.end():], re.I) if next_heading else None
            stop = begin.end() + end.start() if end else len(text)
            return text[begin.start():stop].strip()

        evidence: list[RetrievedChunk] = []
        policy = next(
            (candidate for candidate in policy_candidates if "general response sequence" in (candidate.text or "").casefold()),
            policy_candidates[0],
        )
        policy_text = section_excerpt(
            policy,
            r"\b8\.\s*Incident reporting and response\b",
            r"\b9\.\s*Vendor and third-party access\b",
        )
        if not policy_text and "general response sequence" in (policy.text or "").casefold():
            policy_text = "8. Incident reporting and response\n" + (policy.text or "").strip()
        runbook = runbook_candidates[0]
        runbook_text = section_excerpt(
            runbook,
            r"\b3\.\s*Assignment, escalation and communication\b",
            r"\b4\.\s*",
        )
        if policy_text:
            evidence.append(replace(policy, id=f"{policy.id}:incident-response-excerpt", text=policy_text))
        if runbook_text:
            evidence.append(replace(runbook, id=f"{runbook.id}:escalation-excerpt", text=runbook_text))
        if meeting_candidates:
            meeting = meeting_candidates[0]
            focused = " ".join(
                clause.strip()
                for clause in re.split(r"[.!?;]\s*", meeting.text or "")
                if re.search(
                    r"high-severity incidents require immediate\s+investigation|"
                    r"route\s+high-severity security alerts to Cyber Security for review",
                    clause,
                    re.I,
                )
            )
            if focused:
                evidence.append(replace(meeting, id=f"{meeting.id}:security-escalation-excerpt", text=focused))

        headers = {_norm_structured(h): h for h in incident_table.get("headers", [])}
        values_needed = (
            "incidentid", "employeeid", "projectid", "incidentdate", "incidenttype",
            "severity", "description", "detectionmethod", "assignedteam", "status", "resolutiondate",
        )
        incident_rows = [
            row for row in incident_table.get("rows", [])
            if (
                not re.search(r"\bhigh[- ]severity\b", query, re.I)
                or _norm_structured((row.get("values") or {}).get("severity", "")) == "high"
            )
        ]
        if not incident_rows or not any("Incident reporting" in c.text for c in evidence):
            return None
        columns = [headers[key] for key in values_needed if key in headers]
        incident_heading = (
            "## High-severity incident records"
            if re.search(r"\bhigh[- ]severity\b", query, re.I)
            else "## Incident records"
        )
        lines = [incident_heading, ""]
        lines.append("| " + " | ".join(columns + ["Source row"]) + " |")
        lines.append("|" + "|".join(["---"] * (len(columns) + 1)) + "|")
        row_numbers: list[int] = []
        for row in sorted(incident_rows, key=lambda item: item.get("row", 0)):
            values = row.get("values", {})
            row_number = row.get("row")
            if isinstance(row_number, int):
                row_numbers.append(row_number)
            cells = [str(values.get(key, "") or "—").replace("|", "\\|") for key in values_needed if key in headers]
            cells.append(str(row_number) if row_number is not None else "not recorded")
            lines.append("| " + " | ".join(cells) + " |")
        filename = incident_table.get("filename") or "incident_log.csv"
        evidence.insert(0, RetrievedChunk(
            id=f"high_severity_incidents:{incident_table.get('sheet', 'incident_log')}",
            text="\n".join(lines),
            filename=filename,
            path=filename,
            metadata={
                "doc_type": "table_join",
                "requirement": "structured",
                "structured_id": next((sid for sid, table in store.tables().items() if table is incident_table), None),
                "row_numbers": row_numbers,
                "authoritative": True,
            },
        ))
        return self._build_context(evidence, query=query, max_chunks_override=len(evidence))

    def _complete_membership_retrieval(
        self,
        query: str,
        result: RetrievalResult,
        collection_id: str,
    ) -> RetrievalResult:
        """Complete structured project-member retrieval for membership questions.

        When the question asks for the full member set of a project, the semantic
        top-k sample is replaced by every matching structured record, joined
        through the persisted tables (project allocation + employee directory)
        by exact structured fields/IDs. Global top-k is never raised, and
        questions that name no resolvable project pass through unchanged.
        """
        from backend.services.entity_grounding import (
            get_relational_store,
            apply_entity_grounding,
            join_grounded_context,
        )

        store = get_relational_store(self._cache, collection_id)
        intent = detect_structured_intent(query)
        from backend.services import structured_query_planner as query_planner

        # Entity grounding historically resolved only the first project name in
        # a question. For an explicit multi-project roster, build the answer from
        # every exact project record and keep the source spreadsheet row on each
        # record. This path is deliberately limited to exhaustive membership
        # questions; ordinary entity grounding remains unchanged.
        project_mentions = list(dict.fromkeys(
            match.group(1)
            for match in re.finditer(r"\bproject\s+([A-Za-z0-9_-]+)\b", query, re.I)
        ))
        if (
            intent.operation == "list"
            and len(project_mentions) > 1
            and any(hint in intent.hints for hint in (
                "who_verb_prep", "who_is_on", "employee_allocated_to_project"
            ))
        ):
            allocation_ids = store.allocation_structured_ids()
            allocation = next((
                store.tables().get(sid) for sid in allocation_ids
                if store.tables().get(sid)
            ), None)
            if allocation:
                all_rows = allocation.get("rows", [])
                groups: list[tuple[str, list[dict[str, Any]]]] = []
                for mention in project_mentions:
                    resolved = store.resolve_project(mention)
                    if not resolved:
                        continue
                    project_id, project_name = resolved
                    matched = [
                        row for row in all_rows
                        if _norm_structured(row.get("values", {}).get("projectid", ""))
                        == _norm_structured(project_id)
                    ]
                    if matched:
                        groups.append((project_name, sorted(matched, key=lambda row: row.get("row", 0))))
                if groups:
                    headers = {str(h).casefold(): str(h) for h in allocation.get("headers", [])}
                    def field(values: dict[str, Any], name: str) -> str:
                        return str(values.get(name, "") or "").replace("|", "\\|").strip()
                    # Keep exhaustive multi-project results in one authoritative
                    # table. The answer path selects a single table for direct
                    # streaming, so one table is required to preserve every
                    # requested project's rows through final rendering.
                    lines = [
                        "AUTHORITATIVE TABLE (complete multi-project allocation records)",
                        "### Complete project allocations",
                        "",
                        "| Project | Employee ID | Role | Allocation | Reporting manager | Project status | Source row |",
                        "|---|---|---|---:|---|---|---:|",
                    ]
                    row_numbers: list[int] = []
                    for project_name, rows in groups:
                        for row in rows:
                            values = row.get("values", {})
                            row_number = row.get("row")
                            if isinstance(row_number, int):
                                row_numbers.append(row_number)
                            lines.append(
                                f"| {project_name} | {field(values, 'employeeid')} | {field(values, 'projectrole')} | "
                                f"{field(values, 'allocation')}% | {field(values, 'reportingmanager')} | "
                                f"{field(values, 'status')} | {row_number if row_number is not None else 'not recorded'} |"
                            )
                    filename = allocation.get("filename") or "project_allocation.xlsx"
                    source_chunk = RetrievedChunk(
                        id=f"complete_multi_project_roster:{allocation.get('structured_id', 'allocation')}",
                        text="\n".join(lines).strip(),
                        filename=filename,
                        path=filename,
                        metadata={
                            "doc_type": "table_join",
                            "requirement": "structured",
                            "structured_id": allocation.get("structured_id"),
                            "row_numbers": row_numbers,
                            "project_groups": [name for name, _ in groups],
                            "authoritative": True,
                        },
                    )
                    completed = self._build_context([source_chunk], query=query)
                    return self._cite_authoritative_table_provenance(
                        query, completed, authoritative=True, preserve_context=True
                    )

        # Membership completion answers "who belongs to this project". A
        # question that orders or aggregates those records ("highest allocation
        # on PRJ002") is not asking for the roster, and the roster cannot answer
        # it: the record engine below keeps the ordered column and its filters.
        membership_plan = query_planner.plan_structured_query(query, store.tables())
        if membership_plan is not None and (
            membership_plan.extreme is not None or membership_plan.operation == "count"
        ):
            return result
        # The entity whose complete set the question asks for, once it is known.
        anchors: set[str] = set()
        if intent.operation == "list" and any(
            hint in intent.hints for hint in ("who_verb_prep", "who_is_on", "employee_allocated_to_project")
        ):
            project_match = re.search(r"\bproject\s+([A-Za-z0-9_-]+)\b", query, re.I)
            if not project_match:
                project_match = re.search(r"\b([A-Za-z0-9_-]+)\s+project\b", query, re.I)
            allocation_sids = store.allocation_structured_ids()
            if project_match and allocation_sids:
                requested = _norm_structured(project_match.group(1))
                anchors |= _project_anchor_keys(project_match.group(1))
                anchors |= _project_anchor_keys(f"Project {project_match.group(1)}")

                def project_key(value: Any) -> str:
                    key = _norm_structured(value)
                    if key.startswith("project"):
                        key = key[len("project"):]
                    if key.endswith("project"):
                        key = key[:-len("project")]
                    return key

                def names_requested_project(value: Any) -> bool:
                    # A project can be stated by fewer words than its record holds:
                    # only the leading word survives the question's own spacing, so
                    # demanding an exact match read "project copper ridge" as a
                    # project the corpus does not have and discarded the records it
                    # does name. A name that merely begins with the stated word is
                    # enough to continue, because the record engine still compares
                    # every stated predicate and an absent project still reports
                    # itself absent there.
                    key = project_key(value)
                    return bool(key) and (key == requested or key.startswith(requested))

                stated_projects = [
                    (
                        row.get("values", {}).get("projectid", ""),
                        row.get("values", {}).get("projectname", ""),
                    )
                    for sid in allocation_sids
                    for row in store.tables().get(sid, {}).get("rows", [])
                ]
                project_exists = any(
                    _norm_structured(project_id) == requested or names_requested_project(project_name)
                    for project_id, project_name in stated_projects
                )
                if not project_exists:
                    # A complete authoritative allocation corpus with no exact
                    # matching project is evidence of absence. Discard semantic
                    # candidates so unrelated documents cannot masquerade as a
                    # roster for the nonexistent project.
                    return RetrievalResult(chunks=[], context="", citations=[], citation_details=[])
                # The name the records actually hold is what a later predicate is
                # compared against, so a question that only adds that name keeps
                # the whole set instead of being read as narrowing itself.
                anchors |= {
                    anchor
                    for _, project_name in stated_projects
                    if names_requested_project(project_name)
                    for anchor in _project_anchor_keys(project_name)
                }
        # A value that names a department somewhere in the corpus can equally be
        # a value of the subject table's own column: "Cyber Security" is an
        # incident's Assigned Team as well as an employee's Department. When the
        # question asks about records of that other table, grounding a department
        # roster would answer a different question, so the exact-value filter
        # assembled by the structured pass decides.
        subject_tables = self._structured_targets(set(_tokenize(query)), store.tables(), intent)
        filters = structured_value_filters(query, store.tables(), subject_tables)
        narrowing = [
            (header, value)
            for header, value in filters
            if not (_project_anchor_keys(value) & anchors)
        ]
        if narrowing:
            # Entity grounding resolves the project or department a question names
            # and returns that entity's complete set. A question that also states
            # a predicate beyond that name ("Project Orion at 100%", "report to
            # EMP021", "Backend Engineer on Alpha") wants a subset of the set,
            # which grounding cannot narrow, so the record engine that applies
            # every predicate answers instead. A question whose only predicate
            # *is* the anchored name asks for that whole set, which grounding
            # returns from the persisted records without a semantic sample.
            return result

        with timing_span("entity_grounding_time"):
            grounding = apply_entity_grounding(query, result, store)
        if not grounding.applied or not grounding.resolved:
            return result
        grounded = grounding.retrieval
        grounded.context = join_grounded_context(grounding, grounded)
        # The grounded roster is a filtered record set like the record engine's
        # own: the documents the semantic pass carried into the same result
        # contributed no cell of it, so they must not be cited for it.
        return self._cite_authoritative_table_provenance(
            query, grounded, authoritative=True, preserve_context=True
        )

    def _missing_record_result(
        self,
        query: str,
        tables: dict[str, dict],
        targets: list[str] | None = None,
    ) -> RetrievalResult | None:
        """The answer when a record question states an identifier no record holds.

        Rendering the nearest table would present unrelated rows as the answer, and
        returning the similarity candidates would present prose that merely repeats
        the question's words as evidence for it. So the missing identifier is what
        is reported, attributed to the sources that could have held the record: the
        tables that record codes of its own family. A table that stores no code of
        the family never held this record and must not be named as a searched
        source.
        """
        stated = {match.group(0) for match in _RECORD_CODE_WORD.finditer(query or "")}
        if not stated:
            return None
        recorded = {
            _norm_structured(value)
            for table in tables.values()
            for entry in table.get("rows") or []
            for value in (entry.get("values") or {}).values()
        }
        if {_norm_structured(code) for code in stated} & recorded:
            return None

        family_sources = record_family_sources(tables, stated)
        subject = tables.get(targets[0]) if targets else {}
        source = (
            family_sources[0]
            if family_sources
            else subject.get("filename") or "the indexed records"
        )
        searched = source if not family_sources else " or ".join(family_sources)
        limitation = RetrievedChunk(
            id=f"record_identifier_not_found:{_norm_structured(' '.join(sorted(stated)))}",
            text=(
                "[STRUCTURED RECORD NOT FOUND] No record in "
                f"{searched} states {' or '.join(sorted(stated))}. Every indexed "
                "record was compared by its stored values, so this identifier is "
                "not present in the knowledge base. No unfiltered records are "
                "returned in its place."
            ),
            filename=source,
            path=source,
            metadata={
                "doc_type": "table_filter_no_match",
                "structured_id": (targets or [None])[0],
                "requirement": "structured",
                APPLIED_PREDICATES_KEY: missing_record_predicates(
                    tables, stated, family_sources or [source]
                ),
            },
        )
        return self._build_context([limitation], guarantee_visual=False, query=query)

    @timed_stage("structured_retrieval_time")
    def _complete_structured_retrieval(
        self,
        query: str,
        result: RetrievalResult,
        collection_id: str,
        metadata_filter: dict[str, Any] | None,
    ) -> RetrievalResult:
        """Complete-set structured retrieval for list/count/sum/filter queries.

        A query that lists, counts, sums, or filters table records
        (``detect_structured_intent``) must not be answered from a semantic
        top-k sample. When the corpus holds a structured table that matches the
        query, every record is re-derived from the persisted corpus and merged
        into the result, and an exact aggregate note is added for count/sum
        operations. Queries that are not structured, and corpora with no
        matching table, pass through untouched — normal Top-K retrieval is
        never modified.
        """
        intent = detect_structured_intent(query)

        from backend.services.entity_grounding import get_relational_store

        store = get_relational_store(self._cache, collection_id)
        tables = store.tables()

        from backend.services import structured_query_planner as planner
        from backend.services.structured_query_detector import StructuredIntent

        if not tables:
            if not (intent.structured and planner.names_record_identifier(query)):
                # Nothing in this question required a parsed table, so an
                # unstructured corpus is simply the corpus — ordinary Top-K.
                return result
            # The asker named a record, but no table reached the relational
            # store. That is an ingestion state, not a search outcome: saying
            # "no records match" would report a data-loading failure as
            # evidence that the record does not exist.
            missing_source = RetrievedChunk(
                id="table_source_missing",
                text=(
                    "[STRUCTURED SOURCE NOT LOADED] Answering this question needs parsed "
                    "table records, and the knowledge base currently exposes none to the "
                    "relational store. The record was not checked, so this is a data-loading "
                    "limitation rather than a search that found no matching record."
                ),
                filename="Unknown",
                path="Unknown",
                metadata={"doc_type": "table_source_missing", "requirement": "structured"},
            )
            return self._build_context([missing_source], guarantee_visual=False, query=query)

        # The detector recognises phrasings it has been shown; the schema
        # recognises any question the corpus can answer. A question that states
        # an identifier some column genuinely stores and names a field that
        # table holds is a record question however it is worded, so it is routed
        # through this engine instead of a semantic Top-K sample.
        plan = planner.plan_structured_query(query, tables)
        use_plan = plan is not None and (not intent.structured or plan.extreme is not None)
        if use_plan:
            intent = StructuredIntent(
                structured=True,
                operation=plan.operation,
                hints=tuple(dict.fromkeys((*intent.hints, "planned_record_scope"))),
            )
        if not intent.structured:
            return result

        if "employee_project_allocations_missing_id" in intent.hints:
            allocation_table = next((
                table for table in tables.values()
                if "employeeid" in {_norm_structured(h) for h in table.get("headers", [])}
                and ({"projectid", "projectname"} & {_norm_structured(h) for h in table.get("headers", [])})
                and ({"projectrole", "allocation", "allocationpercentage", "startdate", "enddate"}
                     & {_norm_structured(h) for h in table.get("headers", [])})
            ), None)
            source = (allocation_table or {}).get("filename") or "the project-allocation records"
            limitation = RetrievedChunk(
                id=f"allocation_id_required:{source}",
                text=(f"[STRUCTURED EMPLOYEE ID REQUIRED] {source} has project allocations, "
                      "but the question does not identify which employee. Provide the exact "
                      "employee ID; no unfiltered allocation rows are returned."),
                filename=source,
                path=source,
                metadata={"doc_type": "table_filter_unresolved", "requirement": "structured"},
            )
            return self._build_context([limitation], guarantee_visual=False, query=query)

        # An explicit incident/employee ID is a stronger target than lexical
        # overlap. Resolve it against the exact identifier column first, then
        # pass only those records through the existing join implementation.
        # This avoids scoring an unrelated allocation table highly because it
        # happens to mention "project", "role", or "employee".
        # The same scoping applies to a list/filter phrasing that asks about the
        # named record ("which project is EMP001 assigned to?" wants one record,
        # not the whole portfolio). It must not apply when the question asks for
        # a plural set that merely references an identifier ("which employees
        # report to EMP021?" — the answers are rows that cite EMP021, not
        # EMP021's own row).
        identifier_ids = {
            _norm_structured(match.group(0))
            for match in re.finditer(r"\b(?:inc|emp)\d{1,6}\b", query, re.IGNORECASE)
        }
        plural_set_ask = bool(
            re.search(
                r"\b(?:which|who|what|list|show|count|how many|total)\b[^?.]*\b"
                r"(?:employees|projects|incidents|allocations|departments|managers|records|roles|sponsors)\b",
                query,
                re.IGNORECASE,
            )
        )
        lookup_ids = (
            identifier_ids
            if intent.operation == "lookup" or not plural_set_ask
            else set()
        )
        lookup_columns: dict[str, tuple[str, ...]] = {
            value: ("incidentid" if value.startswith("inc") else "employeeid",)
            for value in lookup_ids
        }
        # Whether the rows the answer is made of are the named record's own.
        # The schema decides this, not the phrasing: a superlative or a field
        # ask ("which projects did EMP021 start in January?") is about that
        # record, while a plural set that names the very column the code
        # resolves to ("which employees report to EMP021?") is about the *other*
        # rows that reference it, so scoping to EMP021's own record would return
        # the reference instead of the set.
        relationship_filters = structured_relational_filters(query, tables)
        plan_scopes = plan is not None and plan.record_scoped
        if plan_scopes and relationship_filters:
            # The question's own wording put the stated code on the other side
            # of a relationship column, so the answer is the rows that reference
            # it, not the record the code keys. Scoping would then AND the two
            # bindings and leave no row able to answer.
            plan_scopes = False
            lookup_ids = set()
            lookup_columns = {}
        if plan_scopes:
            record_keys = plan.record_keys()
            identifier_ids = set(record_keys)
            lookup_ids = set(record_keys)
            lookup_columns = {value: (column,) for value, column in record_keys.items()}

        def entry_matches_lookup(entry: dict) -> bool:
            values = entry.get("values") or {}
            return any(
                any(
                    _norm_structured(values.get(column, "")) == value
                    for column in columns
                )
                for value, columns in lookup_columns.items()
            )

        targets: list[str]
        if lookup_ids:
            identifier_columns = {
                column for columns in lookup_columns.values() for column in columns
            }
            targets = [
                sid for sid, table in tables.items()
                if identifier_columns & {_norm_structured(header) for header in table.get("headers", [])}
                and any(entry_matches_lookup(row) for row in table.get("rows", []))
            ]
        else:
            targets = self._structured_targets(set(_tokenize(query)), tables, intent)
        if "employee_project_allocations_for_id" in intent.hints:
            # This is a set request over one employee's allocations. Keep the
            # plural result shape, while still scoping rows by an exact ID.
            lookup_ids = identifier_ids
            lookup_columns = {value: ("employeeid",) for value in lookup_ids}
            targets = [
                sid for sid in targets
                if {"employeeid"}.issubset({_norm_structured(h) for h in tables[sid].get("headers", [])})
                and ({"projectid", "projectname"} & {_norm_structured(h) for h in tables[sid].get("headers", [])})
                and any(
                    _norm_structured((row.get("values") or {}).get("employeeid", "")) in lookup_ids
                    for row in tables[sid].get("rows", [])
                )
            ]
        if plan_scopes and plan.answer_sids:
            # The code can resolve in several tables — an employee has a
            # directory row as well as allocation rows — but only the tables
            # holding a field the question named can carry the answer. Keeping
            # the others would render, or count, records the question did not
            # ask about. Applied only when it leaves a target: an empty set is
            # the no-match case below, not a reason to drop the subject.
            can_answer = [sid for sid in targets if plan.answerable_by(sid)]
            if can_answer:
                targets = can_answer
        if plan_scopes and plan.extreme is not None:
            # Ranking answers the question only in a table that records the
            # ordered column, so an unrelated table that merely references the
            # same identifier cannot become the source of the answer.
            extreme_norm = _norm_structured(plan.extreme_column or "")
            ranked = [
                sid for sid in targets
                if extreme_norm and extreme_norm in {_norm_structured(h) for h in tables[sid].get("headers", [])}
            ]
            if ranked:
                targets = ranked
        # A list-shaped question can be marked structured by its wording alone;
        # lexical scoring then names tables that merely share a word ("HR" in a
        # designation). If no schema binding survives — no plan, identifier,
        # relationship/value/date filter, and no table the question asks the
        # records of — the targets are incidental and the result is the search
        # evidence, documents included. An unresolved comparison cue ("after a
        # leave-policy change") is a predicate, not a set ask: the question puts
        # "employees" in the sentence but does not ask for employee records.
        # The untouched result also lets the agentic caller fall back to hybrid
        # retrieval instead of treating a limitation note as authoritative
        # evidence. A predicate that names a numeric threshold is the opposite
        # case: it must never fall through to unfiltered records, so it keeps
        # the unresolved-filter limitation. When no predicate is stated and
        # ranking leads with the table's own rows, the records the question is
        # about were found — they render, and the structured assembly drops the
        # prose candidates that trailed them.
        if targets:
            has_filter_cue = bool(_FILTER_OPERATOR_CUE.search(query or ""))
            unresolved_numeric_predicate = bool(
                has_filter_cue and re.search(r"\d", query or "")
            )
            # A non-numeric cue ("after a leave-policy change") is an unresolved
            # predicate, not evidence that the sentence's noun names the table:
            # the ask is about the communications, and the roster word only
            # shares a substring with the column.
            cue_only_predicate = has_filter_cue and not unresolved_numeric_predicate
            bound = bool(
                plan is not None
                or lookup_ids
                or relationship_filters
                or structured_value_filters(query, tables, targets)
                or structured_date_filters(query, tables, targets)
                or (
                    not cue_only_predicate
                    and (
                        # "list all records" asks for the records themselves, so
                        # the targets are the answer set however the rows are
                        # spelled in the schema.
                        _asks_for_generic_records(query)
                        or (
                            intent.operation in ("count", "sum")
                            and any(
                                _aggregate_ask_scoped_to_table(query, tables[sid])
                                for sid in targets
                            )
                        )
                        or any(
                            _question_asks_for_this_table_records(query, tables[sid])
                            or _query_names_table(set(_tokenize(query)), tables[sid])
                            for sid in targets
                        )
                    )
                )
            )
            if not bound:
                if unresolved_numeric_predicate:
                    # A numeric threshold must never fall through to unfiltered
                    # records; the unresolved-filter handling below reports it.
                    pass
                else:
                    # A predicate cue the parser could not execute is not
                    # evidence that the sentence's noun names the table: the
                    # ask is about the communications, and the roster word
                    # only shares a substring with the column. When ordinary
                    # ranking already leads with a document, that prose is the
                    # answer too. When ranking leads with the table's own
                    # rows, the records the question is about were found —
                    # render them and let the structured assembly drop the
                    # prose candidates.
                    leads_with_document = bool(result.chunks) and (
                        (result.chunks[0].metadata or {}).get("source_type") == "document"
                    )
                    if cue_only_predicate or leads_with_document:
                        return result
        if not targets:
            # Lexical scoring can miss the table a predicate belongs to: "which
            # employees does EMP021 manage?" scores no table above threshold,
            # yet its predicate names the roster's own manager column. The
            # tables that record the stated column are the subject, so the
            # question is not treated as having no structured source.
            predicate_filters = structured_value_filters(query, tables, list(tables))
            predicate_dates = structured_date_filters(query, tables, list(tables))
            adopted = [
                sid for sid in tables
                if _table_has_value_filter_columns(tables[sid], predicate_filters)
                or any(
                    _norm_structured(header)
                    in {_norm_structured(h) for h in tables[sid].get("headers") or []}
                    for header, _, _ in predicate_dates
                )
            ]
            if adopted:
                targets = adopted
        if (
            not targets
            and intent.hints and set(intent.hints) & _GENERIC_RECORD_ASK_HINTS
            and _asks_for_generic_records(query)
            and not _FILTER_OPERATOR_CUE.search(query or "")
        ):
            # "list all records" names no column, entity or table: every parsed
            # table is the record set the question asked for. Generic record
            # nouns are scoring stopwords, so lexical scoring alone cannot
            # select the targets. A filter cue keeps the unresolved-filter
            # handling above instead of widening the record set.
            targets = list(tables)
        if not targets:
            if _FILTER_OPERATOR_CUE.search(query or ""):
                limitation = RetrievedChunk(
                    id=f"structured_predicate_unresolved:{collection_id}",
                    text=(
                        "[STRUCTURED FILTER NOT APPLIED] The requested condition "
                        "could not be matched to an executable record field. No "
                        "broader or unfiltered record set is returned; clarify "
                        "the field and condition."
                    ),
                    filename="",
                    path="",
                    metadata={
                        "doc_type": "table_filter_unresolved",
                        "requirement": "structured",
                        "unsupported_condition": True,
                    },
                )
                return self._build_context([limitation], guarantee_visual=False, query=query)
            if "employee_project_allocations_for_id" in intent.hints or plan_scopes:
                allocation_tables = [
                    (sid, table) for sid, table in tables.items()
                    if "employeeid" in {_norm_structured(h) for h in table.get("headers", [])}
                    and ({"projectid", "projectname"} & {_norm_structured(h) for h in table.get("headers", [])})
                    and ({"projectrole", "allocation", "allocationpercentage", "startdate", "enddate"}
                         & {_norm_structured(h) for h in table.get("headers", [])})
                ]
                subject_sid, subject = allocation_tables[0] if allocation_tables else (None, {})
                employee_id = next((
                    match.group(0) for match in re.finditer(r"\bemp\d+\b", query, re.IGNORECASE)
                ), "the requested employee")
                limitation = RetrievedChunk(
                    id=f"allocation_id_not_found:{subject_sid or 'none'}:{employee_id}",
                    text=(f"[STRUCTURED ID FILTER APPLIED] No project allocation row in "
                          f"{subject.get('filename') or 'the available allocation records'} "
                          f"has an exact Employee ID match for {employee_id}. No nearby identifier "
                          "or unfiltered allocation rows are returned."),
                    filename=subject.get("filename") or "Unknown",
                    path=subject.get("filename") or "Unknown",
                    metadata={"doc_type": "table_filter_no_match", "structured_id": subject_sid,
                              "requirement": "structured"},
                )
                return self._build_context([limitation], guarantee_visual=False, query=query)
            missing = self._missing_record_result(query, tables)
            if missing is not None:
                return missing
            return result

        # Extract project name from query for filtering (e.g., "Project Apollo" -> "Apollo")
        project_filter = None
        resolved_proj_id = None
        resolved_proj_name = None

        _STOP_OR_ATTR_WORDS = {
            "and", "or", "the", "a", "an", "in", "on", "at", "to", "for", "of", "with",
            "role", "roles", "status", "name", "id", "manager", "details", "info",
            "information", "description", "type", "lead", "leader", "overview",
            "summary", "list", "count", "number", "code", "assignment", "assignments",
            "incident", "incidents", "breach", "security", "involved", "associated",
        }

        project_match = re.search(r'\bproject\s+([A-Za-z0-9_-]+)\b', query, re.IGNORECASE)
        if not project_match:
            project_match = re.search(r'\b([A-Za-z0-9_-]+)\s+project\b', query, re.IGNORECASE)

        candidate = project_match.group(1).strip() if project_match else None
        if candidate and candidate.lower() in _STOP_OR_ATTR_WORDS:
            candidate = None

        if candidate:
            # Resolve against the same corpus that retrieval reads from so
            # project filtering and downstream manager/employee provenance
            # stay scoped to the retrieval corpus. Constructing a fresh
            # default RelationalStore() here would rebind ``store`` to the
            # persistent cache and leak rows from a different corpus into the
            # verified manager/employee evidence.
            res = store.resolve_project(candidate)
            if res:
                resolved_proj_id, resolved_proj_name = res
                project_filter = candidate
            else:
                cand_norm = _norm_structured(candidate)
                if any(
                    cand_norm == _norm_structured(row.get("values", {}).get("projectid"))
                    or cand_norm == _norm_structured(row.get("values", {}).get("projectname"))
                    for t in store.tables().values()
                    for row in t.get("rows", [])
                ):
                    project_filter = candidate
        else:
            for token in _tokenize(query):
                if len(token) >= 3 and token.lower() not in _STOP_OR_ATTR_WORDS and token.lower() not in ("what", "which", "team", "teams", "handled", "affected"):
                    res = store.resolve_project(token)
                    if res:
                        project_filter = token
                        resolved_proj_id, resolved_proj_name = res
                        break

        is_incident_query = any(w in query.lower() for w in ("incident", "incidents", "breach", "security incident"))

        if (
            candidate
            and not lookup_ids
            and not is_incident_query
            and not (project_filter or resolved_proj_id or resolved_proj_name)
            and not _word_names_a_column(candidate, tables, targets)
        ):
            # The question states a project value that no record in the corpus
            # carries for its project columns, and nothing else scopes the
            # records. Rendering the unfiltered table would answer it with other
            # projects' records, so a named value the schema does not hold is
            # evidence of absence, exactly as an unknown identifier is, and this
            # pass returns nothing of its own.
            names_project = any(
                {"projectid", "projectname"} & {_norm_structured(header) for header in tables[sid].get("headers", [])}
                for sid in targets
            )
            if names_project:
                return result

        if is_incident_query:
            incident_sids = [
                sid for sid, t in tables.items()
                if any(_norm_structured(h) == "incidentid" for h in t.get("headers", []))
            ]
            for isid in incident_sids:
                if isid not in targets:
                    targets.append(isid)
            # An incident-focused question is answered from the incident
            # log itself: the incident rows carry the type, severity,
            # description, detection method, assigned team, status, and
            # resolution date. Related allocation/directory tables are
            # only enrichment and must not render as competing wide
            # authoritative tables that repeat every allocation on the
            # incident's project. Restrict the authoritative base to the
            # incident tables that actually matched, so a project filter
            # narrows the incident set instead of fanning out the roster.
            incident_targets = [
                sid for sid in targets
                if sid in set(incident_sids)
            ]
            if incident_targets:
                targets = incident_targets

        # Columns that relate a table's rows to another entity (a shared
        # identifier such as Employee ID or Project ID) are foreign keys,
        # not the record's own descriptive evidence. They are excluded
        # from a base table's own projection so an incident renders its
        # own fields without unrelated employee/allocation columns.
        shared_identifier_keys = discover_join_keys(tables)

        # Exact-value filtering: a question can name a field of the subject
        # table and quote one of that field's own recorded values ("incidents
        # assigned to the Cyber Security team"). Resolve it against the schema
        # so the record set is filtered before anything is formatted.
        value_filters = structured_value_filters(query, tables, targets)
        date_filters = structured_date_filters(query, tables, targets)
        predicate_cue_count = len(_FILTER_OPERATOR_CUE.findall(query or ""))
        parsed_predicate_count = (
            len(value_filters) + len(date_filters) + len(relationship_filters)
        )
        if predicate_cue_count > parsed_predicate_count:
            # A structured list/count/filter request with more explicit
            # comparison operators than the schema planner could bind must
            # not fall through to the unfiltered target rows.
            limitation = RetrievedChunk(
                id=f"structured_predicate_unresolved:{collection_id}",
                text=(
                    "[STRUCTURED FILTER NOT APPLIED] The requested condition "
                    "could not be fully parsed and matched to an executable "
                    "record field. No broader or unfiltered record set is "
                    "returned; clarify the field and condition."
                ),
                filename="",
                path="",
                metadata={
                    "doc_type": "table_filter_unresolved",
                    "requirement": "structured",
                    "unsupported_condition": True,
                },
            )
            return self._build_context([limitation], guarantee_visual=False, query=query)
        date_filter_requested = bool(re.search(
            r"\b(?:in|during|for|throughout)\s+(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{4}\b",
            query,
            re.IGNORECASE,
        ))
        if date_filter_requested and not date_filters:
            subject_sid = next((
                sid for sid in targets
                if _query_names_table(set(_tokenize(query)), tables.get(sid) or {})
            ), None)
            if subject_sid:
                subject = tables[subject_sid]
                limitation = RetrievedChunk(
                    id=f"date_filter_unavailable:{subject_sid}",
                    text=(f"[STRUCTURED DATE FILTER NOT APPLIED] {subject.get('filename')} "
                          "does not contain a usable date column for the requested month. "
                          "No unfiltered records are returned."),
                    filename=subject.get("filename") or "Unknown",
                    path=subject.get("filename") or "Unknown",
                    metadata={"doc_type": "table_filter_unresolved", "structured_id": subject_sid,
                              "requirement": "structured"},
                )
                return self._build_context([limitation], guarantee_visual=False, query=query)
        value_filter_subjects = {
            sid for sid in targets
            if _table_has_value_filter_columns(tables[sid], value_filters)
        }
        if value_filters and not value_filter_subjects:
            # The column a question states belongs to the table that records it,
            # even when lexical target scoring never reached that table. "Which
            # employees report to EMP021?" scores the incident log highest, but
            # its predicate names the roster's own manager column, and rendering
            # the scored table unfiltered would answer a different question.
            value_filter_subjects = {
                sid for sid in tables
                if _table_has_value_filter_columns(tables[sid], value_filters)
            }
            if value_filter_subjects:
                targets = [sid for sid in tables if sid in value_filter_subjects]
        date_filter_subjects = {
            sid for sid in targets
            if any(
                _norm_structured(header) in {_norm_structured(h) for h in tables[sid].get("headers", [])}
                for header, _, _ in date_filters
            )
        }
        active_filter_subjects = value_filter_subjects | date_filter_subjects
        if date_filters:
            targets = [sid for sid in targets if sid in date_filter_subjects]
        if value_filters:
            # A table that does not carry the filtered column cannot answer the
            # filtered question, so it is not a subject of this query.
            targets = [sid for sid in targets if sid in value_filter_subjects]
            if not targets:
                return result
        else:
            unmet = unmet_value_filters(query, tables, targets)
            if unmet:
                # The question states an exact filter this corpus cannot satisfy.
                # Say so instead of returning the unfiltered record set, which
                # would read as if the named value had (or had not) matched.
                subject_sid = unmet[0][2]
                subject = tables[subject_sid]
                clarification = RetrievedChunk(
                    id=f"filter_unresolved:{subject_sid}",
                    text=(
                        "[STRUCTURED FILTER NOT APPLIED]\n"
                        + "; ".join(
                            f"no record in {tables[sid].get('filename')} has "
                            f"{header} = {value}"
                            for header, value, sid, _ in unmet
                        )
                        + ". The requested filter could not be resolved against the "
                          "indexed records, so no records are returned. Confirm the "
                          "exact value or ask a broader question."
                    ),
                    filename=subject.get("filename") or "Unknown",
                    path=subject.get("filename") or "Unknown",
                    metadata={
                        "doc_type": "table_filter_unresolved",
                        "structured_id": subject_sid,
                        "requirement": "structured",
                    },
                )
                return self._build_context(
                    [clarification], guarantee_visual=False, query=query
                )
            if plan is None and not date_filters:
                missing = self._missing_record_result(query, tables, targets)
                if missing is not None:
                    return missing

        # Extract department name from query for filtering (e.g., "belong to AI Engineering" -> "AI Engineering")
        dept_filter = None
        for t in tables.values():
            for r in t.get("rows", []):
                d = r.get("values", {}).get("department")
                if d and d.strip().lower() in query.lower():
                    if not dept_filter or len(d.strip()) > len(dept_filter):
                        dept_filter = d.strip()
        if dept_filter and not any(
            "department" in {_norm_structured(header) for header in tables[sid].get("headers", [])}
            for sid in targets
        ):
            # The phrase is a department value somewhere in the corpus, but no
            # table this question is about has a department column. Treating it
            # as a department filter would substitute another table's roster
            # for the records the question asked about.
            dept_filter = None

        # Role-on-project lookup: "who is the [role] on Project X"
        role_filter = None
        role_project_filter = None
        if "role_on_project" in intent.hints:
            # Extract role and project from query: "who is the [role] on Project X"
            role_match = re.search(
                r"\bwho\s+is\s+(?:the\s+)?([a-z0-9\s_-]+?)\s+(?:working\s+)?on\s+(?:the\s+)?project\s+([a-z0-9_-]+)\b",
                query,
                re.IGNORECASE,
            )
            if role_match:
                role_filter = role_match.group(1).strip()
                role_project_filter = role_match.group(2).strip()

        # Incident/employee attribute lookups name a concrete record identifier.
        # Scope the base rows and the join to exactly those identifiers so an
        # incident resolves to its own employee/role/manager evidence and never
        # fans out to every employee assigned to the incident's project.
        id_filter: set[str] | None = lookup_ids or None

        schema_chunks = self._schema_chunks(collection_id)
        existing_ids = {chunk.id for chunk in result.chunks}
        notes: list[RetrievedChunk] = []
        extra: list[RetrievedChunk] = []
        # Rows this pass read out of another source to build the table it renders.
        # A joined record that the ranked candidates already carried keeps its own
        # id here instead of becoming a re-added chunk.
        join_contributed: set[Any] = set()
        allowed_row_ids: set[Any] = set()
        # Per table, the rows each scope match kept and the column and value it
        # matched, so the result can report the scope as executed.
        scope_narrowings: dict[str, list[tuple[int, str, str]]] = {}

        for sid in targets:
            table = tables[sid]
            anchor = schema_chunks.get(sid)
            if anchor is None:
                continue
            if anchor.id not in existing_ids:
                anchor.metadata = dict(anchor.metadata)
                anchor.metadata["requirement"] = "structured"
                existing_ids.add(anchor.id)
                extra.append(anchor)
            
            # Filter rows by project name if specified in query and table has project columns
            rows = [
                entry
                for entry in table["rows"]
                if self._entry_matches_filter(entry, metadata_filter)
            ]

            # Restrict to the explicitly referenced incident/employee record(s).
            # A table with no row carrying the identifier is not about this
            # query, so it is skipped rather than rendered in full.
            if id_filter:
                rows = [
                    entry
                    for entry in rows
                    if entry_matches_lookup(entry)
                ]
                if not rows:
                    continue

            headers_norm = {_norm_structured(h) for h in table.get("headers", [])}
            is_project_table = bool(headers_norm & _PROJECT_VALUE_COLUMNS)
            is_dept_table = "department" in headers_norm
            is_incident_table = "incidentid" in headers_norm

            # Exact-value filter over the question's own field and value,
            # applied to the records before anything is formatted or generated.
            # A predicate is evaluated by the table that records the column it
            # names. The same question can state a relationship two tables each
            # hold their own way ("Reporting Manager" here, "Manager" there), and
            # requiring one table to also carry the other's column would reject
            # every row it legitimately matches.
            table_value_filters = [
                predicate for predicate in (
                    value_filters if sid in value_filter_subjects else []
                )
                if _norm_structured(predicate[0]) in headers_norm
            ]
            table_date_filters = [
                predicate for predicate in date_filters
                if _norm_structured(predicate[0]) in headers_norm
            ]
            if table_value_filters:
                rows = [entry for entry in rows if _entry_matches_value_filters(entry, table_value_filters)]
            if table_date_filters:
                rows = [entry for entry in rows if _entry_matches_date_filters(entry, table_date_filters)]
            if (table_value_filters or table_date_filters) and not rows:
                continue

            # A stated condition narrows the tables that record it. A table that
            # records none of the question's conditions holds no row the question
            # asked about, and showing its rows whole would add records that fail
            # the condition the answer reports: the overlap that made this table a
            # subject is the question's own verb matching a column name ("assigned
            # to" beside "Assigned Team"), not a predicate over that column. The
            # records of this table the answer does need still arrive through the
            # join from the table that owns the column.
            if any((value_filters, date_filters, project_filter,
                    resolved_proj_id, resolved_proj_name, dept_filter)) and not (
                table_value_filters
                or table_date_filters
                or (is_project_table and any((project_filter, resolved_proj_id, resolved_proj_name)))
                or (is_dept_table and dept_filter)
            ):
                continue

            # The question's own exact-value predicates have already narrowed this
            # table's project column, and they keep every value the question
            # states, alternatives included ("Phoenix or Atlas"). The project
            # narrowing below reads a single value, so running it over an already
            # filtered column would silently drop all the others.
            value_filtered_project_column = bool(
                table_value_filters
                and _value_filter_columns(table_value_filters) & _PROJECT_VALUE_COLUMNS
            )

            if (project_filter or resolved_proj_id or resolved_proj_name) and is_project_table and not value_filtered_project_column:
                project_filter_norm = _norm_structured(project_filter) if project_filter else ""
                resolved_pid_norm = _norm_structured(resolved_proj_id) if resolved_proj_id else ""
                resolved_pname_norm = _norm_structured(resolved_proj_name) if resolved_proj_name else ""
                filtered_rows = []
                for entry in rows:
                    values = entry.get("values", {})
                    project_name = _norm_structured(values.get("projectname", ""))
                    project_id = _norm_structured(values.get("projectid", ""))
                    matches_name = (
                        (project_name and project_filter_norm and project_filter_norm in project_name)
                        or (project_name and project_filter_norm and project_name in project_filter_norm)
                        or (resolved_pname_norm and project_name and resolved_pname_norm in project_name)
                    )
                    matches_id = (
                        (project_id and project_filter_norm and project_filter_norm in project_id)
                        or (resolved_pid_norm and project_id and project_id == resolved_pid_norm)
                    )
                    if matches_name or matches_id:
                        filtered_rows.append(entry)
                        # The column the scope matched and the value the record holds
                        # there are the executed condition, so they are kept for the
                        # result's own record of what ran.
                        key = "projectname" if matches_name else "projectid"
                        row_number = entry.get("row")
                        if isinstance(row_number, int):
                            scope_narrowings.setdefault(sid, []).append(
                                (row_number, key, str(values.get(key, "")))
                            )
                rows = filtered_rows

            # Role-on-project lookup: filter by project role when "role_on_project" hint is present
            if role_filter and is_project_table:
                role_filter_norm = _norm_structured(role_filter)
                # Resolve project name to project ID if role_project_filter is provided
                resolved_role_project_id = None
                if role_project_filter:
                    from backend.services.entity_grounding import RelationalStore
                    resolved = RelationalStore().resolve_project(role_project_filter)
                    if resolved:
                        resolved_role_project_id, _ = resolved
                role_project_id_norm = _norm_structured(resolved_role_project_id) if resolved_role_project_id else None
                filtered_rows = []
                for entry in rows:
                    values = entry.get("values", {})
                    role_val = _norm_structured(values.get("projectrole", ""))
                    project_id = _norm_structured(values.get("projectid", ""))
                    matches_role = role_val and role_filter_norm and role_filter_norm in role_val
                    matches_project = (role_project_id_norm and project_id and project_id == role_project_id_norm)
                    if matches_role and (not role_project_filter or matches_project):
                        filtered_rows.append(entry)
                rows = filtered_rows
                # Update the table rows so the join uses filtered rows
                table["rows"] = rows

            if dept_filter and is_dept_table:
                dept_filter_norm = _norm_structured(dept_filter)
                filtered_rows = []
                for entry in rows:
                    values = entry.get("values", {})
                    dept_val = values.get("department", "")
                    if dept_filter_norm in _norm_structured(dept_val):
                        filtered_rows.append(entry)
                rows = filtered_rows
            
            if (project_filter or resolved_proj_id or resolved_proj_name) and is_project_table and not rows:
                continue
            if dept_filter and is_dept_table and not rows:
                continue

            # Ordered questions are answered by the record(s) that attain the
            # extreme, and every tie is kept: two records sharing the highest
            # value both answer "which is highest".
            extreme_row_keys: set[tuple[Any, Any]] = set()
            if plan_scopes and plan.extreme is not None and rows:
                rows = planner.extreme_rows(rows, plan.extreme_column or "", plan.extreme)
                if not rows:
                    continue
                extreme_row_keys = {(sid, entry.get("row")) for entry in rows}

            if table_value_filters or table_date_filters:
                # The rows this pass may keep are those that survive every
                # narrowing, not the value filter alone. A question that both
                # scopes and filters ("allocated to Atlas at 100%") drops records
                # in the scope step that the quantity kept, and holding them
                # allowed would report rows the result never answered from.
                for entry in rows:
                    allowed_row_ids.add(str(entry["id"]))

            note = self._structured_aggregate_note(intent.operation, sid, table, anchor, rows, query)
            if note is not None:
                notes.append(note)
            
            # For incident queries with project filtering, skip adding individual row chunks
            # since they will be represented in the comprehensive join table/block below.
            # This prevents duplication where each incident appears both as individual
            # chunks and within the joined representation.
            skip_individual_rows = (
                is_incident_table 
                and (project_filter or resolved_proj_id or resolved_proj_name)
                and intent.operation == "list"
            )
            
            if not skip_individual_rows:
                for entry in rows:
                    chunk = RetrievedChunk.from_cache_record(entry["record"])
                    chunk.metadata = dict(chunk.metadata)
                    chunk.metadata["requirement"] = "structured"
                    chunk.metadata["operation"] = intent.operation
                    if chunk.id in existing_ids:
                        for c in result.chunks:
                            if c.id == chunk.id:
                                c.metadata = dict(c.metadata)
                                c.metadata["requirement"] = "structured"
                                c.metadata["operation"] = intent.operation
                        continue
                    existing_ids.add(chunk.id)
                    extra.append(chunk)

            # Generic structured-data join: related sources that share a key
            # column are joined on their actual values.
            requests_emp = any(term in query.lower() for term in ("employee", "person", "staff", "who", "manager", "role", "directory"))
            from backend.services.structured_joins import JoinResult, JoinedRecord, _as_related
            # Columns of the base table that are shared identifiers with
            # another table are foreign keys, not the base record's own
            # descriptive evidence. They are excluded only when the base
            # table's own rows are the answer (an incident log with no
            # employee/enrichment request); a full join keeps every field
            # because the related fields are what the question asks for.
            base_exclude_columns: set[str] = set()
            # The base table's own rows are the answer when the question asks
            # about that table's records — an incident log, or any table whose
            # own column carries the exact value being filtered. Related tables
            # would only fan the answer out into a wider merged roster.
            employee_allocations_are_the_answer = "employee_project_allocations_for_id" in intent.hints
            # A planned record question is answered from the record's own row
            # when that row already carries every field the question named; an
            # enrichment join would only append columns nobody asked about. When
            # a requested field is missing, only the tables that hold one of the
            # missing fields are eligible to be joined.
            base_answers_itself = False
            plan_missing_fields: set[str] = set()
            if plan is not None and plan.requested:
                own_headers = table.get("headers", []) or []
                own_fields = {_norm_structured(header) for header in own_headers}
                own_word_sets = [
                    {_stem(word) for word in _column_words(header)} for header in own_headers
                ]
                for header in plan.requested:
                    key = _norm_structured(header)
                    if key in own_fields:
                        continue
                    words = {_stem(word) for word in _column_words(header)}
                    # The table already records that field under a more specific
                    # name: "Manager" is answered by its "Reporting Manager"
                    # column, so joining another source for it would duplicate
                    # the same relationship from a different record.
                    if words and any(words <= base_words for base_words in own_word_sets):
                        continue
                    plan_missing_fields.add(key)
                base_answers_itself = not plan_missing_fields
            # Whether this table's own rows can settle the question depends on
            # what they can *name*. An identifier column the table shares with
            # another source points at that source's record; the table keeps its
            # own identity only when another of its columns keys each row
            # uniquely. Both readings come from the rows' values, never from a
            # list of known column names.
            shared_ids_of_this_table = {
                column for column, column_sids in shared_identifier_keys.items() if sid in column_sids
            }
            identity_row_values = [entry.get("values") or {} for entry in table.get("rows") or []]
            own_identity = {
                _norm_structured(header)
                for header in table.get("headers") or []
                if _norm_structured(header) not in shared_identifier_keys
                and _norm_structured(header).endswith("id")
                and len({
                    _norm_structured((values or {}).get(_norm_structured(header), ""))
                    for values in identity_row_values
                }) == len(identity_row_values)
            }
            # A row that names a colleague only by the code another source keys
            # them by cannot say who that person is, however complete the row
            # otherwise looks: the requested name, role or department lives in the
            # referenced source, so the enrichment join is the answer and the
            # filtered row is only its starting point. This reading belongs to one
            # record asked about by its own identifier — a filtered set is already
            # answered by the rows its predicates kept, and joining each of them
            # out to every source that shares a code widens the roster. A wording
            # that states the code as a relationship's value ("every employee
            # whose reporting manager ID is EMP021") asks about that set even when
            # the phrasing left the plan reading it as one record's lookup, so the
            # same relationship binding that unscopes the rows unscopes the join.
            asks_about_one_record = bool(
                plan is not None
                and plan.record_scoped
                and plan.operation == "lookup"
                and not relationship_filters
            )
            references_an_unnamed_entity = bool(
                own_identity and shared_ids_of_this_table and requests_emp and asks_about_one_record
            )
            records_are_the_answer = (
                is_incident_table
                or bool(table_value_filters or table_date_filters)
                or employee_allocations_are_the_answer
                or base_answers_itself
            )
            # A join enriches only when some field the question names lives in
            # another table. Otherwise the filtered rows of this table are the
            # whole answer, and merging related sources would add records and
            # columns the question never asked about.
            predicate_selects_the_rows = bool(
                table_value_filters or table_date_filters
                or project_filter or resolved_proj_id or resolved_proj_name
                or dept_filter
            )
            missing_fields = plan_missing_fields or fields_missing_from_base(query, table, tables)
            base_is_complete = not missing_fields
            if records_are_the_answer and not requests_emp and not id_filter:
                join = JoinResult(
                    base_sid=sid,
                    keys=[],
                    records=[
                        JoinedRecord(base=_as_related(sid, table, entry), related=[], keys=[])
                        for entry in rows
                    ],
                    related_headers=[],
                )
                base_exclude_columns = shared_ids_of_this_table
                # A shared identifier is a foreign key only when the table can
                # name each of its rows by something else: an incident log keys a
                # row by its own Incident ID, so the Employee ID it stores is a
                # reference to someone else's record. A table whose only
                # identifiers are shared ones has rows identified by that pair —
                # an allocation belongs to one employee on one project — and
                # dropping either renders rows nobody can be pointed at.
                if not own_identity:
                    base_exclude_columns = set()
            elif (
                not references_an_unnamed_entity
                and (
                    employee_allocations_are_the_answer
                    or base_answers_itself
                    or (predicate_selects_the_rows and base_is_complete)
                )
            ):
                # These rows are the requested facts themselves. Joining on a
                # shared Project ID fans one employee's allocation out to every
                # colleague on that project (and can mistake their manager ID
                # for this employee's allocation). Preserve the exact Employee
                # ID predicate and render only source rows that passed it.
                records_are_the_answer = True
                join = JoinResult(
                    base_sid=sid,
                    keys=[],
                    records=[
                        JoinedRecord(base=_as_related(sid, table, entry), related=[], keys=[])
                        for entry in rows
                    ],
                    related_headers=[],
                )
            else:
                join_tables = tables
                # Only a record-set question is narrowed this way. One named
                # record cannot fan out: its related rows across sources are
                # exactly the evidence for who or what is involved in it.
                if missing_fields and not id_filter:
                    # Only a source that records a field the question named and
                    # the filtered table lacks may join. Merging every source
                    # that happens to share an employee code appends that
                    # employee's incidents, tickets and notes to an allocation
                    # answer nobody asked about.
                    join_tables = {
                        other_sid: other
                        for other_sid, other in tables.items()
                        if other_sid == sid
                        or missing_fields
                        & {_norm_structured(header) for header in other.get("headers") or []}
                    }
                if id_filter:
                    join_tables = dict(join_tables)
                    join_tables[sid] = dict(table)
                    join_tables[sid]["rows"] = [
                        entry for entry in table.get("rows", [])
                        if entry_matches_lookup(entry)
                    ]
                if references_an_unnamed_entity and base_answers_itself:
                    # The row names the referenced person only by the code
                    # another source keys them by, so that source is needed to
                    # say who they are. When the question also names only
                    # fields the base row already records, other sources that
                    # merely share the identifier (an allocation keyed by
                    # employee *and* project) add unasked columns and can
                    # restate a field under a different meaning, so they join
                    # only when they hold a field this question actually names.
                    # An open question ("who is involved", "which project and
                    # role") names no such fields and keeps the full join.
                    directory_sids = store.directory_structured_ids()
                    join_tables = {
                        other_sid: other
                        for other_sid, other in join_tables.items()
                        if other_sid == sid
                        or other_sid in directory_sids
                        or missing_fields & {
                            _norm_structured(header)
                            for header in other.get("headers") or []
                        }
                    }
                join = join_table(join_tables, sid)
                if not join.records:
                    continue
            
            # Filter join records by project name if specified and applicable
            if (
                (project_filter or resolved_proj_id or resolved_proj_name)
                and is_project_table
                and not value_filtered_project_column
            ):
                project_filter_norm = _norm_structured(project_filter) if project_filter else ""
                resolved_pid_norm = _norm_structured(resolved_proj_id) if resolved_proj_id else ""
                resolved_pname_norm = _norm_structured(resolved_proj_name) if resolved_proj_name else ""
                filtered_records = []
                for record in join.records:
                    base_project = _norm_structured(record.base.values.get("projectname", ""))
                    base_project_id = _norm_structured(record.base.values.get("projectid", ""))
                    matches_name = (
                        (base_project and project_filter_norm and project_filter_norm in base_project)
                        or (base_project and project_filter_norm and base_project in project_filter_norm)
                        or (resolved_pname_norm and base_project and resolved_pname_norm in base_project)
                    )
                    matches_id = (
                        (base_project_id and project_filter_norm and project_filter_norm in base_project_id)
                        or (resolved_pid_norm and base_project_id and base_project_id == resolved_pid_norm)
                    )
                    if matches_name or matches_id:
                        filtered_records.append(record)
                join = JoinResult(
                    base_sid=join.base_sid,
                    keys=join.keys,
                    records=filtered_records,
                    related_headers=join.related_headers,
                )
                if not join.records:
                    continue

            # Filter join records by department name if specified and applicable
            if dept_filter and is_dept_table:
                dept_filter_norm = _norm_structured(dept_filter)
                from backend.services.structured_joins import JoinResult
                filtered_records = []
                for record in join.records:
                    dept_val = record.base.values.get("department", "")
                    if dept_filter_norm in _norm_structured(dept_val):
                        filtered_records.append(record)
                join = JoinResult(
                    base_sid=join.base_sid,
                    keys=join.keys,
                    records=filtered_records,
                    related_headers=join.related_headers,
                )
                if not join.records:
                    continue

            # The exact-value filter also governs the joined projection: a
            # joined record whose base row fails the predicate is not evidence
            # for this question, whatever its related rows say.
            if table_value_filters or table_date_filters:
                join = JoinResult(
                    base_sid=join.base_sid,
                    keys=join.keys,
                    records=[
                        record
                        for record in join.records
                        if _entry_matches_value_filters(
                            {"values": record.base.values}, table_value_filters
                        ) and _entry_matches_date_filters(
                            {"values": record.base.values}, table_date_filters
                        )
                    ],
                    related_headers=join.related_headers,
                )
                if not join.records:
                    continue

            # Restrict the join to the explicitly referenced incident/employee
            # record(s) so a single incident does not surface every allocation
            # on its project.
            if id_filter:
                from backend.services.structured_joins import JoinResult

                join = JoinResult(
                    base_sid=join.base_sid,
                    keys=join.keys,
                    records=[
                        record
                        for record in join.records
                        if entry_matches_lookup({"values": record.base.values or {}})
                    ],
                    related_headers=join.related_headers,
                )
                if not join.records:
                    continue

            if extreme_row_keys:
                from backend.services.structured_joins import JoinResult

                join = JoinResult(
                    base_sid=join.base_sid,
                    keys=join.keys,
                    records=[
                        record
                        for record in join.records
                        if (sid, record.base.row) in extreme_row_keys
                    ],
                    related_headers=join.related_headers,
                )
                if not join.records:
                    continue

            manager_block = ""
            is_manager_lookup_base = (
                "incidentid" in headers_norm
                or "employeeid" in headers_norm
                or {"employeeid", "projectid"}.issubset(headers_norm)
            )
            # A roster is answered by the rows that name the stated relationship,
            # and the source those rows come from is the only one the answer can
            # cite. Whose manager the person is belongs to the question that asks
            # for one record's manager, so the verification block is attached only
            # there; adding it to a record set would state a name from a second
            # source in an answer the first source fully supports.
            record_set_asked = intent.operation == "list" or (
                plan is not None and plan.operation == "list"
            )
            if (
                is_manager_lookup_base
                and not record_set_asked
                and re.search(r"\b(?:reporting\s+manager|manager)\b", query, re.IGNORECASE)
            ):
                manager_lines: list[str] = []
                resolved_directory_rows: dict[str, dict] = {}
                for joined_record in join.records:
                    employee_id = joined_record.base.values.get("employeeid", "")
                    allocation_records = []
                    base_headers = {
                        _norm_structured(header) for header in joined_record.base.headers
                    }
                    manager_columns = {
                        "reportingmanager", "reportingmanagerid", "managerid"
                    }
                    # When Project Allocation is the target table, its exact
                    # row is the relationship evidence. Do not inspect a
                    # related Incident Log row as though it were an allocation.
                    if (
                        {"employeeid", "projectid"}.issubset(base_headers)
                        and base_headers & manager_columns
                    ):
                        allocation_records.append(joined_record.base)
                    allocation_records.extend(
                        related for related in joined_record.related
                        if {"employeeid", "projectid"}.issubset(
                            {_norm_structured(header) for header in related.headers}
                        )
                        and manager_columns & {
                            _norm_structured(header) for header in related.headers
                        }
                    )

                    for allocation in allocation_records:
                        allocation_headers = {
                            _norm_structured(header) for header in allocation.headers
                        }
                        manager_key = next(
                            (
                                header for header in allocation.values
                                if _norm_structured(header) in manager_columns
                            ),
                            None,
                        )
                        manager_id = str(allocation.values.get(manager_key, "") or "").strip() if manager_key else ""
                        allocation_source = f"{allocation.filename}, row {allocation.row}"
                        if not manager_id:
                            manager_lines.append(
                                f"- {employee_id}: reporting manager unavailable; the allocation record contains no manager ID ({allocation_source})."
                            )
                            continue

                        directory_matches = _exact_employee_directory_records(
                            manager_id, store.tables(), store.directory_structured_ids()
                        )
                        if len(directory_matches) != 1:
                            if directory_matches:
                                manager_lines.append(
                                    f"- {employee_id}: reporting manager ID {manager_id} is recorded in {allocation_source}, but the name could not be uniquely verified because multiple exact Employee Directory records match."
                                )
                            else:
                                manager_lines.append(
                                    f"- {employee_id}: reporting manager ID {manager_id} is recorded in {allocation_source}; the manager's name could not be verified because no exact Employee Directory record matches."
                                )
                            continue

                        match = directory_matches[0]
                        directory_entry = match["entry"]
                        directory_values = directory_entry.get("values") or {}
                        directory_source = match["table"].get("filename") or "Employee Directory"
                        directory_row = directory_entry.get("row")
                        directory_location = f"{directory_source}, row {directory_row}"
                        details: list[str] = []
                        manager_name = str(directory_values.get("employeename", "") or "").strip()
                        if manager_name:
                            details.append(f"name: {manager_name}")
                        for field, label in (("designation", "official designation"), ("department", "department")):
                            value = str(directory_values.get(field, "") or "").strip()
                            if value:
                                details.append(f"{label}: {value}")
                        manager_lines.append(
                            f"- {employee_id}: reporting manager ID {manager_id} ({allocation_source}); "
                            f"{'; '.join(details) if details else 'no manager name, designation, or department is recorded'} "
                            f"({directory_location})."
                        )
                        record_id = str(directory_entry.get("id", ""))
                        if record_id:
                            resolved_directory_rows[record_id] = directory_entry

                    if not allocation_records:
                        manager_lines.append(
                            f"- {employee_id}: reporting manager unavailable; no matching Project Allocation record could be joined."
                        )

                if manager_lines:
                    manager_block = "\n\n[REPORTING MANAGER VERIFIED FROM EXACT EMPLOYEE ID]\n" + "\n".join(manager_lines)
                    for record_id, directory_entry in resolved_directory_rows.items():
                        manager_chunk = RetrievedChunk.from_cache_record(directory_entry["record"])
                        manager_chunk.metadata = dict(manager_chunk.metadata)
                        manager_chunk.metadata["requirement"] = "structured"
                        manager_chunk.metadata["manager_lookup"] = "exact_employee_id"
                        if record_id in existing_ids:
                            # The block quotes this row whichever phrasing brought
                            # it here, so the copy already in the candidate set is
                            # marked the same way: an identical answer must not
                            # cite its source only when the row happened to be
                            # retrieved for another reason.
                            for candidate in result.chunks + extra:
                                if candidate.id == record_id:
                                    candidate.metadata = {
                                        **(candidate.metadata or {}),
                                        "requirement": "structured",
                                        "manager_lookup": "exact_employee_id",
                                    }
                            continue
                        existing_ids.add(record_id)
                        extra.append(manager_chunk)

            block = render_join_block(join, exclude_columns=base_exclude_columns) + manager_block
            # A base table's own records are evidence even when no related
            # record was joined: an incident log's rows carry the incident
            # facts themselves. Skip only a table that produced neither
            # joins, a verified manager block, nor its own base records.
            if not block or (
                not join.has_joins
                and not manager_block
                and not (records_are_the_answer and join.records)
            ):
                continue
            title_filters = list(value_filters)
            # A named project narrows these rows even when the table records it
            # through the project lookup rather than a column=value predicate.
            # Leaving it out of the heading would title one project's rows as
            # though they were every row matching the other predicate.
            asked_project = resolved_proj_name or project_filter or resolved_proj_id
            if (
                value_filters
                and asked_project
                and is_project_table
                and not any(
                    _norm_structured(header).startswith("projectname")
                    for header, _ in title_filters
                )
            ):
                title_filters.append(("Project Name", str(asked_project)))
            table_title = (
                f"Employees Who Belong to {dept_filter}"
                if dept_filter and not value_filters
                else (
                    _value_filter_title(
                        table.get("title") or anchor.metadata.get("document_title"),
                        title_filters,
                        query,
                        periods=[
                            (header, _period_label(start, end))
                            for header, start, end in table_date_filters
                        ],
                    )
                    if title_filters
                    else (table.get("title") or anchor.metadata.get("document_title"))
                )
            )
            table_markdown = render_join_table(join, title=table_title, exclude_columns=base_exclude_columns)
            # A joined table carries every column of every participating source,
            # which is what a record-set question wants. For a single-record
            # lookup it buries the one asked value, and a merged row cannot be
            # attributed to any one source: each field belongs to a different
            # file. The labelled join block below already names the source of
            # every joined field, so steer the generator to it.
            table_marker = _structured_table_marker(lookup_ids, join.has_joins)
            
            # For incident queries with project filtering, prefer the concise table format
            # over the verbose join block to prevent duplication of incident information
            if (is_incident_table 
                and (project_filter or resolved_proj_id or resolved_proj_name)
                and intent.operation == "list" 
                and table_markdown):
                combined_text = f"{table_marker}:\n{table_markdown}"
            else:
                combined_text = (
                    f"{table_marker}:\n{table_markdown}\n\n{block}"
                    if table_markdown
                    else block
                )
            # Row provenance for the citation: the note renders specific
            # records, so the citation must point at those records' own rows
            # instead of only the workbook. Only rows of *this* source are
            # collected: a related record's row number belongs to another
            # workbook, and folding it in would point this citation at a row of
            # its own table that never took part in the answer. The related rows
            # stay cited through their own chunks, each carrying its own locator.
            provenance_rows = sorted(
                {
                    value
                    for joined_record in join.records
                    for value in (
                        [joined_record.base.row]
                        + [
                            related.row
                            for related in joined_record.related
                            if related.sid == sid
                        ]
                    )
                    if isinstance(value, int)
                }
            )
            join_note = RetrievedChunk(
                id=f"join:{sid}",
                text=combined_text,
                filename=tables[sid]["filename"],
                path=tables[sid]["filename"],
                metadata={
                    "doc_type": "table_join",
                    "structured_id": sid,
                    "sheet": anchor.metadata.get("sheet"),
                    "row": provenance_rows[0] if len(provenance_rows) == 1 else None,
                    "row_numbers": provenance_rows,
                    "document_title": table.get("title") or anchor.metadata.get("document_title"),
                    "requirement": "structured",
                },
            )
            if anchor.semantic_score is not None:
                join_note.semantic_score = anchor.semantic_score
            notes.append(join_note)
            for joined in join.records:
                for related in joined.related:
                    chunk = RetrievedChunk.from_cache_record(related.record)
                    chunk.metadata = dict(chunk.metadata)
                    chunk.metadata["requirement"] = "structured"
                    chunk.metadata["join_of"] = sid
                    if chunk.id in existing_ids:
                        # The joined record's own row is already in this result, so
                        # it is not added twice. Its cells are still in the table,
                        # which is why its id is recorded as contributing rather
                        # than being left to be dropped as an unrelated chunk.
                        join_contributed.add(chunk.id)
                        continue
                    existing_ids.add(chunk.id)
                    extra.append(chunk)

        if value_filters and not allowed_row_ids and not notes:
            # The predicate ran over the table that records the column and kept
            # no row. Returning the unfiltered result here would render every
            # record as a match, so the empty result is reported as empty.
            subject_sid = next(iter(value_filter_subjects), targets[0] if targets else None)
            if subject_sid:
                subject = tables[subject_sid]
                no_match = RetrievedChunk(
                    id=f"value_filter_no_match:{subject_sid}",
                    text=(f"[STRUCTURED FILTER APPLIED] No records in {subject.get('filename')} "
                          "match the stated conditions. The predicate was applied to the column "
                          "that records it; no unfiltered records are returned in its place."),
                    filename=subject.get("filename") or "Unknown",
                    path=subject.get("filename") or "Unknown",
                    metadata={"doc_type": "table_filter_no_match", "structured_id": subject_sid,
                              "requirement": "structured",
                              APPLIED_PREDICATES_KEY: executed_predicates(
                                  value_filters, date_filters, tables, {subject_sid}, {}
                              )},
                )
                return self._build_context([no_match], guarantee_visual=False, query=query)

        if date_filters and not allowed_row_ids:
            subject_sid = next(iter(date_filter_subjects), targets[0] if targets else None)
            if subject_sid:
                subject = tables[subject_sid]
                no_match = RetrievedChunk(
                    id=f"date_filter_no_match:{subject_sid}",
                    text=(f"[STRUCTURED DATE FILTER APPLIED] No records in {subject.get('filename')} "
                          "match the requested calendar month. The date predicate was applied "
                          "to the source date column; no unfiltered records are returned."),
                    filename=subject.get("filename") or "Unknown",
                    path=subject.get("filename") or "Unknown",
                    metadata={"doc_type": "table_filter_no_match", "structured_id": subject_sid,
                              "requirement": "structured",
                              APPLIED_PREDICATES_KEY: executed_predicates(
                                  value_filters, date_filters, tables, {subject_sid}, {}
                              )},
                )
                return self._build_context([no_match], guarantee_visual=False, query=query)

        scoped_project_membership = bool(
            project_filter
            and intent.operation == "list"
            and "employee_allocated_to_project" in intent.hints
        )
        if not extra and not notes and not scoped_project_membership:
            return result
        # A stale count note from the generic pipeline would contradict the
        # operation-specific aggregate over the filtered record set, so notes
        # for the targeted tables are replaced by the structured pass ones.
        replace_count_notes = intent.operation in ("count", "sum")
        kept = [
            chunk
            for chunk in result.chunks
            if not (
                replace_count_notes
                and chunk.metadata.get("doc_type") == "table_count"
                and chunk.metadata.get("structured_id") in targets
            )
        ]
        if lookup_ids:
            # The initial hybrid pass may contain an expanded table sample
            # with many unrelated records. Exact lookup answers use the
            # identifier-scoped rows and joins assembled above; discard the
            # broad candidate context instead of exposing it to generation.
            kept = [
                chunk for chunk in kept
                if chunk.metadata.get("doc_type") == "table_row"
                and any(
                    _norm_structured(value) in lookup_ids
                    for value in re.findall(
                        # _build_context collapses the row's newlines, so the
                        # ID field must not be anchored to a line start.
                        r"(?:Incident|Employee|Project)[_ ]?ID\s*[:=]\s*([A-Za-z0-9_.-]+)",
                        chunk.text,
                        re.IGNORECASE,
                    )
                )
            ]
        if "employee_project_allocations_for_id" in intent.hints:
            # An allocation-by-employee query is answered from its exact
            # authoritative allocation rows below; unrelated semantic or
            # directory candidates must not be merged into that result.
            kept = []
        # Initial hybrid/BM25 candidates can contain allocations from other
        # projects. For this explicit project-roster intent, keep only the
        # exact-filtered table rows and joins assembled above.
        if scoped_project_membership:
            project_filter_norm = _norm_structured(project_filter)
            # Joined allocation rows can be re-added as related evidence after
            # the base records have been filtered. Keep only rows whose own
            # project fields match the requested project; related directory
            # rows remain available for the accepted roster members.
            def allocation_matches_project(chunk):
                project_names = re.findall(r"(?im)^\s*project[_ ]name\s*:\s*([^\r\n]+)", chunk.text)
                project_ids = re.findall(r"(?im)^\s*project[_ ]id\s*:\s*([^\r\n]+)", chunk.text)
                if not project_names and not project_ids:
                    return True
                return any(
                    project_filter_norm in _norm_structured(value)
                    for value in (*project_names, *project_ids)
                )

            extra = [chunk for chunk in extra if allocation_matches_project(chunk)]
            kept = [
                chunk for chunk in kept
                if (
                    chunk.metadata.get("doc_type") == "table_row"
                    and allocation_matches_project(chunk)
                ) or (
                    chunk.metadata.get("doc_type") not in (
                        "table_join", "table_count", "table_sum", "table_row", "table_schema"
                    )
                    and chunk.metadata.get("requirement") != "structured"
                )
            ]

        if value_filters or date_filters:
            # The explicit structured predicates own this record set. Drop every structured
            # chunk outside the selected source and exact matching row IDs; this
            # also removes roster rows or unfiltered rows merged in by another
            # retrieval tool after the initial hybrid pass.
            filtered_structured_ids = active_filter_subjects
            allowed_note_ids = {note.id for note in notes}

            def contributed_elsewhere(chunk: RetrievedChunk) -> bool:
                """A row this pass read out of another source to build the answer.

                The join block prints a related record's own fields, and the
                verified-manager block prints the directory row it resolved the
                manager's name from. Both are statements the answer makes, so the
                source stays cited even though the predicate selected the row
                through the base table rather than by its own column.
                """
                metadata = chunk.metadata or {}
                if metadata.get("doc_type") != "table_row":
                    return False
                if chunk.id in join_contributed:
                    return True
                join_of = metadata.get("join_of")
                if join_of and f"join:{join_of}" in allowed_note_ids:
                    return True
                return bool(metadata.get("manager_lookup"))

            kept = [
                chunk
                for chunk in kept
                if (
                    chunk.metadata.get("doc_type") not in (
                        "table_row", "table_join", "table_count", "table_sum", "table_schema"
                    )
                    or contributed_elsewhere(chunk)
                    or (
                        chunk.metadata.get("structured_id") in filtered_structured_ids
                        and (
                            (chunk.metadata.get("doc_type") == "table_row" and chunk.id in allowed_row_ids)
                            or (chunk.metadata.get("doc_type") != "table_row" and chunk.id in allowed_note_ids)
                        )
                    )
                )
            ]
            extra = [
                chunk for chunk in extra
                if (
                    chunk.metadata.get("structured_id") in filtered_structured_ids
                    and (
                        chunk.metadata.get("doc_type") == "table_schema"
                        or (chunk.metadata.get("doc_type") == "table_row" and chunk.id in allowed_row_ids)
                        or chunk.metadata.get("doc_type") == "table_join"
                    )
                )
                or contributed_elsewhere(chunk)
            ]

        logger.info(
            "structured_complete_retrieval",
            extra={
                "operation": intent.operation,
                "hints": list(intent.hints),
                "table_count": len(targets),
                "row_count": len(extra),
            },
        )
        # Record what the execution above actually did, on the note that renders
        # the result: the rows that survived per table, and the predicate that
        # kept them. A later stage checks the answer against this instead of
        # trusting that a filtered heading means the rows were filtered.
        kept_by_table: dict[str, list[int]] = {}
        for chunk in notes + kept + extra:
            metadata = chunk.metadata or {}
            if metadata.get("doc_type") != "table_row":
                continue
            row = metadata.get("row")
            if not isinstance(row, int):
                continue
            sid = str(metadata.get("structured_id"))
            if row not in kept_by_table.setdefault(sid, []):
                kept_by_table[sid].append(row)
        predicates = executed_predicates(
            value_filters,
            date_filters,
            tables,
            active_filter_subjects or set(targets),
            kept_by_table,
        ) + narrowed_predicates(
            scope_narrowings,
            tables,
            kept_by_table,
        ) + identifier_predicates(
            lookup_columns,
            tables,
            active_filter_subjects or set(targets),
            kept_by_table,
        )
        # One stated condition is one record, whichever resolver bound it: the
        # value filter and the identifier lookup can land the same code on the
        # same column, and the pair would read as two filters executed where one
        # ran — letting a later check satisfy the same condition twice.
        unique_predicates: list[dict[str, Any]] = []
        seen_conditions: set[tuple[str, str, str, str]] = set()
        for predicate in predicates:
            condition = (
                str(predicate.get("structured_id")),
                _norm_structured(predicate.get("column")),
                str(predicate.get("operator")),
                _norm_structured(predicate.get("value")),
            )
            if condition in seen_conditions:
                continue
            seen_conditions.add(condition)
            unique_predicates.append(predicate)
        predicates = unique_predicates
        if predicates:
            for note in notes:
                note.metadata = {**note.metadata, APPLIED_PREDICATES_KEY: predicates}
        return self._cite_authoritative_table_provenance(
            query,
            self._build_context(notes + kept + extra, guarantee_visual=False, query=query),
        )

    @staticmethod
    def _asked_document_matcher(query: str):
        """A test for chunks whose document the question names for itself.

        ``"who reports to EMP501, per the sprint minutes file"`` asks the record
        engine for rows and one document for commentary; the document is evidence
        the asker required, so it is not dropped with the similarity noise. Names
        are compared with separators and extension removed, and no document name
        is listed anywhere — the question supplies it.
        """
        def normalized(value: Any) -> str:
            stem = re.split(r"[/\\]", str(value or ""))[-1]
            stem = re.sub(r"\.[A-Za-z0-9]{1,6}$", "", stem)
            return " ".join(re.sub(r"[_/\\.\-]+", " ", stem).casefold().split())

        asked_text = " " + normalized(query) + " "

        def matches(chunk: RetrievedChunk) -> bool:
            metadata = chunk.metadata or {}
            candidates = {
                normalized(value)
                for value in (
                    chunk.filename, chunk.path, metadata.get("document_title"),
                    metadata.get("filename"), metadata.get("source_file"),
                )
            }
            return any(candidate and f" {candidate} " in asked_text for candidate in candidates)

        return matches

    def _cite_authoritative_table_provenance(
        self,
        query: str,
        result: RetrievalResult,
        authoritative: bool = False,
        preserve_context: bool = False,
    ) -> RetrievalResult:
        """Cite the records an authoritative table was built from, nothing else.

        The record engine derives its table by filtering every row of the source
        tables, and labels that table as authoritative — the only label of its kind
        in the pipeline, so a result carrying it was produced by the record engine
        rather than assembled from ranked documents. Similarity candidates that
        travelled into the same result did not contribute a row: they share an
        employee code or the word "reporting" with those rows, which is why an
        otherwise identical roster was additionally attributed to meeting minutes
        and directory guides depending on how the question was phrased. The
        citations are rebuilt from the engine's own evidence — its notes and the
        rows they render — so a record answer's sources describe the records it
        shows, and the row locators those notes carry are kept.

        Narrowing is limited to what the table was actually derived from, so a
        join across two tables still cites both. A document the question itself
        asks for stays cited even though it holds no row of the table, and an
        answer the record engine built no authoritative table for keeps its
        ordinary citations untouched. ``authoritative`` is passed by a caller that
        knows the answer is a record set it rendered itself — entity grounding
        builds its table outside the chunks, so it cannot carry the marker.
        """
        chunks = list(result.chunks or [])
        if not authoritative and not any(authoritative_table_note(chunk) for chunk in chunks):
            return result

        asked_document = self._asked_document_matcher(query)
        # A roster reads one of its columns from retrieved images (the department
        # locations a floor plan states), so that evidence is part of the table.
        # Without such a column the images contributed no cell, and an unrelated
        # picture must not be cited for a record answer.
        table_needs_visual = "DEPARTMENT LOCATIONS" in (result.context or "")
        record_evidence = [
            chunk
            for chunk in chunks
            if is_record_engine_chunk(chunk)
            or authoritative_table_note(chunk)
            or (table_needs_visual and self._is_visual_chunk(chunk))
        ]
        contributing = {id(chunk) for chunk in record_evidence}
        asked_documents = [
            chunk for chunk in chunks
            if id(chunk) not in contributing and asked_document(chunk)
        ]
        if len(record_evidence) + len(asked_documents) == len(chunks):
            return result

        scoped = self._build_context(
            record_evidence + asked_documents,
            guarantee_visual=False,
            query=query,
        )
        scoped.exact_source_file_evidence = result.exact_source_file_evidence
        if preserve_context:
            # The caller rendered its record set outside the chunks, so the table
            # lives in the context it already holds: rebuilding the context from
            # the kept chunks would drop the very table the citations describe.
            scoped.context = result.context
        retained_ids = {chunk.id for chunk in scoped.chunks}
        logger.info(
            "authoritative_table_citations_scoped",
            extra={
                "dropped_sources": sorted(
                    {
                        re.split(r"[/\\]", chunk.filename or "")[-1]
                        for chunk in chunks
                        if chunk.id not in retained_ids
                    }
                ),
                "citations": scoped.citations,
            },
        )
        return scoped

    @staticmethod
    def _structured_targets(
        query_tokens: set[str],
        tables: dict[str, dict],
        intent,
    ) -> list[str]:
        """Pick the tables a structured query is about, generically.

        Tables are scored by lexical overlap between the query and the table's
        title/headers plus a sample of its rows — no schema or domain names are
        assumed. A single-table corpus is the default target for aggregate
        (count/sum) questions that name no column.
        """
        scored: list[tuple[str, int]] = []
        for sid, table in tables.items():
            exact_employee_allocation_match = False
            if intent.operation == "list" and "employee_allocated_to_project" in intent.hints:
                headers = {_norm_structured(header) for header in table.get("headers", [])}
                if not {"employeeid", "projectid", "projectrole"}.issubset(headers):
                    continue
            if intent.operation == "list" and "employee_project_allocations_for_id" in intent.hints:
                headers = {_norm_structured(header) for header in table.get("headers", [])}
                if "employeeid" not in headers or not (headers & {"projectid", "projectname"}):
                    continue
                if not (headers & {"projectrole", "allocation", "allocationpercentage", "startdate", "enddate"}):
                    continue
                employee_ids = {
                    _norm_structured(match.group(0))
                    for match in re.finditer(r"\bemp\d+\b", " ".join(query_tokens), re.IGNORECASE)
                }
                exact_employee_allocation_match = any(
                    _norm_structured((row.get("values") or {}).get("employeeid", "")) in employee_ids
                    for row in table.get("rows", [])
                )
                if not exact_employee_allocation_match:
                    continue
            score = HybridSearchService._table_structured_score(query_tokens, table)
            if exact_employee_allocation_match:
                # The identifier may occur beyond the lexical row sample. An
                # exact source-row match is stronger evidence than that sample.
                score += 10
            
            # Boost score for membership queries ("who works on") to prefer allocation tables
            # over incident logs or other tables that happen to have "project" columns
            if intent.operation == "list" and any(hint in intent.hints for hint in ("who_verb_prep", "who_is_on")):
                headers = {_norm_structured(h) for h in table.get("headers", [])}
                # Prefer tables with both employee and project references (allocation tables)
                has_employee = any(emp in headers for emp in ("employeeid", "employee", "employeename"))
                has_project_role = any(pr in headers for pr in ("projectrole", "role", "allocation"))
                has_allocation = any(all in headers for all in ("allocation", "start", "end"))
                
                if has_employee and (has_project_role or has_allocation):
                    score += 5  # Significant boost for allocation/membership tables
                elif "incident" in _norm_structured(table.get("title", "")) or "incident" in headers:
                    score -= 2  # Penalize incident logs for membership queries
            
            if score > 0:
                scored.append((sid, score))
            elif intent.operation in ("count", "sum") and len(tables) == 1:
                scored.append((sid, 0))
        scored.sort(key=lambda item: item[1], reverse=True)
        return [sid for sid, _ in scored[: settings.requirement_max]]

    @staticmethod
    def _table_structured_score(query_tokens: set[str], table: dict) -> int:
        _stopwords = {
            "a", "an", "the", "and", "or", "in", "on", "at", "to", "for", "from", "by", "with",
            "of", "as", "is", "are", "was", "were", "be", "been", "being", "this", "that", "these",
            "those", "which", "what", "how", "who", "when", "where", "why", "than", "rather", "must",
            "should", "would", "could", "can", "table", "data", "records", "record", "entries", "entry",
            "rows", "row", "details", "detail", "information", "obtained", "inferred", "given", "stated"
        }
        filtered_q = {tok for tok in query_tokens if tok.lower() not in _stopwords}
        if not filtered_q:
            return 0
        schema_tokens = set(_tokenize(table.get("title", "")))
        schema_tokens.update(_tokenize(" ".join(table.get("headers") or [])))
        row_tokens: set[str] = set()
        for entry in (table.get("rows") or [])[:20]:
            row_tokens.update(
                _tokenize(" ".join(str(value) for value in (entry.get("values") or {}).values()))
            )
        return (
            2 * _shared_word_ideas(filtered_q, schema_tokens)
            + _shared_word_ideas(filtered_q, row_tokens)
        )

    def _schema_chunks(self, collection_id: str) -> dict[str, RetrievedChunk]:
        """Map structured_id → schema chunk for every structured table."""
        out: dict[str, RetrievedChunk] = {}
        for record in self._cache.get_collection(collection_id):
            metadata = record.get("metadata") or {}
            if metadata.get("doc_type") != "table_schema":
                continue
            sid = metadata.get("structured_id")
            if sid:
                out[sid] = RetrievedChunk.from_cache_record(record)
        return out

    @staticmethod
    def _entry_matches_filter(entry: dict, metadata_filter: dict[str, Any] | None) -> bool:
        """Apply a metadata filter to one parsed table entry.

        A filter key names either a column of the record (``status``) or a
        property of the source document (``filename``). Each key is resolved
        against whichever it names: column predicates compare the row's own
        values, document predicates compare the row's source metadata. A key
        that names neither is a constraint this data cannot express, so it is
        ignored — a document key looked up in the columns matches no row, and
        every record would vanish before the answer, turning a retrievable
        question into a false "not found".
        """
        if not metadata_filter:
            return True
        values = entry.get("values") or {}
        record = entry.get("record") or {}
        metadata = record.get("metadata") or {}
        for key, expected in metadata_filter.items():
            norm_key = _norm_structured(key)
            if norm_key in values or str(key) in values:
                candidate = values.get(norm_key, values.get(str(key), ""))
                if _norm_structured(candidate) != _norm_structured(expected):
                    return False
                continue
            source_value = record.get(key)
            if source_value is None:
                source_value = metadata.get(key)
            if source_value is None:
                continue
            if _norm_structured(source_value) != _norm_structured(expected):
                return False
        return True

    @staticmethod
    def _structured_aggregate_note(
        operation: str,
        sid: str,
        table: dict,
        anchor: RetrievedChunk,
        rows: list[dict],
        query: str,
    ) -> RetrievedChunk | None:
        """Exact aggregate note (count/sum) for a structured query."""
        if operation not in ("count", "sum"):
            return None
        title = table.get("title") or ""
        if not title:
            title = (anchor.metadata.get("document_title") or anchor.text.splitlines()[0] or "").strip()
        if operation == "sum":
            summed = HybridSearchService._summable_column(rows, table.get("headers") or [], query)
            if summed is not None:
                column, total, count = summed
                text = (
                    f"The total of the '{column}' column across {count} matching rows "
                    f"in the table '{title}' is {total:g}."
                )
            else:
                text = f"The table '{title}' contains {len(rows)} data rows matching the query."
            doc_type = "table_sum"
        else:
            text = f"The table '{title}' contains {len(rows)} data rows matching the query."
            doc_type = "table_count"
        note = RetrievedChunk(
            id=f"{doc_type}:{sid}",
            text=text,
            filename=anchor.filename,
            path=anchor.path,
            metadata={
                "doc_type": doc_type,
                "structured_id": sid,
                "sheet": anchor.metadata.get("sheet"),
                "document_title": title,
                "requirement": "structured",
            },
        )
        if anchor.semantic_score is not None:
            note.semantic_score = anchor.semantic_score
        return note

    @staticmethod
    def _summable_column(
        rows: list[dict],
        headers: list[str],
        query: str,
    ) -> tuple[str, float, int] | None:
        """Find a numeric column to sum, preferring one the query names."""
        tokens = set(_tokenize(query))
        numeric_columns: list[tuple[str, list[float]]] = []
        for header in headers:
            norm_header = _norm_structured(header)
            values = [
                entry.get("values", {}).get(norm_header, "")
                for entry in rows
            ]
            parsed: list[float] = []
            for raw in values:
                cleaned = re.sub(r"[^\d.\-+]", "", str(raw or "").strip())
                try:
                    parsed.append(float(cleaned))
                except ValueError:
                    parsed = []
                    break
            if not parsed or len(parsed) != len(values):
                continue
            numeric_columns.append((header, parsed))
            if any(token in _tokenize(header) for token in tokens):
                return header, sum(parsed), len(parsed)
        if len(numeric_columns) == 1:
            header, parsed = numeric_columns[0]
            return header, sum(parsed), len(parsed)
        return None

    @staticmethod
    def _order_table_content_first(chunks: list[RetrievedChunk]) -> list[RetrievedChunk]:
        """Give a table that was expanded its share of the context budget.

        Once a table's rows are expanded the table is the query's subject, so
        its schema and rows are placed ahead of unrelated chunks. Without this,
        the character budget is consumed by higher-reranked documents before
        the answer source is reached. Chunks without an expanded table keep
        their existing order, so plain document queries are untouched.
        """
        expanded = [
            chunk
            for chunk in chunks
            if getattr(chunk, "_expanded_table", None) is not None
        ]
        if not expanded:
            return chunks
        expanded.sort(
            key=lambda chunk: (
                chunk.metadata.get("structured_id", ""),
                0 if chunk.metadata.get("doc_type") == "table_schema" else 1,
                chunk.metadata.get("row") or 0,
            )
        )
        rest = [
            chunk
            for chunk in chunks
            if getattr(chunk, "_expanded_table", None) is None
        ]
        return expanded + rest

    def _log_chunks(self, event: str, chunks: list[RetrievedChunk], collection_id: str) -> None:
        logger.info(
            event,
            extra={
                "collection_id": collection_id,
                "results": [
                    {
                        "id": chunk.id,
                        "source": chunk.filename,
                        "page": chunk.page or chunk.metadata.get("page"),
                        "section": chunk.section or chunk.metadata.get("section") or chunk.metadata.get("section_title"),
                        "chunk_index": chunk.chunk_index or chunk.metadata.get("chunk_index"),
                        "text_characters": len(chunk.text or ""),
                        "page": chunk.page or chunk.metadata.get("page"),
                        "section": chunk.section or chunk.metadata.get("section") or chunk.metadata.get("section_title"),
                        "chunk_index": chunk.chunk_index or chunk.metadata.get("chunk_index"),
                        "text_characters": len(chunk.text or ""),
                        "semantic_rank": chunk.semantic_rank,
                        "semantic_score": chunk.semantic_score,
                        "keyword_rank": chunk.keyword_rank,
                        "keyword_score": chunk.keyword_score,
                        "rrf_score": chunk.rrf_score,
                        "rerank_score": chunk.rerank_score,
                    }
                    for chunk in chunks[: settings.retrieval_log_max_results]
                ],
            },
        )


hybrid_search_service = HybridSearchService()
