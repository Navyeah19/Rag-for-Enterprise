"""Plan structured-record questions from the corpus schema, not from phrases.

``structured_query_detector`` recognises questions whose *phrasing* it has been
shown. A question that asks a real record for a real field in words nobody
anticipated ("When did EMP021 start on Project Orion?") is therefore not
recognised, never reaches the record-scoped retriever, and can be answered as
though the knowledge base held nothing.

This module recognises a question from what the corpus can actually provide:

* the record identifiers the question states are resolved against the columns
  that genuinely store them, by exact value equality (so ``EMP021`` can never
  match a neighbouring ``EMP0210``);
* the attributes the question asks for are mapped onto real headers, word by
  word, so a table answers only what its own schema records;
* the operation (single-record lookup, record set, count, extreme value) comes
  from the question's shape together with the value *types* of the columns it
  names — a superlative only applies to a column that holds numbers.

No employee ID, project ID, field name, file name or question is hardcoded: the
admissible identifiers, columns and types are read from the tables themselves.
The result feeds the existing record-scoped retrieval engine, so this planner is
an additional way in, not a parallel pipeline.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

# Words that only connect a question to the schema ("what is the role of
# EMP021") and never name a column of their own.
_QUESTION_SCAFFOLDING = frozenset({
    "a", "an", "are", "as", "at", "be", "been", "being", "by", "can", "could",
    "count", "current", "did", "do", "does", "for", "from", "give", "has",
    "have", "how", "i", "in", "is", "it", "its", "list", "many", "me", "might",
    "my", "number", "of", "on", "or", "our", "please", "show", "so", "tell",
    "than", "that", "the", "them", "there", "these", "they", "this", "to",
    "total", "tell", "us", "was", "we", "were", "what", "when", "where",
    "which", "who", "whom", "whose", "why", "will", "with", "would", "you",
    "your",
})

# Question scaffolding plus the nouns that name a table's container rather than
# a field inside it ("show me the records of the sheet").
_SET_NOUNS = frozenset({
    "record", "records", "row", "rows", "entry", "entries", "item", "items",
    "data", "information", "detail", "details", "value", "values", "table",
    "spreadsheet", "sheet", "list", "set", "all", "every", "each", "full",
    "complete", "entire",
})

_INTERROGATIVE_SET_ASK = re.compile(
    r"\b(?:which|what|who|whose|list|show|display|enumerate|retrieve|find|name)\b"
)
# The same words as a set, so the noun each of them governs can be located.
_ASK_VERBS = frozenset(
    "which what who whose list show display enumerate retrieve find name".split()
)
_COUNT_ASK = re.compile(r"\b(?:how\s+many|number\s+of|count(?:\s+of)?)\b")
# A quantifier says how many records are wanted, but "for each field" is a
# distributive request about one record's columns, not a request for a set.
_SET_QUANTIFIERS = frozenset({"all", "every", "each", "full", "complete", "entire"})
_FIELD_META_NOUNS = frozenset({"field", "attribute"})

_SUPERLATIVES: tuple[tuple[str, re.Pattern], ...] = (
    ("max", re.compile(r"\b(?:highest|largest|greatest|maximum|max|top|most)\b", re.I)),
    ("min", re.compile(r"\b(?:lowest|smallest|least|minimum|min|bottom|fewest)\b", re.I)),
)

# A token that mixes letters and digits is a record code (``EMP021``,
# ``PRJ002``, ``INC001``, a contract number) rather than an ordinary word.
_CODE_TOKEN = re.compile(r"\b(?=[a-z0-9_.-]{3,24}\b)(?=[a-z0-9_.-]*[a-z])(?=[a-z0-9_.-]*\d)[a-z0-9_.-]+\b", re.I)

_NUMBER = re.compile(r"^-?\d+(?:[.,]\d+)?%?$")


def _norm(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


def _words(text: str) -> set[str]:
    return {
        word
        for word in re.findall(r"[a-z]+", str(text or "").lower())
        if word not in _QUESTION_SCAFFOLDING
    }


# Longest-first so a word is reduced by its fullest ending, not its tail.
_INFLECTION_SUFFIXES = (
    "ations", "ation", "ings", "ing", "ments", "ment", "ed", "es", "al", "ly", "s",
)


def _stem(word: str) -> str:
    """``reports`` and ``reporting`` reduced to the shape they share."""
    text = str(word or "")
    for suffix in _INFLECTION_SUFFIXES:
        if text.endswith(suffix) and len(text) - len(suffix) >= 4:
            return text[: -len(suffix)]
    return text


def _matches_word(word: str, query_words: set[str]) -> bool:
    """Match a column word tolerating plurals and the word's own inflections.

    A field is named by the question in whatever shape the asker used: a
    ``Reporting Manager`` column is asked about by "reporting manager", by
    "who reports to EMP021" and by "EMP021's direct reports". Exact word
    equality made those three questions mean three different things.
    """
    if word in query_words:
        return True
    if f"{word}s" in query_words:
        return True
    if word.endswith("s") and word[:-1] in query_words:
        return True
    root = _stem(word)
    if len(root) < 4:
        return False
    return any(
        candidate == root
        or candidate.startswith(root)
        or root.startswith(candidate)
        for candidate in (_stem(other) for other in query_words)
        if len(candidate) >= 4
    )


def _header_words(header: str) -> set[str]:
    return _words(header) - _SET_NOUNS


def _numeric_value(raw: Any) -> float | None:
    cleaned = str(raw or "").strip().replace(",", "")
    if not _NUMBER.match(cleaned):
        return None
    try:
        return float(cleaned.rstrip("%"))
    except ValueError:
        return None


def _column_values(table: dict, header: str) -> list[str]:
    key = _norm(header)
    out: list[str] = []
    for entry in table.get("rows") or []:
        raw = str((entry.get("values") or {}).get(key, "") or "").strip()
        if raw:
            out.append(raw)
    return out


def _table_shape(tables: dict[str, dict]) -> tuple[int, int, int]:
    return (
        len(tables),
        sum(len(table.get("rows") or []) for table in tables.values()),
        sum(len(table.get("headers") or []) for table in tables.values()),
    )


_PROFILE_CACHE: dict[tuple[int, tuple[int, int, int]], dict[str, tuple[set[str], set[str]]]] = {}


def table_profiles(tables: dict[str, dict]) -> dict[str, tuple[set[str], set[str]]]:
    """Per-table (key columns, numeric columns), derived once per corpus state.

    Both are read from the columns' own recorded values, and the result is
    memoised against the corpus shape so planning stays cheap on the hot
    retrieval path.
    """
    cache_key = (id(tables), _table_shape(tables))
    cached = _PROFILE_CACHE.get(cache_key)
    if cached is not None:
        return cached
    profiles = {
        sid: (key_columns(table), numeric_columns(table))
        for sid, table in tables.items()
    }
    _PROFILE_CACHE.clear()
    _PROFILE_CACHE[cache_key] = profiles
    return profiles


def key_columns(table: dict) -> set[str]:
    """Normalized columns of ``table`` that store record codes.

    Derived from the column's own values: most of them mix letters with digits
    and they are short, so a free-text field that happens to quote an ID inside
    a sentence is not mistaken for the identifier it references.
    """
    out: set[str] = set()
    for header in table.get("headers") or []:
        values = _column_values(table, header)
        if not values:
            continue
        codes = [
            value for value in values
            if len(value) <= 24 and any(char.isalpha() for char in value)
            and any(char.isdigit() for char in value)
        ]
        if len(codes) >= max(1, int(0.8 * len(values))):
            out.add(_norm(header))
    return out


def numeric_columns(table: dict) -> set[str]:
    """Normalized columns whose recorded values are numbers."""
    out: set[str] = set()
    for header in table.get("headers") or []:
        values = _column_values(table, header)
        if len(values) < 2:
            continue
        if sum(1 for value in values if _numeric_value(value) is not None) >= int(0.8 * len(values)):
            out.add(_norm(header))
    return out


def requested_headers(query: str, table: dict) -> list[str]:
    """Headers the question names: every meaningful header word occurs in it.

    ``Reporting Manager`` is requested by "Who is EMP022's reporting manager?"
    because both of its words appear; a header the question never names is not
    requested, so a table cannot be selected for a field it does not hold.
    """
    query_words = _words(query)
    if not query_words:
        return []
    matched: list[str] = []
    for header in table.get("headers") or []:
        words = _header_words(header)
        if not words:
            continue
        if all(_matches_word(word, query_words) for word in words):
            matched.append(header)
    return matched


def mentioned_headers(query: str, table: dict) -> list[str]:
    """Headers the question refers to at least partly, in schema order.

    A record lookup can name only part of a field ("when did EMP021 start…"
    for a ``Start Date`` column), so one matching word is enough to show that
    the question concerns this table's own records. The first match is the
    question's primary subject, which is why schema order is kept.
    """
    query_words = _words(query)
    if not query_words:
        return []
    return [
        header
        for header in table.get("headers") or []
        if _header_words(header) and any(
            _matches_word(word, query_words) for word in _header_words(header)
        )
    ]


def _identifier_scope(
    query: str,
    tables: dict[str, dict],
    profiles: dict[str, tuple[set[str], set[str]]],
) -> dict[str, tuple[str, ...]]:
    """Map each stated record code to the columns that store it.

    Matching is exact on the normalized value, so ``EMP021`` resolves to the
    Employee ID column and never scopes a neighbouring ``EMP0210`` row. The
    columns are returned in schema order: a record's own identifier is the
    column that leads its table, so the first entry is what the record is keyed
    by, while later entries only mean the code appears as a reference elsewhere
    (one employee being another's manager).
    """
    tokens = {_norm(match.group(0)) for match in _CODE_TOKEN.finditer(query or "")}
    if not tokens:
        return {}
    scope: dict[str, dict[str, int]] = {}
    for sid, table in tables.items():
        columns = profiles[sid][0]
        if not columns:
            continue
        for position, header in enumerate(table.get("headers") or []):
            norm_header = _norm(header)
            if norm_header not in columns:
                continue
            for value in _column_values(table, header):
                norm_value = _norm(value)
                if norm_value in tokens:
                    rank = scope.setdefault(norm_value, {})
                    rank[norm_header] = min(rank.get(norm_header, position), position)
    return {
        value: tuple(sorted(columns, key=columns.get))
        for value, columns in scope.items()
    }


def _subject_tables(
    scope: dict[str, tuple[str, ...]],
    tables: dict[str, dict],
    profiles: dict[str, tuple[set[str], set[str]]],
) -> tuple[str, ...]:
    """Tables that actually hold a row carrying one of the resolved codes.

    A table that merely lists the code as a reference held by some other record
    is not the table the question is about, so every value is checked against
    the rows themselves.
    """
    subjects: list[str] = []
    for sid, table in tables.items():
        stored = profiles[sid][0]
        headers = [_norm(header) for header in table.get("headers") or []]
        rows = table.get("rows") or []
        for value, columns in scope.items():
            if not any(
                norm_header in stored
                and norm_header in columns
                and any(
                    _norm(str((entry.get("values") or {}).get(norm_header, "") or "")) == value
                    for entry in rows
                )
                for norm_header in headers
            ):
                continue
            subjects.append(sid)
            break
    return tuple(subjects)


def _superlative(
    query: str,
    tables: dict[str, dict],
    subjects: tuple[str, ...],
    profiles: dict[str, tuple[set[str], set[str]]],
) -> tuple[str, str] | None:
    """Resolve "highest/lowest" onto a numeric column the question names.

    A superlative only means something for a column that records numbers, so
    the ordering column is chosen from the schema's numeric columns whose words
    the question uses — the strongest match wins.
    """
    kind = next((name for name, pattern in _SUPERLATIVES if pattern.search(query or "")), None)
    if not kind:
        return None
    query_words = _words(query)
    best: tuple[int, str] | None = None
    for sid in subjects or tuple(tables):
        table = tables.get(sid) or {}
        numeric = profiles[sid][1]
        if not numeric:
            continue
        for header in table.get("headers") or []:
            norm_header = _norm(header)
            if norm_header not in numeric:
                continue
            words = _header_words(header)
            hits = sum(1 for word in words if _matches_word(word, query_words))
            if not hits:
                continue
            score = (hits, len(words))
            if best is None or score > best[0]:
                best = (score, header)
    if best is None:
        return None
    return kind, best[1]


def _asked_set_columns(query: str, tables: dict[str, dict], subjects: tuple[str, ...]) -> set[str]:
    """Columns named by the set the interrogative asks for (``which projects``).

    Telling a record's own field list apart from a roster that the record merely
    anchors needs the column the asked-for set names, resolved against the
    subject tables' headers rather than a phrase list. Only the head noun of the
    question counts: in "which sites is staff STF009 assigned to?" the word
    "staff" labels the code, while the requested set is the sites, so reading
    every content word as a request would mistake one for the other.
    """
    nouns = _asked_head_nouns(query)
    if not nouns:
        return set()
    out: set[str] = set()
    for sid in subjects:
        for header in tables[sid].get("headers") or []:
            words = _header_words(header)
            if any(_matches_word(word, nouns) for word in words):
                out.add(_norm(header))
    return out


def _asked_head_nouns(query: str) -> set[str]:
    """The nouns a question asks for, taken from the word its interrogative governs."""
    tokens = re.findall(r"[a-z]+", str(query or "").lower())
    out: set[str] = set()
    for index, token in enumerate(tokens):
        if token not in _ASK_VERBS:
            continue
        for word in tokens[index + 1 :]:
            if len(word) > 1 and word not in _QUESTION_SCAFFOLDING:
                out.add(word)
                break
    return out


def _asks_for_record_set(
    query: str,
    tables: dict[str, dict],
    subjects: tuple[str, ...],
) -> bool:
    """Whether an ask verb governs a plural record noun rather than a field.

    A plural word alone is not a set request: "show the supporting source for
    each field" asks about one record's columns, while "which incidents ..."
    asks for records. The noun must name records — a container noun or a table's
    own column — and a singular column that merely ends in "s" (``status``) is
    not plural. ``each``/``all`` count records and therefore apply only to a
    noun that names them, never to a field.
    """
    if not _INTERROGATIVE_SET_ASK.search(query or ""):
        return False
    tokens = re.findall(r"[a-z]+", str(query or "").lower())
    header_words: set[str] = set()
    header_stems: set[str] = set()
    for sid in subjects or tuple(tables):
        for header in tables[sid].get("headers") or []:
            words = re.findall(r"[a-z]+", str(header).lower())
            header_words.update(words)
            header_stems.update(_stem(word) for word in words)

    for index, token in enumerate(tokens):
        if token not in _ASK_VERBS:
            continue
        content = [
            word
            for word in tokens[index + 1 :]
            if len(word) > 1 and word not in _QUESTION_SCAFFOLDING
        ][:5]
        for position, word in enumerate(content):
            if word in _FIELD_META_NOUNS:
                continue
            if word in _SET_QUANTIFIERS:
                following = content[position + 1] if position + 1 < len(content) else ""
                if following and following not in _FIELD_META_NOUNS and (
                    following in _SET_NOUNS
                    or following in header_words
                    or (following.endswith("s") and following[:-1] in header_words)
                ):
                    return True
                continue
            if word in _SET_NOUNS:
                return True
            if word in header_words:
                continue
            if word.endswith("s") and (
                word[:-1] in _SET_NOUNS
                or word[:-1] in header_words
                or _stem(word) in header_stems
            ):
                return True
    return False


@dataclass(frozen=True)
class StructuredPlan:
    """A query plan proved against the corpus schema."""

    operation: str
    scope: dict[str, tuple[str, ...]] = field(default_factory=dict)
    subject_sids: tuple[str, ...] = ()
    answer_sids: tuple[str, ...] = ()
    extreme: str | None = None
    extreme_column: str | None = None
    requested: tuple[str, ...] = ()
    record_scoped: bool = False

    def scoped_ids(self) -> frozenset[str]:
        return frozenset(self.scope)

    def answerable_by(self, sid: str) -> bool:
        """Whether ``sid`` holds a field the question actually named.

        A code can resolve in several tables — an employee has a directory row
        as well as allocation rows — while only one of them carries the field
        being asked about. Rendering the others would answer a different
        question, or count a different table's rows.
        """
        return sid in self.answer_sids

    def scope_columns(self) -> frozenset[str]:
        """Every column in which a resolved code is stored."""
        out: set[str] = set()
        for columns in self.scope.values():
            out |= set(columns)
        return frozenset(out)

    def record_keys(self) -> dict[str, str]:
        """Each resolved code mapped to the column that keys its own record.

        ``EMP021`` is looked up by the allocation table's Employee ID even
        though the same code is also stored there as another employee's
        manager: filtering on that column instead would answer the question
        about the wrong rows.
        """
        return {value: columns[0] for value, columns in self.scope.items() if columns}


def plan_structured_query(query: str, tables: dict[str, dict]) -> StructuredPlan | None:
    """Plan ``query`` from the corpus schema, or return ``None``.

    A plan exists only when the question provably concerns a record the corpus
    holds: it states a code that some key column stores, and it asks either for
    that record's own fields, for an ordered/aggregated view over it, or for a
    set of records it anchors. A conceptual question that merely mentions an
    identifier ("explain the allocation policy behind EMP021's career") yields
    no plan and keeps ordinary Top-K retrieval.
    """
    text = " ".join((query or "").lower().split())
    if not text:
        return None
    profiles = table_profiles(tables)
    scope = _identifier_scope(text, tables, profiles)
    if not scope:
        return None
    subjects = _subject_tables(scope, tables, profiles)
    if not subjects:
        return None

    requested: list[str] = []
    mentioned: list[str] = []
    answer_sids: list[str] = []
    for sid in subjects:
        own_requested = requested_headers(text, tables[sid])
        own_mentioned = mentioned_headers(text, tables[sid])
        if own_requested or own_mentioned:
            answer_sids.append(sid)
        for header in own_requested:
            if header not in requested:
                requested.append(header)
        for header in own_mentioned:
            if header not in mentioned:
                mentioned.append(header)

    superlative = _superlative(text, tables, subjects, profiles)
    set_ask = _asks_for_record_set(text, tables, subjects)
    count_ask = bool(_COUNT_ASK.search(text))

    if not mentioned:
        # The question states a record but names no field that record's own
        # table holds, so nothing here proves the table answers it: an idea
        # that merely cites an identifier ("explain the leave policy for
        # EMP001") keeps ordinary document retrieval.
        return None

    if count_ask and not superlative:
        operation = "count"
    elif superlative or set_ask:
        operation = "list"
    else:
        operation = "lookup"

    # Whether the answer is the named record's own rows. A record is keyed by
    # its own identifier column ("which projects did EMP021 start in January?"
    # filters on Employee ID), so the answer stays scoped to it whenever the
    # question does not ask for that keying column itself. Asking for it means
    # the answer is the *other* rows that reference the code
    # ("which employees report to EMP021?"), which scoping would replace with
    # EMP021's own single row.
    asked_columns = _asked_set_columns(text, tables, subjects)
    leading_columns = {columns[0] for columns in scope.values() if columns}
    record_scoped = not (asked_columns & leading_columns)

    return StructuredPlan(
        operation=operation,
        scope=scope,
        subject_sids=subjects,
        answer_sids=tuple(answer_sids),
        extreme=superlative[0] if superlative else None,
        extreme_column=superlative[1] if superlative else None,
        requested=tuple(requested),
        record_scoped=record_scoped,
    )


def is_record_query(query: str, collection_id: str = "enterprise") -> bool:
    """True when ``query`` is a record question — by recognised phrase or by schema.

    Callers that choose between the authoritative record path and an approximate
    answer (caching, the agent's structured pass) need the same decision the
    retriever makes, so they ask this instead of the phrase list alone: a
    question the schema answers must never be served from a semantic cache.
    """
    from backend.services.structured_query_detector import detect_structured_intent

    if detect_structured_intent(query).structured:
        return True
    try:
        from backend.services.entity_grounding import get_relational_store

        tables = get_relational_store(collection_id=collection_id).tables()
    except Exception:  # pragma: no cover - corpus unavailable keeps default behaviour
        return False
    return bool(tables) and plan_structured_query(query, tables) is not None


def names_record_identifier(query: str) -> bool:
    """True when ``query`` states something shaped like a record identifier.

    A caller cannot plan against an empty schema, so it needs a schema-free way
    to tell "EMP021's allocation is missing" from "no table was loaded at all".
    The shape test is generic — any letter-plus-digit token of the kind a key
    column stores — not a list of known IDs or questions.
    """
    return bool(_CODE_TOKEN.search(query or ""))


def extreme_rows(rows: list[dict], column: str, kind: str) -> list[dict]:
    """Keep the rows that attain the extreme value of ``column``.

    Ties are preserved: when two records share the highest value, both answer
    "which one is highest", and dropping one would under-report.
    """
    keyed: list[tuple[dict, float]] = []
    for entry in rows:
        value = _numeric_value((entry.get("values") or {}).get(_norm(column), ""))
        if value is None:
            continue
        keyed.append((entry, value))
    if not keyed:
        return rows
    target = max(value for _, value in keyed) if kind == "max" else min(value for _, value in keyed)
    return [entry for entry, value in keyed if value == target]
