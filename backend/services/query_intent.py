"""Query intent labels shared by retrieval budgeting and answer prompting.

The classifier is deliberately deterministic and model-free. It describes the
requested answer shape without rewriting the user's query or imposing a fixed
answer length on ordinary factual lookups.
"""

from __future__ import annotations

import re
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class QueryIntent:
    kind: str
    domain: str
    broad: bool
    target: str | None = None


@dataclass(frozen=True)
class ResponseLength:
    words: int | None = None
    unit: str | None = None
    explicit: bool = False


_WORD_LIMIT = re.compile(
    r"\b(?:in|within|approximately|about|around)?\s*(\d+)\s*[- ]?\s*words?\b",
    re.I,
)


# A quantity stated as a span of two numbers: "between 40% and 60%", "from 40 to
# 60 percent", "40%-60%". Both ends of the span belong to one column.
_RANGE_ENDPOINTS = re.compile(
    r"\b(?:between|from)\s+(\d{1,4}(?:[.,]\d{1,3})?)\s*(?:%|percent)?"
    r"\s+(?:and|to|through|till|until|-)\s+(\d{1,4}(?:[.,]\d{1,3})?)\s*(?:%|percent)?\b"
    r"|\b(\d{1,4}(?:[.,]\d{1,3})?)\s*(?:%|percent)?\s*-\s*"
    r"(\d{1,4}(?:[.,]\d{1,3})?)\s*(?:%|percent)\b",
    re.IGNORECASE,
)


def number_key(raw: str | float) -> str:
    """The form a stated quantity is keyed by, so "40", "40.0" and "40,0" agree."""
    value = float(str(raw).replace(",", ""))
    return str(int(value)) if value.is_integer() else str(value)


def range_relations(text: str) -> dict[str, str]:
    """The comparison each endpoint of a stated range stands for.

    The lower bound reads as ``>=`` and the upper as ``<=``, both ends included —
    the same reading the product already gives "at least" and "at most" — so a
    span runs over the compared quantities the single-sided wordings use instead of
    adding an operator every later stage would have to learn. One reading is shared
    by the filter that applies the range and by the cache that must not answer one
    bounded question from another.
    """
    relations: dict[str, str] = {}
    for match in _RANGE_ENDPOINTS.finditer(text or ""):
        endpoints = [group for group in match.groups() if group]
        if len(endpoints) != 2:
            continue
        low, high = sorted(endpoints, key=lambda raw: float(raw.replace(",", "")))
        relations[number_key(low)] = ">="
        relations[number_key(high)] = "<="
    return relations


def parse_response_length(question: str) -> ResponseLength:
    """Parse explicit response length, with configurable defaults for summaries."""
    text = question or ""
    explicit = _WORD_LIMIT.search(text)
    if explicit:
        return ResponseLength(words=max(1, int(explicit.group(1))), unit="word", explicit=True)
    if classify_query_intent(text).kind == "summary":
        brief_limit = max(1, int(os.getenv("RAG_BRIEF_SUMMARY_WORD_LIMIT", "50")))
        if re.search(r"\b(brief|concise|short)\b", text, re.I):
            return ResponseLength(words=brief_limit, unit="word")
        return ResponseLength(words=100, unit="word")
    other = re.search(r"(\d+)\s*(sentences?|paragraphs?)\b", text, re.I)
    if other:
        return ResponseLength(words=max(1, int(other.group(1))), unit=other.group(2).lower().rstrip("s"))
    return ResponseLength()


def retrieval_query(question: str) -> str:
    """Extract clean information need for retrieval, removing length/meta instructions."""
    query = _WORD_LIMIT.sub(" ", question or "")
    query = re.sub(r"\b(?:approximately|about|around|within)\b", " ", query, flags=re.I)
    # Remove conversational lead-ins for cleaner retrieval embeddings while preserving entities/names
    query = re.sub(
        r"^(?:can you (?:please )?(?:tell me|explain|describe|show me|give me)|please (?:tell me|explain|describe|show me|give me)|i would like to know|could you (?:please )?(?:tell me|explain|describe))\s+",
        "",
        query.strip(),
        flags=re.I,
    )
    query = re.sub(r"\s+", " ", query).strip(" ,.-?")
    return query or (question or "")


