from backend.services.query_intent import (
    answer_shape_directive,
    broad_context_limit,
    classify_query_intent,
    parse_response_length,
    retrieval_query,
)
from backend.services.query_requirements import analyze_query


def test_classifies_broad_policy_summary_and_factual_requests():
    policy = classify_query_intent("What is our company leave policy?")
    assert (policy.kind, policy.domain, policy.broad) == ("broad_information", "policy", True)
    assert classify_query_intent("Summarize the employee handbook").kind == "summary"
    assert classify_query_intent("What is the password length requirement?").kind == "specific_factual"


def test_classifies_structured_comparison_and_person_queries():
    assert classify_query_intent("Show the project allocation details as a table").kind == "structured_table"
    assert classify_query_intent("Compare the vendor and security policies").kind == "comparison"
    assert classify_query_intent("Who works on Project Alpha?").kind == "person_entity_lookup"
    assert classify_query_intent("What do the vendor contract and security policy say?").kind == "cross_document"


def test_only_broad_information_requests_get_one_extra_context_slot():
    assert broad_context_limit("What is the company leave policy?", 4) == 5
    assert broad_context_limit("Summarize the handbook", 4) == 5
    assert broad_context_limit("Who is EMP001?", 4) == 4
    assert broad_context_limit("List all employees", 4) == 4


def test_policy_prompt_requires_relevant_rules_without_fixed_answer_length():
    directive = answer_shape_directive("What is our leave policy?")
    assert "rules, categories, conditions, eligibility, limits, and exceptions" in directive
    assert "not present" in directive
    assert "word" not in directive.lower()


def test_broad_document_requests_get_specific_retrieval_requirements():
    assert analyze_query("Summarize the employee handbook").keys == ["employee_handbook"]
    assert analyze_query("What is the security policy?").keys == ["security_policy"]
    assert analyze_query("What are the security guidelines?").keys == ["security_policy"]
    assert analyze_query("What is the vendor contract about?").keys == ["vendor_contract"]
    assert set(analyze_query("Compare the vendor contract and security policy").keys) == {
        "security_policy",
        "vendor_contract",
    }
    assert "employee_handbook" not in analyze_query("security guidelines policy handbook").keys
    assert analyze_query("Summarize the handbook").keys == ["employee_handbook"]


def test_summary_length_parser_honors_explicit_limits_and_defaults():
    assert parse_response_length("summarize the employee handbook").words == 100
    assert parse_response_length("summarize the employee handbook in 50 words").words == 50
    assert parse_response_length("give me a 100-word summary of the employee handbook").words == 100
    assert parse_response_length("give me a brief summary of the handbook").words == 50
    assert "50" not in retrieval_query("summarize the employee handbook in 50 words")
    assert classify_query_intent("summarize the employee handbook in 50 words").kind == "summary"


def test_shorten_and_explain_code_file_require_per_function_explanation_and_summary():
    from backend.services.query_intent import answer_shape_directive

    shorten_intent = classify_query_intent("shorten the code in auth.py")
    assert shorten_intent.kind == "code_file_explanation"
    assert shorten_intent.target == "auth.py"
    shorten_rules = answer_shape_directive("shorten the code in auth.py")
    assert "what each function" in shorten_rules.lower()
    assert "shortened" in shorten_rules.lower()

    explain_rules = answer_shape_directive("explain utils.py")
    assert "what each function" in explain_rules.lower()
    assert "### Summary" in explain_rules
