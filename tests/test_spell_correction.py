from backend.services.spell_correction import correct_query


def test_corrects_obvious_spelling_errors():
    assert correct_query("What is teh leave policy?") == "What is the leave policy?"
    assert correct_query("Whta is the meeting schedule?") == "What is the meeting schedule?"
    assert correct_query("Please recieve the report") == "Please receive the report"


def test_leaves_already_correct_text_unchanged():
    question = "What is the company leave policy?"
    assert correct_query(question) == question


def test_corrects_multiple_spelling_errors():
    assert (
        correct_query("Whta are teh main benifits of the compnay?")
        == "What are the main benefits of the company?"
    )


def test_correction_does_not_change_intended_meaning():
    corrected = correct_query("Qestion about teh employee handbook")
    assert corrected == "Question about the employee handbook"
    assert "question" in corrected.lower()
    assert "handbook" in corrected.lower()


def test_ambiguous_misspellings_are_left_alone_to_preserve_meaning():
    # "whre" could be "were" or "where"; guessing would change the meaning.
    assert correct_query("Whre is the meeting?") == "Whre is the meeting?"


def test_empty_input_returns_empty_string():
    assert correct_query("") == ""


def test_whitespace_only_input_is_unchanged():
    assert correct_query("   ") == "   "


def test_preserves_case_and_punctuation():
    assert (
        correct_query("Whta is teh policy for remote work?")
        == "What is the policy for remote work?"
    )


def test_does_not_rewrite_proper_nouns():
    assert correct_query("What is Navya leave policy?") == "What is Navya leave policy?"
    assert correct_query("Navya is the project lead") == "Navya is the project lead"
    assert (
        correct_query("Summarize the status of Acme onboarding")
        == "Summarize the status of Acme onboarding"
    )


def test_does_not_rewrite_acronyms_numbers_or_identifiers():
    assert correct_query("Tell me about the API and Q3") == "Tell me about the API and Q3"
    assert correct_query("What is the policy in 2024?") == "What is the policy in 2024?"


def test_does_not_add_or_remove_words():
    question = "Whre did the team go"
    corrected = correct_query(question)
    assert len(corrected.split()) == len(question.split())


def test_no_domain_specific_corrections_are_applied():
    # Any apparent "correction" must come from generic English, so unknown
    # domain terms are never silently rewritten.
    assert correct_query("What about Project Apollo?") == "What about Project Apollo?"
    assert correct_query("Budget for Q4 is 42") == "Budget for Q4 is 42"
