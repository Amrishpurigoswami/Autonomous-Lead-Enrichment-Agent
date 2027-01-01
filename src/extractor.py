"""Structured LLM extraction and token/cost tracking using Groq."""

import json
import logging
import os
import time
from typing import Tuple

from groq import APIConnectionError, APIStatusError, Groq, RateLimitError
from pydantic import ValidationError

from src.models import LLMExtractionResult, TokenUsage

logger = logging.getLogger(__name__)

# Groq pricing in USD per 1M tokens (input_per_1m, output_per_1m)
GROQ_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "openai/gpt-oss-120b": (0.15, 0.60),
    "openai/gpt-oss-20b": (0.075, 0.30),
    "qwen/qwen3.8-27b": (0.20, 0.60),
    "llama-3.3-70b-versatile": (0.59, 0.79),
    "llama-3.1-70b-versatile": (0.59, 0.79),
    "llama-3.1-8b-instant": (0.05, 0.08),
    "mixtral-8x7b-32768": (0.24, 0.24),
    "gemma2-9b-it": (0.20, 0.20),
}
DEFAULT_PRICING_PER_1M = (0.15, 0.60)

SYSTEM_PROMPT = f"""You are a precise B2B lead enrichment analyst.
Extract structured company intelligence strictly from the provided website content.

Rules:
1. Never fabricate, guess, or extrapolate emails, people, titles, or LinkedIn URLs.
2. `company_overview` must be a concise 2-sentence summary of what the company does.
3. `target_audience_icp` must describe who the product is built for.
4. `contact_points` must contain only generic or public email addresses explicitly present in the content (e.g., contact@, sales@, support@). Return [] if none are found.
5. `leadership_team` must contain only real people explicitly named on the site with their role/title and LinkedIn URL (or null if not present). Return [] if none are found.
6. `confidence_score` must be a float between 0.0 and 1.0 honestly reflecting data completeness (e.g., deduct if leadership or contact emails are missing).

Return ONLY valid JSON matching this exact JSON Schema:
{json.dumps(LLMExtractionResult.model_json_schema(), indent=2)}
"""


def estimate_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    """Estimate Groq API cost in USD from token counts."""
    in_price, out_price = GROQ_PRICING_PER_1M.get(model, DEFAULT_PRICING_PER_1M)
    cost = (prompt_tokens / 1_000_000) * in_price + (completion_tokens / 1_000_000) * out_price
    return round(cost, 6)


def extract_company_enrichment(
    domain: str,
    context_text: str,
    model: str | None = None,
    max_retries: int = 3,
) -> Tuple[LLMExtractionResult, TokenUsage, str]:
    """Call Groq with JSON mode and Pydantic validation, retrying on transient failures."""
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key or api_key == "your_groq_api_key_here":
        raise RuntimeError("GROQ_API_KEY is missing or unset in environment/.env.")

    selected_model = (model or os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")).strip()
    client = Groq(api_key=api_key)
    usage_totals = TokenUsage()
    last_error: Exception | None = None

    user_prompt = (
        f"Target Domain: {domain}\n\n"
        f"Cleaned Website Content:\n{context_text}"
    )

    for attempt in range(1, max_retries + 1):
        try:
            response = client.chat.completions.create(
                model=selected_model,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.1,
                response_format={"type": "json_object"},
            )

            if response.usage:
                p_tok = response.usage.prompt_tokens or 0
                c_tok = response.usage.completion_tokens or 0
                usage_totals.prompt_tokens += p_tok
                usage_totals.completion_tokens += c_tok
                usage_totals.total_tokens += response.usage.total_tokens or (p_tok + c_tok)
                usage_totals.estimated_cost_usd = estimate_cost_usd(
                    selected_model,
                    usage_totals.prompt_tokens,
                    usage_totals.completion_tokens,
                )

            raw_content = response.choices[0].message.content or "{}"
            parsed = LLMExtractionResult.model_validate_json(raw_content)
            return parsed, usage_totals, selected_model

        except (RateLimitError, APIConnectionError, APIStatusError) as exc:
            last_error = exc
            if isinstance(exc, APIStatusError) and exc.status_code not in (429, 500, 502, 503, 504):
                raise RuntimeError(f"Groq API error (non-retryable {exc.status_code}): {exc}") from exc
            wait_sec = 2**attempt
            logger.warning(
                "[%s] Groq API error on attempt %d/%d (%s). Retrying in %ds...",
                domain, attempt, max_retries, exc, wait_sec,
            )
            time.sleep(wait_sec)
        except (ValidationError, json.JSONDecodeError) as exc:
            last_error = exc
            logger.warning(
                "[%s] Schema validation failed on attempt %d/%d: %s",
                domain, attempt, max_retries, exc,
            )
            time.sleep(1)

    raise RuntimeError(f"Groq extraction failed after {max_retries} attempts: {last_error}")