_SUMMARY = re.compile(r"\b(summar(?:y|ize|ise)|overview|key points|highlights)\b", re.I)
_STRUCTURED = re.compile(
    r"\b(table|spreadsheet|allocation details|roster|rows|records|entries"
    r"|(?:(?:table|cross)[- ]?)?join(?:ed)?(?=\s+(?:query|table|on\b|with\b)|s?\b(?!\s+(?:the|a|an|us|me|you|him|her|them|this|that|in|at|to|our|my|your|their))))\b",
    re.I,
)
_CROSS_DOCUMENT = re.compile(r"\b(across|both|and|along with|from each|multiple sources?|multiple documents?|compare|comparison|versus|\bvs\b|cross[- ]document)\b", re.I)
_COMPARISON = re.compile(r"\b(compare|comparison|versus|\bvs\b|differences? between)\b", re.I)
_STEP_BY_STEP = re.compile(r"\b(how\s+(?:do|can|to|should)\s+(?:i|we|an\s+employee|one)\s+(?:apply|submit|request|proceed|complete|use|enroll|register)|steps?\s+(?:to|for|in)|procedure\s+(?:to|for)|workflow\s+(?:for|to)|instructions?\s+(?:for|to))\b", re.I)
_COUNT = re.compile(r"\b(how\s+many|total\s+number\s+of|count\s+of|number\s+of\s+(?:all\s+)?(?:employees?|projects?|departments?|allocations?|records?|members?|items?|users?))\b", re.I)
_YES_NO = re.compile(r"^(?:is|are|does|do|can|could|will|should|has|have|was|were)\b(?!\s+(?:there\s+a\s+list|there\s+any\s+table))\s+.*\b(?:allowed|permitted|eligible|provided|available|required|mandatory|possible|support|covered)\b|\b(?:is\s+it\s+(?:allowed|permitted|possible|mandatory|required))\b", re.I)
_TIMELINE = re.compile(r"\b(timeline|milestones?|schedule|roadmap|start\s+date\s+and\s+end\s+date|dates?\s+for|when\s+(?:will|is|was|are)\s+.*(?:scheduled|planned|started|completed|initiated|deployed))\b", re.I)
_ENTITY_ATTRIBUTES = re.compile(r"\b(?:details?\s+(?:of|about|for)|profile\s+(?:of|for)|specifications?\s+(?:of|for)|overview\s+of\s+project)\b", re.I)
_CATEGORY = re.compile(r"\b(?:what\s+types?\s+of|what\s+categories?\s+of|which\s+types?\s+of|which\s+categories?\s+of|types?\s+of\s+leave|categories?\s+of)\b", re.I)
_MULTI_PART = re.compile(r"\b(?:what\s+is\s+[^,]+,\s*who\s+works\s+on\s+[^,]+,\s*and\s+(?:what|which)|who\s+works\s+on\s+[^,]+,\s*what\s+departments?\b.*\band\s+what\b)\b", re.I)
# A set-enumeration ask takes a plural subject ("which employees work..."). The
# singular forms ("which room is assigned...", "which project is associated...")
# name one record and must not be widened into a list request.
_LIST = re.compile(r"\b(list|enumerate|all|every|which items|what are the|which\s+\w+\s+(?:belong|work|are|were|have))\b", re.I)
_PERSON_LOOKUP = re.compile(r"\b(who|employee|person|people|staff|works on|assigned to)\b", re.I)
_BROAD_ASK = re.compile(r"\b(tell me about|describe|explain|overview|summari[sz]e)\b", re.I)
_BROAD_ASK_WHAT_IS = re.compile(r"\bwhat\s+is\b(?!\s+\w+\s*'s|\s+the\s+\w+\s+of)", re.I)
_SPECIFIC_SIGNAL = re.compile(
    r"\b(how many|when|where|which (?:person|employee|project|date|amount)|"
    r"percentage|budget|password|eligibility|deadline|limit|number of|"
    r"email|contact|phone|salary|designation|floor|room|date of birth|"
    r"join(?:ing)? date|role|department|location|id\b|allocated|reporting)\b",
    re.I,
)

# A scenario / contingency question posits a hypothetical situation ("if X is
# absent", "were X to resign") and asks what would be affected and what
# documented arrangements exist. Both halves are required so that ordinary
# lookups that merely mention "affected" or "records" are not diverted.
_SCENARIO_TRIGGER = re.compile(
    r"(?:\b(?:if|suppose|supposing|assuming|given\s+that|in\s+the\s+event)\b"
    r"|\bwere\s+to\b|\bwas\s+to\b|\bwould\s+be\b|\bwhat\s+(?:would|could|may|might)\b"
    r"|\bunexpectedly\b|\bunplanned\b|\bsuddenly\b|\bunavailab\w*\b"
    r"|\babsent\b|\babsence\b|\babsentee\w*\b|\bresigns?\b|\bresignation\b"
    r"|\bno\s+longer\s+(?:available|with)\b|\bsteps?\s+down\b|\bon\s+leave\b)",
    re.I,
)
_SCENARIO_IMPACT_ASK = re.compile(
    r"(?:\bback[- ]?ups?\b|\bcontingenc\w*|\bcoverage\b|\bfallback\b|\bdeput\w*"
    r"|\bdelegat\w*|\bsuccessor\w*|\bhandover\b|\bhand[- ]over\b|\breassign\w*"
    r"|\baffected\b|\bimpact(?:s|ed)?\b|\bimplications?\b|\bat\s+risk\b"
    r"|\barrangements?\b|\bresponsibilit\w*\s+(?:may|might|would|could)\b"
    r"|\b(?:may|might|would|could)\s+be\s+affected\b|\bconsequences?\b)",
    re.I,
)


def is_scenario_impact_question(question: str) -> bool:
    """True when a question reasons about a hypothetical situation's impact.

    Requires both a hypothetical trigger and an impact/arrangement ask, so plain
    factual, roster, and incident lookups keep their existing classification.
    """
    text = " ".join((question or "").strip().split())
    if not text:
        return False
    return bool(_SCENARIO_TRIGGER.search(text) and _SCENARIO_IMPACT_ASK.search(text))


