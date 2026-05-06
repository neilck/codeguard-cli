"""Glue layer between LLM providers and rule checking."""

from dataclasses import dataclass, field
from typing import List, Optional

from .rules import Rule


@dataclass
class RuleResult:
    """Result of checking a single rule against a single file."""

    rule_id: str
    passed: bool
    details: str = ""
    related_to_change: bool = False


@dataclass
class FileCheckResult:
    """Aggregate result of checking all applicable rules against a file."""

    filename: str
    language: Optional[str]
    rules_checked: List[str]
    results: List[RuleResult] = field(default_factory=list)
    file_hash: Optional[str] = None

    @property
    def passed_count(self) -> int:
        return sum(1 for r in self.results if r.passed)

    @property
    def failed_count(self) -> int:
        return sum(1 for r in self.results if not r.passed)

    @property
    def failures(self) -> List[RuleResult]:
        return [r for r in self.results if not r.passed]


def check_file(
    provider,
    filename: str,
    content: str,
    diff: str,
    language: Optional[str],
    rules: List[Rule],
) -> FileCheckResult:
    """Run a single LLM call to check a file against all applicable rules.

    Returns a FileCheckResult with one RuleResult per rule. If the LLM call
    fails or returns malformed output, all rules are marked failed with the
    error in `details`.
    """
    rule_ids = [r.rule_id for r in rules]
    result = FileCheckResult(
        filename=filename,
        language=language,
        rules_checked=rule_ids,
    )

    if not rules:
        return result

    try:
        rule_results = provider.check_file(filename, content, diff, language, rules)
    except Exception as e:
        # Mark every rule as inconclusive
        result.results = [
            RuleResult(rule_id=rid, passed=False, details=f"LLM error: {e}")
            for rid in rule_ids
        ]
        return result

    # Ensure we have a result for every rule that was sent
    returned_ids = {r.rule_id for r in rule_results}
    for rid in rule_ids:
        if rid not in returned_ids:
            rule_results.append(RuleResult(
                rule_id=rid,
                passed=False,
                details="LLM did not return a result for this rule",
            ))

    result.results = rule_results
    return result
