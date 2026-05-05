"""LLM provider implementations for codeguard."""

import json
import re
from abc import ABC, abstractmethod
from typing import List, Optional

from .checker import RuleResult
from .rules import Rule


SYSTEM_PROMPT_DIFF = (
    "You are a security auditor reviewing a code change. "
    "Evaluate the file against each provided security rule. "
    "Pay SPECIAL ATTENTION to the lines in the diff (recent changes). "
    "Still check the whole file, but prioritise issues introduced or touched by the diff. "
    "Respond ONLY with a single JSON object — no prose, no markdown fences."
)

SYSTEM_PROMPT_NO_DIFF = (
    "You are a security auditor reviewing source code. "
    "Evaluate the file against each provided security rule. "
    "Check the entire file for security issues. "
    "Respond ONLY with a single JSON object — no prose, no markdown fences."
)


def _build_user_prompt(
    filename: str,
    content: str,
    diff: str,
    language: Optional[str],
    rules: List[Rule],
) -> str:
    lang_tag = language or ""
    rules_block = "\n\n---\n\n".join(
        f"## Rule: {rule.rule_id}\n"
        f"Description: {rule.description}\n\n"
        f"{rule.content}"
        for rule in rules
    )

    if diff.strip():
        diff_section = f"Recent diff (focus here):\n```diff\n{diff}\n```"
        related_guidance = ", true if related to lines in the diff, false otherwise"
    else:
        diff_section = ""
        related_guidance = ", always false (no diff available)"

    diff_block = f"{diff_section}\n\n" if diff_section else ""

    return (
        f"File: {filename}\n"
        f"Full content:\n```{lang_tag}\n{content}\n```\n\n"
        f"{diff_block}"
        f"Rules to check:\n{rules_block}\n\n"
        f'Respond ONLY with JSON in this exact shape:\n'
        f'{{"results": [\n'
        f'  {{"rule_id": "<id>", "passed": true|false, '
        f'"details": "<empty if passed, else explanation with line numbers>", '
        f'"related_to_change": true|false{related_guidance}}}\n'
        f"]}}"
    )


def _parse_response(text: str, expected_rule_ids: List[str]) -> List[RuleResult]:
    """Parse the LLM's JSON response into RuleResult objects.

    Tolerates markdown code fences and extra surrounding text by extracting
    the first JSON object found.
    """
    # Try direct parse first
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # Strip markdown fences and retry
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.MULTILINE)
        try:
            data = json.loads(cleaned)
        except json.JSONDecodeError:
            # Find first {...} block
            match = re.search(r"\{.*\}", text, re.DOTALL)
            if not match:
                raise ValueError(f"No JSON object found in response: {text[:200]}")
            data = json.loads(match.group(0))

    raw_results = data.get("results", [])
    if not isinstance(raw_results, list):
        raise ValueError(f"'results' field is not a list: {raw_results!r}")

    parsed = []
    for item in raw_results:
        if not isinstance(item, dict):
            continue
        parsed.append(RuleResult(
            rule_id=str(item.get("rule_id", "")),
            passed=bool(item.get("passed", False)),
            details=str(item.get("details", "")),
            related_to_change=bool(item.get("related_to_change", False)),
        ))
    return parsed


class LLMProvider(ABC):
    """Abstract base for LLM providers."""

    @abstractmethod
    def check_file(
        self,
        filename: str,
        content: str,
        diff: str,
        language: Optional[str],
        rules: List[Rule],
    ) -> List[RuleResult]:
        """Check a file against a set of rules in a single call."""
        pass


class AnthropicProvider(LLMProvider):
    """Claude provider via Anthropic API."""

    def __init__(self, api_key: str, model: str):
        self.api_key = api_key
        self.model = model
        try:
            import anthropic
            self.client = anthropic.Anthropic(api_key=api_key)
        except ImportError as e:
            raise ImportError(
                "anthropic SDK not installed. Install with: pip install anthropic"
            ) from e

    def check_file(self, filename, content, diff, language, rules):
        user_prompt = _build_user_prompt(filename, content, diff, language, rules)
        system_prompt = SYSTEM_PROMPT_DIFF if diff.strip() else SYSTEM_PROMPT_NO_DIFF
        message = self.client.messages.create(
            model=self.model,
            max_tokens=4096,
            system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
        )
        text = message.content[0].text
        return _parse_response(text, [r.rule_id for r in rules])


class OpenAIProvider(LLMProvider):
    """GPT provider via OpenAI API."""

    def __init__(self, api_key: str, model: str):
        self.api_key = api_key
        self.model = model
        try:
            import openai
            self.client = openai.OpenAI(api_key=api_key)
        except ImportError as e:
            raise ImportError(
                "openai SDK not installed. Install with: pip install openai"
            ) from e

    def check_file(self, filename, content, diff, language, rules):
        user_prompt = _build_user_prompt(filename, content, diff, language, rules)
        system_prompt = SYSTEM_PROMPT_DIFF if diff.strip() else SYSTEM_PROMPT_NO_DIFF
        message = self.client.chat.completions.create(
            model=self.model,
            max_tokens=4096,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        )
        text = message.choices[0].message.content
        return _parse_response(text, [r.rule_id for r in rules])


class GoogleProvider(LLMProvider):
    """Gemini provider via Google AI API."""

    def __init__(self, api_key: str, model: str):
        self.api_key = api_key
        self.model = model
        try:
            import google.generativeai as genai
            genai.configure(api_key=api_key)
            # Use the diff-based prompt by default; we'll handle both cases in check_file
            self.client_class = genai.GenerativeModel
        except ImportError as e:
            raise ImportError(
                "google-generativeai SDK not installed. Install with: pip install google-generativeai"
            ) from e

    def check_file(self, filename, content, diff, language, rules):
        user_prompt = _build_user_prompt(filename, content, diff, language, rules)
        system_prompt = SYSTEM_PROMPT_DIFF if diff.strip() else SYSTEM_PROMPT_NO_DIFF
        client = self.client_class(
            self.model,
            system_instruction=system_prompt,
        )
        response = client.generate_content(
            user_prompt,
            generation_config={"response_mime_type": "application/json"},
        )
        return _parse_response(response.text, [r.rule_id for r in rules])


def get_provider(config: dict) -> LLMProvider:
    """Factory function to create the appropriate LLM provider."""
    provider_name = config["provider"].lower()
    model = config["model"]
    api_key = config["api_key"]

    if provider_name == "anthropic":
        return AnthropicProvider(api_key, model)
    elif provider_name == "openai":
        return OpenAIProvider(api_key, model)
    elif provider_name == "google":
        return GoogleProvider(api_key, model)
    else:
        raise ValueError(
            f"Unknown provider: {provider_name}. Supported: anthropic, openai, google"
        )