_CODE_SIGNAL = re.compile(
    r"\b(?:code|codebase|source\s+code|repository|repo|function|method|class|module|"
    r"interface|import|dependencies|functionality|api\s+endpoint|route|controller|service|repository|"
    r"frontend|backend|database\s+connection|execution\s+flow|trace\s+the\s+flow)\b|"
    r"\b[\w./-]+\.(?:py|js|jsx|mjs|cjs|ts|tsx|java|c|cc|cpp|cxx|h|hpp|cs|go|rs|php|rb|kt|swift|dart|sql|sh|ps1|html|css|scss|json|ya?ml|xml|md)\b",
    re.I,
)
_CODE_IDENTIFIER = re.compile(r"\b([A-Za-z_$][\w$]*)\s*\(\s*\)")
_CODE_TARGET = re.compile(r"\b(?:explain|describe|what\s+does|what\s+is\s+the\s+purpose\s+of)\s+(?:the\s+)?(?:function|method|class)?\s*([A-Za-z_$][\w$]*)\b", re.I)
_CODE_FILE_ASK = re.compile(r"\b(?:which|what)\s+file\s+(?:contains|handles|defines|has|is responsible for)\b", re.I)

# A per-line walkthrough asks for coverage of every line, not the shape of an
# answer. Both the "line by line" wording and the per-line phrasings ("each
# line", "every line") are distinct from a whole-file overview, which explains
# the file's role and definitions without walking its lines.
_LINE_BY_LINE = re.compile(
    r"\b(?:line[\s-]?by[\s-]?line|line[\s-]?wise|"
    r"each\s+(?:single\s+)?line|every\s+(?:single\s+)?line|per\s+line)\b",
    re.I,
)

# Every extension the ingestion layer treats as source or configuration. Document
# formats (pdf/docx/xlsx/pptx/images) are deliberately absent: naming one of those
# must keep using the document-scoping paths that already handle them.
_SOURCE_FILE_EXTENSION = r"(?:py|pyw|js|jsx|mjs|cjs|ts|tsx|java|kt|kts|scala|groovy|gradle|clj|cljs|c|h|cpp|cc|cxx|hpp|hxx|cs|go|rs|php|rb|swift|dart|lua|sh|bash|zsh|ps1|bat|cmd|sql|pl|pm|ex|exs|erl|hrl|html|htm|css|scss|less|vue|svelte|json|jsonl|yaml|yml|toml|xml|properties|conf|cfg|config|ini)"
# A name ends at a word boundary, not at any punctuation: "Explain admit_router.py."
# is a sentence whose final period belongs to the sentence, so only a following
# word character or another extension segment (.py.bak) means the name continues.
_NAMED_SOURCE_FILE = re.compile(
    r"(?<![\w.-])([\w.-]*\w\." + _SOURCE_FILE_EXTENSION + r")(?![\w-])(?!\.\w)",
    re.I,
)
_SOURCE_FILE_FULL = re.compile(r"[\w.-]*\w\." + _SOURCE_FILE_EXTENSION, re.I)
# A whole-file ask wants the file covered, not one symbol from it. Asking what a
# named route or function does stays narrow and keeps the normal top-k path.
_WHOLE_FILE_ASK = re.compile(
    r"\b(?:explain\w*|describ\w*|walk\s+(?:me\s+)?through|step(?:s)?[- ]by[- ]step|overvie\w*|"
    r"summar\w+|break\s?down|purpose|structure|responsibilit\w*|functionality|"
    r"shorten\w*|simplif\w*|condens\w*|refactor\w*|reduc\w*|minif\w*|"
    r"each\s+(?:function|method|endpoint|route|class|model|request|section|part|definition)|"
    r"all\s+(?:the\s+)?(?:functions|methods|endpoints|routes|classes|models)|"
    r"how\s+(?:a|an|the)\s+\w+\s+is\s+processed|trace)\b",
    re.I,
)
_SHORTEN_CODE_ASK = re.compile(
    r"\b(?:shorten\w*|simplif\w*|condens\w*|refactor\w*|minif\w*|make\s+(?:the\s+)?code\s+shorter)\b",
    re.I,
)


def extract_code_target(question: str) -> str | None:
    """Return an explicitly named function/class/file target, if present."""
    call = _CODE_IDENTIFIER.search(question or "")
    if call:
        return call.group(1)
    named_files = extract_named_source_files(question or "")
    if named_files:
        return named_files[0]
    match = _CODE_TARGET.search(question or "")
    if match:
        candidate = match.group(1)
        if candidate.casefold() not in {"this", "that", "it", "the", "my", "our", "project", "file", "code"}:
            return candidate
    filename = re.search(r"\b([\w.-]+\.(?:py|js|jsx|mjs|cjs|ts|tsx|java|c|cc|cpp|cxx|h|hpp|cs|go|rs|php|rb|kt|swift|dart|sql|sh|ps1|html|css|scss|json|ya?ml|xml|md))\b", question or "", re.I)
    return filename.group(1) if filename else None


def looks_like_source_file(value: str | None) -> bool:
    """True when a retrieval target names a source/config file, not a symbol.

    A path is judged by its last segment, so ``backend/routers/x.py`` and
    ``x.py`` are both file references while ``send_html`` is not.
    """
    text = (value or "").strip().replace("\\", "/")
    if not text:
        return False
    return bool(_SOURCE_FILE_FULL.fullmatch(text.rsplit("/", 1)[-1]))


def extract_named_source_files(question: str) -> list[str]:
    """Return the source files a question names, in mention order.

    Names are reduced to their basename because the document registry keys a
    document by basename; a directory prefix in the question narrows which copy
    is meant, but it is not part of the document's identity.
    """
    found: list[str] = []
    seen: set[str] = set()
    for match in _NAMED_SOURCE_FILE.finditer(question or ""):
        name = match.group(1).replace("\\", "/").rsplit("/", 1)[-1]
        if name.casefold() in seen:
            continue
        seen.add(name.casefold())
        found.append(name)
    return found


