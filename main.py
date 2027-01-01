"""CLI entrypoint for the Autonomous Lead Enrichment Agent."""

import argparse
import asyncio
import logging
import os
from pathlib import Path

from dotenv import load_dotenv

from src.pipeline import run_pipeline, save_csv, save_json

DEFAULT_DOMAINS = ["postman.com", "supabase.com", "vapi.ai"]


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments for batch domain enrichment."""
    parser = argparse.ArgumentParser(
        description="Autonomous Lead Enrichment Agent using Playwright + Groq.",
    )
    parser.add_argument(
        "--domains",
        nargs="+",
        default=DEFAULT_DOMAINS,
        help="List of target company domains (default: postman.com supabase.com vapi.ai).",
    )
    parser.add_argument(
        "--out",
        default="output.json",
        help="Output JSON file path (default: output.json).",
    )
    parser.add_argument(
        "--csv",
        default=None,
        help="Optional output CSV file path (e.g., output.csv).",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=int(os.getenv("MAX_PAGES_PER_DOMAIN", "6")),
        help="Max pages to crawl per domain including homepage.",
    )
    parser.add_argument(
        "--timeout-ms",
        type=int,
        default=int(os.getenv("PAGE_TIMEOUT_MS", "20000")),
        help="Playwright page navigation timeout in milliseconds.",
    )
    parser.add_argument(
        "--max-chars",
        type=int,
        default=int(os.getenv("MAX_CHARS_PER_DOMAIN", "24000")),
        help="Maximum cleaned characters sent to the LLM per domain.",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Optional Groq model override (default from GROQ_MODEL or llama-3.3-70b-versatile).",
    )
    return parser.parse_args()


def main() -> None:
    """Load environment, run enrichment pipeline, and export results."""
    load_dotenv(dotenv_path=Path(__file__).resolve().parent / ".env")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(message)s",
        datefmt="%H:%M:%S",
    )

    args = parse_args()
    results = asyncio.run(
        run_pipeline(
            domains=args.domains,
            max_pages=args.max_pages,
            timeout_ms=args.timeout_ms,
            max_chars=args.max_chars,
            model=args.model,
        )
    )

    json_path = Path(args.out)
    save_json(results, json_path)
    logging.info("Saved JSON results to %s", json_path.resolve())

    if args.csv:
        csv_path = Path(args.csv)
        save_csv(results, csv_path)
        logging.info("Saved CSV results to %s", csv_path.resolve())

    total_tokens = sum(r.token_usage.total_tokens for r in results)
    total_cost = sum(r.token_usage.estimated_cost_usd for r in results)
    logging.info(
        "Batch complete: %d domain(s) processed | total_tokens=%d | total_est_cost=$%.6f",
        len(results), total_tokens, total_cost,
    )


if __name__ == "__main__":
    main()
