"""Environment substitution: {{placeholders}} resolved without evaluating code."""

import pytest

from app.services.substitution import (
    SubstitutionError,
    VariableContext,
    find_malformed_placeholders,
    find_placeholders,
    substitute,
    substitute_text,
)


@pytest.fixture
def context() -> VariableContext:
    return VariableContext(
        variables={"base_url": "https://api.example.com/v1", "product_id": "42"},
        secrets={"api_token": "s3cr3t-token", "missing_secret": None},
        secret_refs={"api_token": "APITF_SECRET_TOKEN", "missing_secret": "APITF_SECRET_NOT_SET"},
        environment_name="Staging",
    )


def test_substitutes_base_url_and_variables(context):
    assert substitute_text("{{base_url}}/products/{{product_id}}", context) == "https://api.example.com/v1/products/42"


def test_whitespace_inside_braces_is_allowed(context):
    assert substitute_text("{{ base_url }}/x", context) == "https://api.example.com/v1/x"


def test_secrets_are_substituted_and_tracked(context):
    assert substitute_text("Bearer {{api_token}}", context) == "Bearer s3cr3t-token"
    assert context.used_secrets == {"api_token"}


def test_recursive_substitution_in_body_keeps_keys_and_non_strings(context):
    body = {"id": "{{product_id}}", "{{product_id}}": 1, "items": ["{{product_id}}", 7, True, None]}
    assert substitute(body, context) == {"id": "42", "{{product_id}}": 1, "items": ["42", 7, True, None]}


def test_unknown_variable_fails_with_environment_name(context):
    with pytest.raises(SubstitutionError, match=r"Unknown variable '\{\{nope\}\}'.*Staging"):
        substitute_text("{{nope}}", context)


def test_unknown_variable_without_environment():
    with pytest.raises(SubstitutionError, match="no environment selected"):
        substitute_text("{{base_url}}/x", VariableContext())


def test_missing_secret_names_the_env_var(context):
    with pytest.raises(SubstitutionError, match="APITF_SECRET_NOT_SET"):
        substitute_text("{{missing_secret}}", context)


def test_unused_missing_secret_is_not_an_error(context):
    assert substitute_text("{{product_id}}", context) == "42"


def test_malformed_placeholder_is_rejected(context):
    with pytest.raises(SubstitutionError, match="Malformed placeholder"):
        substitute_text("{{ not valid! }}", context)


def test_values_are_not_expanded_twice():
    context = VariableContext(variables={"a": "{{b}}", "b": "SHOULD-NOT-APPEAR"})
    assert substitute_text("{{a}}", context) == "{{b}}"


def test_no_code_is_evaluated():
    context = VariableContext(variables={"x": "1"})
    with pytest.raises(SubstitutionError):
        substitute_text("{{ __import__('os').system('id') }}", context)


def test_find_placeholders_and_malformed():
    value = {"url": "{{base_url}}/{{ id }}", "h": ["{{token}}"], "bad": "{{1abc}}"}
    assert find_placeholders(value) == {"base_url", "id", "token"}
    assert find_malformed_placeholders(value) == ["{{1abc}}"]