def requests_whole_file_explanation(question: str) -> bool:
    """True when the question asks for a source file to be explained as a whole.

    Whole-file markers (explain/describe/step by step/each function/trace) ask
    for coverage of the file; a narrow symbol or route lookup does not, and must
    keep the ordinary ranked-top-k path instead of loading the entire file.
    """
    return bool(_WHOLE_FILE_ASK.search(question or ""))


def requests_line_by_line_explanation(question: str) -> bool:
    """True when the question asks for a per-line walkthrough of code.

    This is a distinct answer shape, not a whole-file overview: every meaningful
    line is explained in place instead of summarising the file's definitions.
    """
    return bool(_LINE_BY_LINE.search(question or ""))


def classify_query_intent(question: str) -> QueryIntent:
    """Classify answer shape and broad domain without question-specific rules."""
    text = " ".join((question or "").strip().split())
    lowered = text.casefold()
    policy = bool(re.search(r"\b(policy|handbook|leave|security guidelines|security rules|procedure|guideline)\b", lowered))
    project = bool(re.search(r"\b(project|portfolio|initiative|allocation)\b", lowered))
    domain = "policy" if policy else "project" if project else "general"

    code_signal = bool(_CODE_SIGNAL.search(text) or _CODE_FILE_ASK.search(text))
    target = extract_code_target(text)
    # A per-line walkthrough is decided before every other code shape: it asks
    # for each line of whatever code the question names or the retrieval finds,
    # so it is neither a whole-file overview nor a single-symbol lookup. It is
    # scoped to a source file only when the question names one — the stray word
    # a "each line of this code" phrasing leaves behind is not a target.
    if requests_line_by_line_explanation(text):
        named_files = extract_named_source_files(text)
        return QueryIntent(
            "code_line_by_line_explanation",
            "code",
            False,
            named_files[0] if named_files else None,
        )
    if not code_signal and is_scenario_impact_question(text):
        return QueryIntent("scenario_impact", domain, False)
    if _STRUCTURED.search(text):
        return QueryIntent("structured_table", domain, False)
    if code_signal:
        lower = text.casefold()
        # A question that names a source file and asks for the file to be
        # explained is a whole-file request, even when it goes on to enumerate
        # the kinds of definitions inside it ("each function and endpoint").
        # Deciding this first keeps such a question from being narrowed to one
        # symbol, which is what made the file's own chunks unretrievable.
        if looks_like_source_file(target) and requests_whole_file_explanation(text):
            return QueryIntent("code_file_explanation", "code", True, target)
        if re.search(r"\b(?:function|method)\b|\b\w+\s*\(\s*\)", lower):
            return QueryIntent("code_function_explanation", "code", False, target)
        if re.search(r"\bclass\b", lower):
            return QueryIntent("code_class_explanation", "code", False, target)
        if re.search(r"\b(?:api|endpoint|route)\b", lower):
            return QueryIntent("code_api_explanation", "code", False, target)
        if re.search(r"\b(?:error|exception|fail(?:s|ure|ed)?|handling)\b", lower):
            return QueryIntent("code_error_analysis", "code", False, target)
        if re.search(r"\b(?:dependenc(?:y|ies)|imports?)\b", lower):
            return QueryIntent("code_dependency_analysis", "code", False, target)
        if re.search(r"\b(?:flow|trace|after|when .* called|submits?)\b", lower):
            return QueryIntent("code_flow_explanation", "code", False, target)
        if re.search(r"\b(?:architecture|structure|components?|data flow)\b", lower):
            return QueryIntent("code_architecture_explanation", "code", True, target)
        if re.search(r"\b(?:project|codebase|repository|repo)\b.*\b(?:functionality|overview|works?|architecture|purpose)\b|\b(?:functionality|architecture)\b.*\b(?:project|codebase|repository|repo)\b", lower):
            return QueryIntent("code_project_explanation", "code", True, target)
        if _CODE_FILE_ASK.search(text) or re.search(r"\b(?:file|filename)\b", lower):
            return QueryIntent("code_file_explanation", "code", False, target)
        if re.search(r"\b(?:frontend|backend|cross[- ]file|relationship|communicates? with|between these files)\b", lower):
            return QueryIntent("code_cross_file_analysis", "code", True, target)
        if re.search(r"\b(?:project|codebase|repository|repo)\b", lower):
            return QueryIntent("code_project_explanation", "code", True, target)
        return QueryIntent("code_search", "code", False, target)
    if _SUMMARY.search(text):
        return QueryIntent("summary", domain, True)
    if _COMPARISON.search(text):
        return QueryIntent("comparison", domain, False)
    if _STEP_BY_STEP.search(text):
        return QueryIntent("step_by_step", domain, False)
    if _COUNT.search(text):
        return QueryIntent("count", domain, False)
    if _TIMELINE.search(text):
        return QueryIntent("date_timeline", domain, False)
    if _MULTI_PART.search(text):
        return QueryIntent("multi_part", domain, True)
    if _CATEGORY.search(text):
        return QueryIntent("category", domain, False)
    if _ENTITY_ATTRIBUTES.search(text):
        return QueryIntent("entity_attributes", domain, False)
    if _CROSS_DOCUMENT.search(text):
        return QueryIntent("cross_document", domain, True)
    if _LIST.search(text):
        return QueryIntent("list", domain, False)
    if _PERSON_LOOKUP.search(text):
        return QueryIntent("person_entity_lookup", domain, False)
    if _YES_NO.search(text):
        return QueryIntent("yes_no", domain, False)

    # A specific signal overrides broad-ask patterns so that questions like
    # "What is the email of EMP001?" or "What is Aarav's designation?" are
    # classified as specific_factual rather than broad_information.
    has_specific = bool(_SPECIFIC_SIGNAL.search(text))
    if has_specific:
        return QueryIntent("specific_factual", domain, False)

    # "tell me about / describe / explain / overview" without any specific signal
    # is genuinely broad; "what is" alone without a possessive or "of" is also broad.
    has_broad = bool(
        _BROAD_ASK.search(text)
        or (
            _BROAD_ASK_WHAT_IS.search(text)
            and not re.search(r"'s\b|\bof\s+\w", text, re.I)
        )
    )
    return QueryIntent("broad_information" if has_broad else "specific_factual", domain, has_broad)


