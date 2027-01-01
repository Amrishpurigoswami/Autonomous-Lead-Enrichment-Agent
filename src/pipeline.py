"""End-to-end resilient enrichment pipeline and JSON/CSV exporters."""

import csv
import json
import logging
from pathlib import Path

from src.cleaner import build_domain_context
from src.crawler import crawl_domain
from src.extractor import extract_company_enrichment
from src.models import CompanyEnrichment

logger = logging.getLogger(__name__)


async def enrich_domain(
    domain: str,
    max_pages: int = 6,
    timeout_ms: int = 20000,
    max_chars: int = 24000,
    model: str | None = None,
) -> CompanyEnrichment:
    """Run crawl -> clean -> extract for a single domain with full fault isolation."""
    try:
        logger.info("[%s] Starting crawl (max_pages=%d, timeout=%dms)", domain, max_pages, timeout_ms)
        pages_ok, pages_failed = await crawl_domain(
            domain=domain,
            max_pages=max_pages,
            timeout_ms=timeout_ms,
        )

        if not pages_ok:
            reason = pages_failed[0]["error"] if pages_failed else "No pages could be retrieved."
            logger.error("[%s] Crawl failed completely: %s", domain, reason)
            return CompanyEnrichment(
                domain=domain,
                status="failed",
                pages_failed=pages_failed,
                error=reason,
            )

        context_text = build_domain_context(pages_ok, max_chars=max_chars)
        if not context_text.strip():
            return CompanyEnrichment(
                domain=domain,
                status="failed",
                pages_crawled=[p.url for p in pages_ok],
                pages_failed=pages_failed,
                error="Cleaned website content was empty.",
            )

        logger.info(
            "[%s] Crawled %d page(s) (%d failed). Sending %d cleaned chars to Groq...",
            domain, len(pages_ok), len(pages_failed), len(context_text),
        )
        extraction, token_usage, model_used = extract_company_enrichment(
            domain=domain,
            context_text=context_text,
            model=model,
        )

        status = "partial" if pages_failed and len(pages_ok) == 1 else "success"
        logger.info(
            "[%s] Done (%s) | confidence=%.2f | tokens=%d | est_cost=$%.6f",
            domain, status, extraction.confidence_score, token_usage.total_tokens, token_usage.estimated_cost_usd,
        )

        return CompanyEnrichment(
            domain=domain,
            status=status,
            company_overview=extraction.company_overview,
            target_audience_icp=extraction.target_audience_icp,
            contact_points=extraction.contact_points,
            leadership_team=extraction.leadership_team,
            confidence_score=extraction.confidence_score,
            pages_crawled=[p.url for p in pages_ok],
            pages_failed=pages_failed,
            token_usage=token_usage,
            model_used=model_used,
        )
    except Exception as exc:
        logger.exception("[%s] Unhandled pipeline error: %s", domain, exc)
        return CompanyEnrichment(
            domain=domain,
            status="failed",
            error=str(exc),
        )


async def run_pipeline(
    domains: list[str],
    max_pages: int = 6,
    timeout_ms: int = 20000,
    max_chars: int = 24000,
    model: str | None = None,
) -> list[CompanyEnrichment]:
    """Process all target domains sequentially so one failure never aborts the batch."""
    results: list[CompanyEnrichment] = []
    for domain in domains:
        cleaned_domain = domain.strip()
        if not cleaned_domain:
            continue
        record = await enrich_domain(
            domain=cleaned_domain,
            max_pages=max_pages,
            timeout_ms=timeout_ms,
            max_chars=max_chars,
            model=model,
        )
        results.append(record)
    return results


def save_json(results: list[CompanyEnrichment], output_path: Path) -> None:
    """Write enriched domain records to a formatted JSON file."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    payload = [item.model_dump() for item in results]
    output_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def save_csv(results: list[CompanyEnrichment], output_path: Path) -> None:
    """Write flattened enriched domain records to a CSV file."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "domain",
        "status",
        "company_overview",
        "target_audience_icp",
        "contact_points",
        "leadership_team",
        "confidence_score",
        "pages_crawled_count",
        "total_tokens",
        "estimated_cost_usd",
        "model_used",
        "error",
    ]
    with output_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for item in results:
            leaders = "; ".join(
                f"{m.name} ({m.role})" + (f" - {m.linkedin_url}" if m.linkedin_url else "")
                for m in item.leadership_team
            )
            writer.writerow({
                "domain": item.domain,
                "status": item.status,
                "company_overview": item.company_overview,
                "target_audience_icp": item.target_audience_icp,
                "contact_points": "; ".join(item.contact_points),
                "leadership_team": leaders,
                "confidence_score": item.confidence_score,
                "pages_crawled_count": len(item.pages_crawled),
                "total_tokens": item.token_usage.total_tokens,
                "estimated_cost_usd": item.token_usage.estimated_cost_usd,
                "model_used": item.model_used,
                "error": item.error or "",
            })
