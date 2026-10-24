"""Environment variable substitution for test definitions.

Placeholders use the ``{{ name }}`` syntax and are resolved with a single
regular-expression pass:

* No code is evaluated - a placeholder can only be replaced by a string.
* Substituted values are never re-scanned, so a variable whose value contains
  ``{{other}}`` cannot trigger further expansion.
* Unknown variables and malformed placeholders are errors, never left in place.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]{0,63})\s*\}\}")
_ANY_BRACES = re.compile(r"\{\{(.*?)\}\}", re.DOTALL)
VARIABLE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


class SubstitutionError(ValueError):
    code = "SUBSTITUTION_FAILED"


@dataclass
class VariableContext:
    """Variables available to a test run.

    ``secrets`` maps a variable name to its value, or ``None`` when the
    environment references a secret that is not configured. Missing secrets
    only cause an error if a test actually uses them.
    """

    variables: Mapping[str, str] = field(default_factory=dict)
    secrets: Mapping[str, str | None] = field(default_factory=dict)
    secret_refs: Mapping[str, str] = field(default_factory=dict)
    environment_name: str | None = None
    used_secrets: set[str] = field(default_factory=set)

    def lookup(self, name: str) -> str:
        if name in self.secrets:
            value = self.secrets[name]
            if value is None:
                ref = self.secret_refs.get(name, "the referenced variable")
                raise SubstitutionError(
                    f"Secret '{name}' is not configured: set {ref} in your .env file or process environment"
                )
            self.used_secrets.add(name)
            return value
        if name in self.variables:
            return str(self.variables[name])
        where = (
            f"environment '{self.environment_name}'" if self.environment_name else "the run (no environment selected)"
        )
        raise SubstitutionError(f"Unknown variable '{{{{{name}}}}}': it is not defined in {where}")


def find_placeholders(value: Any) -> set[str]:
    """Return every placeholder name used anywhere inside ``value``."""
    names: set[str] = set()
    for text in _iter_strings(value):
        names.update(match.group(1) for match in PLACEHOLDER.finditer(text))
    return names


def find_malformed_placeholders(value: Any) -> list[str]:
    """Return ``{{...}}`` fragments that are not valid placeholders."""
    bad: list[str] = []
    for text in _iter_strings(value):
        for match in _ANY_BRACES.finditer(text):
            if not PLACEHOLDER.fullmatch(match.group(0)):
                bad.append(match.group(0))
    return bad


def substitute_text(text: str, context: VariableContext) -> str:
    malformed = find_malformed_placeholders(text)
    if malformed:
        raise SubstitutionError(f"Malformed placeholder {malformed[0]!r}; use {{{{variable_name}}}}")
    return PLACEHOLDER.sub(lambda match: context.lookup(match.group(1)), text)


def substitute(value: Any, context: VariableContext) -> Any:
    """Recursively substitute placeholders in strings, dict values and list items.

    Dictionary *keys* are left untouched; non-string scalars are returned as-is.
    """
    if isinstance(value, str):
        return substitute_text(value, context)
    if isinstance(value, Mapping):
        return {key: substitute(item, context) for key, item in value.items()}
    if isinstance(value, list):
        return [substitute(item, context) for item in value]
    return value


def _iter_strings(value: Any):
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for item in value.values():
            yield from _iter_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_strings(item)