def broad_context_limit(question: str, configured_limit: int) -> int:
    """Allow one extra evidence chunk for genuinely broad questions only."""
    intent = classify_query_intent(question)
    if intent.broad or intent.kind in {
        "cross_document", "comparison", "multi_part", "scenario_impact", "code_project_explanation",
        "code_architecture_explanation", "code_cross_file_analysis",
        "code_line_by_line_explanation",
    }:
        return configured_limit + 1
    return configured_limit


# How many distinct evidence demands each answer shape carries. ``simple``
# shapes (a single fact, record, count, or date) are answered from a focused
# set; the other four need evidence for more than one sub-question, entity, step
# or relationship and therefore earn a bounded retrieval-depth bonus.
_COMPLEXITY_BY_INTENT: dict[str, str] = {
    "comparison": "comparative",
    "multi_part": "multi_part",
    "cross_document": "multi_part",
    "list": "multi_part",
    "category": "multi_part",
    "broad_information": "multi_part",
    "step_by_step": "procedural",
    "summary": "analytical",
    "scenario_impact": "analytical",
}


@dataclass(frozen=True)
class QueryComplexity:
    """The evidence demand of a question and the level that names it.

    ``level`` is one of ``simple``, ``multi_part``, ``comparative``,
    ``procedural`` or ``analytical``. ``requirement_count`` records how many
    discrete information requirements were supplied, so a caller can widen
    retrieval even when the raw wording looks simple.
    """

    level: str
    requirement_count: int = 0

    @property
    def is_complex(self) -> bool:
        return self.level != "simple"


def classify_query_complexity(question: str, requirement_count: int = 0) -> QueryComplexity:
    """Classify how much evidence a question needs, in five bounded levels.

    The level is derived from the existing intent classifier rather than a
    second, competing decomposition: a comparison is ``comparative``, a
    multi-part or cross-document ask is ``multi_part``, a how-to is
    ``procedural``, and a summary or scenario-impact question is ``analytical``.
    A question the intent classifier reads as simple is promoted to
    ``multi_part`` only when it actually supplied more than one information
    requirement, so decomposition always wins over surface wording.
    """
    intent = classify_query_intent(question)
    level = _COMPLEXITY_BY_INTENT.get(intent.kind, "simple")
    if level == "simple" and requirement_count > 1:
        level = "multi_part"
    return QueryComplexity(level=level, requirement_count=max(0, requirement_count))


# Comparison questions name two subjects joined by a comparison cue. Splitting
# them lets each subject earn its own retrieval pass while the original question
# stays the base query.
_COMPARISON_SUBJECTS = re.compile(
    r"\b(?:compare(?:\s+and\s+contrast)?|comparison\s+of|contrast)\s+(.+?)\s+"
    r"(?:and|with|versus|vs\.?)\s+(.+)$"
    r"|\bdifferences?\s+(?:between|among)\s+(.+?)\s+(?:and|versus|vs\.?)\s+(.+)$",
    re.I,
)
# A second, independent ask usually starts with its own question word after a
# conjunction or separator: "What is the leave policy and who approves it?".
# A conjunction followed by a noun phrase ("purpose and scope of the handbook")
# is one compound object, not two questions, and is deliberately left unsplit.
_MULTI_ASK_SPLIT = re.compile(
    r"\s*;\s*"
    r"|\s*,\s*(?=(?:and\s+)?(?:what|who|when|where|why|how|which|whose)\b)"
    r"|\s+\band\b\s+(?=(?:what|who|when|where|why|how|which|whose|"
    r"is|are|was|were|does|do|did|can|could|should|will|would)\b)",
    re.I,
)
_VERSUS_ONLY = re.compile(r"^(.+?)\s+(?:versus|vs\.?)\s+(.+?)$", re.I)


def _strip_subquery(text: str) -> str:
    cleaned = " ".join(text.split()).strip(" \t\r\n,;:.?!-")
    # A comma-separated second ask keeps its conjunction ("..., and what ...").
    # The conjunction is not part of the information need.
    cleaned = re.sub(r"^(?:and|also|plus)\b[,\s]*", "", cleaned, flags=re.I)
    return cleaned.strip(" \t\r\n,;:.?!-")


def decompose_query(question: str, max_parts: int = 4) -> list[str]:
    """Split a multi-demand question into focused retrieval subqueries.

    Only questions with two or more explicit demands are decomposed: a
    comparison names two subjects, and a multi-ask question poses a second
    question word after a separator. A compound noun phrase ("the purpose and
    scope of the handbook") is a single demand and is returned unsplit. The
    original question is never rewritten — callers keep it as the base query
    and add these as supplementary retrieval passes.
    """
    text = " ".join((question or "").split())
    if not text or max_parts < 2:
        return []

    parts: list[str] = []
    comparison = _COMPARISON_SUBJECTS.search(text)
    if comparison:
        values = [group for group in comparison.groups() if group is not None]
        if len(values) == 2:
            parts = values
    if not parts:
        versus = _VERSUS_ONLY.match(text)
        if versus:
            parts = [versus.group(1), versus.group(2)]
    if not parts:
        pieces = _MULTI_ASK_SPLIT.split(text)
        if len(pieces) >= 2:
            parts = pieces

    focused: list[str] = []
    seen: set[str] = set()
    for part in parts:
        cleaned = _strip_subquery(part)
        if len(cleaned) < 3:
            continue
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        focused.append(cleaned)
    # One piece is not a decomposition; return nothing so the caller keeps the
    # original query as its only retrieval requirement.
    return focused[:max_parts] if len(focused) >= 2 else []


def answer_shape_directive(question: str) -> str:
    """Prompt guidance matching the requested scope while retaining grounding."""
    intent = classify_query_intent(question)
    length = parse_response_length(question)

    if intent.kind == "scenario_impact":
        return (
            "This is a scenario or contingency question: it describes a hypothetical "
            "situation and asks what would be affected and what documented arrangements "
            "exist. Answer it using exactly these four labelled sections, in this order, "
            "and never merge them into one another:\n"
            "  1. `### Verified From Records` — only what the retrieved records state "
            "verbatim: identity, role title, allocation, reporting manager, dates, status. "
            "Attach the source file and row/page to each item.\n"
            "  2. `### Potentially Affected Activities (Inferred)` — reasonable "
            "implications, each explicitly framed as an inference and never as a documented "
            "fact. If there is nothing you can reasonably infer, say so.\n"
            "  3. `### Documented Arrangements` — only procedures an actual retrieved source "
            "states, closely paraphrased or quoted with that source's file and page/section.\n"
            "  4. `### Not Found In The Retrieved Evidence` — every part of the question no "
            "retrieved source answers.\n"
            "Ground identity and role claims in the real project and employee records. "
            "CRITICAL: a job title, designation, or role label never by itself documents "
            "specific duties, task ownership, testing or validation responsibilities, "
            "approval or sign-off authority, or deployment rights. Report only the title the "
            "record shows, and move any duty you cannot source into the inferred section. "
            "A reporting manager, supervisor, senior colleague, or escalation path is NOT a "
            "documented backup, deputy, or delegate unless a retrieved source explicitly "
            "names that person or role as covering the activity. When no named backup or "
            "delegation appears in the evidence, state that it was not found in the retrieved "
            "evidence — never claim that no such arrangement exists anywhere, and never "
            "promote a manager or teammate to fill the gap. Use every relevant retrieved "
            "policy and procedure source, not only the structured records. If two sources "
            "conflict, report both with their sources instead of silently choosing one.\n"
            "CRITICAL — Unnamed person scenarios: When the scenario describes a change "
            "affecting a person without naming one (e.g., 'if an employee resigns'), "
            "begin with generic role, team, reporting, and project dependencies supported "
            "by retrieved records. Do not imply that a particular named employee has "
            "resigned or will resign. Do not turn one hypothetical resignation into "
            "multiple separate employee-resignation scenarios unless the user explicitly "
            "requests comparison or the extra scenarios are necessary and clearly labeled "
            "as illustrative. Use specific employee IDs only when they materially help "
            "explain a documented dependency. If specific roles or reporting relationships "
            "are relevant, explain that they are documented relationships, not evidence "
            "that those employees are leaving. Never infer a person's identity from a "
            "department match alone. Distinguish verified reporting structures from "
            "hypothetical operational consequences. Identify missing information such as "
            "the affected role, critical responsibilities, backup personnel, and system "
            "ownership where relevant.\n"
            "CRITICAL — Proposed versus documented values: When the scenario proposes "
            "changing a value (e.g., 'change from 20 days to 25 days'), explicitly "
            "distinguish between: (1) the documented current value confirmed by cited "
            "policy, (2) the user-proposed value, (3) any user-supplied hypothetical "
            "starting value that differs from the documented baseline, and (4) separate "
            "source examples (e.g., a documented illustrative change from 24 to 26 days). "
            "Never silently replace the user's proposed values with values from another "
            "example. Never describe a hypothetical baseline as the actual current policy "
            "when the cited source establishes a different baseline. Explain mismatches "
            "between the user's assumption and the documented baseline. Where relevant, "
            "describe the impact of moving from the documented baseline while clearly "
            "acknowledging the mismatch. Avoid inventing accrual rules, proration, "
            "eligibility, carry-forward calculations, payroll behavior, or effective dates "
            "unless the records confirm them. Mark HR-system changes, balance recalculations, "
            "and communications as proposed actions or potential impacts unless the records "
            "confirm they have already occurred.\n"
            "CRITICAL — Security-incident scenarios: Keep the hypothetical incident "
            "distinct from historical incidents. Use historical incidents as contextual "
            "examples only when clearly labeled as such. Do not imply that a historical "
            "incident caused, is connected to, or predicts the hypothetical incident unless "
            "the evidence explicitly establishes that relationship. Identify affected "
            "projects only when the retrieved records support their relationship to the "
            "shared infrastructure. Distinguish documented infrastructure dependencies "
            "from inferred consequences. Do not invent vulnerabilities, data loss, compromise, "
            "outages, or incident severity. Preserve source citations and explain when "
            "actual affected workloads or system dependencies require verification.\n"
            "CRITICAL — Decision comparisons: When the question asks to compare "
            "alternatives and a comparison analysis is provided in the context, use the "
            "actual calculated risk scores and risk levels returned by the comparison "
            "workflow. Explain the major factors contributing to each score. Show the "
            "relevant confirmed impacts, inferred impacts, assumptions, conflicts, and "
            "missing evidence from the comparison analysis. Compute risk-score differences "
            "from the actual returned scores. Rank alternatives using the existing documented "
            "scoring and ranking logic. Do not fabricate scores, likelihood values, cost "
            "estimates, or probability percentages. Do not declare an option objectively "
            "safest merely because it appears operationally conservative. If required "
            "evidence or scoring inputs are missing, say that a reliable ranking cannot "
            "yet be established. Clearly distinguish model-generated qualitative analysis "
            "from the deterministic application-calculated score. Include the governance "
            "warning that the analysis is advisory and requires human approval."
        )

    if intent.kind == "code_line_by_line_explanation":
        return (
            "This is a line-by-line code explanation request. Walk through the supplied source "
            "code one meaningful line at a time, in the order the lines appear, and never replace "
            "the walkthrough with a summary of a function or of a group of lines. For every "
            "meaningful line, use exactly this structure:\n"
            "  **Line N: `the exact source line`**\n"
            "  **Syntax explanation:** one bullet for each keyword, decorator, function or variable "
            "name, parameter, argument, operator, and punctuation mark on that line, saying what "
            "that part means;\n"
            "  **Meaning of this line:** one or two short sentences in simple English stating what "
            "this line does;\n"
            "  **How it fits:** one sentence stating how the line interacts with the surrounding "
            "code and why it is needed.\n"
            "Number each line from the line numbers the evidence carries: an evidence block's "
            "location range states the first source line it holds, so the first line of that block "
            "is that number. Never invent a line number. When no line number is available, keep the "
            "source order and head the line with its exact text instead of a number. Explain every "
            "meaningful line individually — imports, decorators, class and function definitions, "
            "assignments, conditions, loops, exceptions, return statements, and expressions — and "
            "do not skip a line merely because several lines belong to the same function. When one "
            "line holds several statements or a complex expression, break it into smaller parts and "
            "explain each part separately. Explain a function call (which function is called, the "
            "arguments it receives, and what the source shows it returns), an API route (its HTTP "
            "method, URL path, parameters, response, and error handling), a condition or exception "
            "(what happens on each branch), an import (what is imported and how the code uses it), "
            "and a class (its definition, attributes, methods, constructor, and inheritance) only "
            "where the supplied source shows it. Add a short example or analogy only when it helps "
            "make a difficult concept clear. Blank lines may be preserved for structure with no "
            "explanation. Stay strictly inside the supplied code: never invent code, line numbers, "
            "parameters, or behaviour, and never present an inference as something the code states. "
            "Explain each line's own text rather than restating the whole file as prose. If the code "
            "is too long for one answer, divide the walkthrough into numbered sections, keep them in "
            "source order, and state plainly where you stopped and which lines remain."
        )
    if intent.kind == "code_function_explanation":
        return "Explain the named function or method first. Describe its purpose, inputs, validation, processing, outputs, exceptions, and directly evidenced calls or dependencies. Cite its source file and line range. Do not invent behavior absent from the code."
    if intent.kind == "code_class_explanation":
        return "Explain the requested class first: its responsibility, important fields and methods, dependencies, and how it is used in the supplied code. Cite the file and line ranges. Keep claims grounded in the source."
    if intent.kind == "code_file_explanation":
        shorten_note = (
            " Because the user asked to shorten or simplify the code, first explain the file "
            "and what each function does, then provide the shortened/simplified code grounded "
            "strictly in those functions, and end with a brief summary."
            if _SHORTEN_CODE_ASK.search(question or "")
            else " End with a concise `### Summary` section summarizing what the file accomplishes overall."
        )
        return (
            "Explain the requested file's role and what each function, method, or route handler "
            "inside it does (purpose, inputs, processing, outputs, and key calls), working through "
            "the supplied chunks in the order their line ranges appear so models and helpers are "
            "explained before the code that uses them. Cite the file and relevant line ranges. "
            "Report an endpoint's method and path only from the route decorator shown in the "
            "supplied source, and attribute imports and module-level setup to the range that "
            "contains them. Describe only what this file itself implements: for an imported service "
            "show the call this file makes to it, never the service's internals, which are not in "
            "evidence. If the evidence marks part of the file as not retrieved, report that part "
            "as not retrieved instead of describing it."
            + shorten_note
        )
    if intent.kind == "code_project_explanation":
        return "Give a project-level overview first: purpose, entry points, major components, key functions/modules, frontend/backend structure, data and API flows, and integrations only where the supplied files support them, followed by a concise summary. Cite each relevant file. State when a layer is not represented in the evidence."
    if intent.kind == "code_architecture_explanation":
        return "Describe the architecture from the supplied entry points, configuration, routes, services, and modules. Explain evidenced component relationships and data flow, cite each file, and do not guess missing layers."
    if intent.kind == "code_flow_explanation":
        return "Trace the supported execution flow in order from the relevant caller or route through the functions it invokes and the returned result. Cite each file and line range, and do not infer an unshown step."
    if intent.kind == "code_cross_file_analysis":
        return "Explain the cross-file relationship using only explicit imports, calls, routes, API requests, or shared types found in the evidence. Present the direction of the relationship and cite every supporting file. Do not invent links."
    if intent.kind == "code_dependency_analysis":
        return "List the module's direct imports and distinguish external packages from internal modules when the source makes that clear. Explain only dependencies supported by the retrieved code and cite the file."
    if intent.kind == "code_api_explanation":
        return "Identify the API route or endpoint, HTTP method and path if shown, its handler, downstream calls, request/response behavior, and relevant validation. Cite the route and supporting files."
    if intent.kind == "code_error_analysis":
        return "Explain the relevant failure path: the operation that can fail, handling or exception behavior, returned error, and callers that respond to it. Cite the supporting file and line ranges; say if the code does not show a handler."
    if intent.kind == "code_search":
        return "Answer with the exact matching source file and function, class, route, or configuration block found in the code. Cite file paths and line ranges. If no matching code is present, say so plainly."

    if intent.kind == "summary":
        limit = f" Target about {length.words} words." if length.words else ""
        return (
            "This is a document or topic summary request. Synthesize the main "
            "evidence-supported topics and material qualifications across the "
            "supplied sections. Represent distinct sections when evidence is "
            "available; do not focus on one passage or introduce unsupported "
            "facts. Follow the requested summary format and length." + limit
        )
    if intent.kind == "step_by_step":
        return (
            "The user is asking for steps or a procedure. Present the answer as clear, "
            "numbered sequential steps (1. ..., 2. ..., 3. ...). Ground every step "
            "strictly in the retrieved context without adding unverified instructions."
        )
    if intent.kind == "count":
        return (
            "The user is asking for a count or total number. State the exact number prominently "
            "in a complete, self-contained sentence that names what is counted and its "
            "scope. State only the number the retrieved evidence supports. "
            "Include the subject and context from the question."
        )
    if intent.kind == "yes_no":
        return (
            "The user is asking a yes/no question. Begin the answer directly with '**Yes.**' or '**No.**', "
            "followed by the supporting evidence and relevant policy rules from the retrieved context. "
            "Never make an unsupported yes/no assertion."
        )
    if intent.kind == "date_timeline":
        return (
            "The user is asking for dates, milestones, or a timeline. Use a chronological Markdown table "
            "(| Milestone | Date | Description |) or structured date bullet points strictly matching the retrieved evidence."
        )
    if intent.kind == "category":
        return (
            "The user is asking for categories, types, or options. Present each distinct category "
            "as a bold bullet point (`- **Category Name**: Description`) with a clear heading."
        )
    if intent.kind == "entity_attributes":
        return (
            "The user is asking for details of an entity. Format with a clear heading `### [Entity Name]` "
            "followed by attributes as key-value bullet points (`- **Attribute:** Value`). "
            "If an attribute is not found, state 'Not specified in the available context'."
        )
    if intent.kind == "multi_part":
        return (
            "The user is asking a multi-part question. Ensure EVERY requested component is explicitly "
            "answered under clear subheadings or in a consolidated table so no part is omitted."
        )
    if intent.broad and intent.domain == "policy" and intent.kind != "cross_document":
        return (
            "This is a broad policy or handbook request. Give a concise, useful "
            "structured summary of the relevant policy sections. Include the "
            "actual rules, categories, conditions, eligibility, limits, and "
            "exceptions that appear in the supplied evidence. If a detail is "
            "not present, do not imply that it is."
        )
    if intent.broad:
        return (
            "This is a broad information request. Synthesize the relevant "
            "evidence into a concise, informative answer and preserve material "
            "conditions and exceptions."
        )
    if intent.kind == "comparison":
        return (
            "Compare the requested items directly using a clean Markdown table (| Aspect | Item 1 | Item 2 |) "
            "or side-by-side points, keeping each claim tied to its supporting evidence."
        )
    if intent.kind == "list":
        return "List the relevant evidence-supported items and include material qualifications where supplied."
    if intent.kind == "person_entity_lookup":
        return (
            "Answer the requested person or entity lookup directly, preserving "
            "distinct records and fields. "
            "IMPORTANT: never return a bare employee ID as the complete "
            "answer to a question asking for a person's name, role, or attribute — "
            "resolve the ID to the person's actual name and the relevant details the "
            "evidence states, and give them in a sentence that also names the subject "
            "of the question. No name, ID or value may appear in your answer unless a "
            "retrieved record states it. "
            "Never return a standalone value without the surrounding entity and context from the question."
        )
    # specific_factual (and fallthrough)
    return (
        "Answer the specific factual question directly with only the details needed to resolve it. "
        "IMPORTANT: always write a complete, self-contained sentence that includes both the subject "
        "from the question and the answer value — never a bare number, ID, name, date, or "
        "single word. State only values the retrieved evidence gives; nothing in your answer may be "
        "wording taken from these instructions."
    )
