# Autonomous Lead Enrichment Agent

A modular Python pipeline that crawls target company websites using headless Chromium (Playwright), strips HTML boilerplate into token-budgeted Markdown, and extracts structured B2B intelligence using the **Groq API** with strict Pydantic validation and per-domain cost tracking.

## Architecture

1. **Automated Browsing & Subpage Discovery (`src/crawler.py`)**
   - Uses `playwright.async_api` (headless Chromium) to render JavaScript-heavy sites.
   - Blocks heavy assets (`image`, `media`, `font`) for fast page loads.
   - Fetches each homepage and discovers same-domain subpages prioritized for `/about`, `/company`, `/team`, `/leadership`, `/contact`, and `/pricing` (with deduplication and a configurable per-domain page cap).

2. **Context Pre-Processing & Token Optimization (`src/cleaner.py`)**
   - Extracts `mailto:` addresses and `linkedin.com` URLs before removing `<nav>`, `<footer>`, and `<aside>` boilerplate.
   - Strips `<script>`, `<style>`, `<svg>`, `<noscript>`, `<iframe>`, and media tags, then converts the main DOM to compact Markdown.
   - Enforces a strict character budget (`MAX_CHARS_PER_DOMAIN`, default `24000`) so raw HTML is never sent to the LLM.

3. **Structured LLM Extraction & Cost Tracking (`src/extractor.py`, `src/models.py`)**
   - Uses Groq JSON mode (`openai/gpt-oss-120b` by default) with the `LLMExtractionResult` Pydantic JSON Schema.
   - Extracts:
     - `company_overview`: Concise 2-sentence summary.
     - `target_audience_icp`: Ideal Customer Profile / target users.
     - `contact_points`: Public/generic emails found on the site.
     - `leadership_team`: Names, roles/titles, and LinkedIn URLs (if discoverable on-site).
     - `confidence_score`: `0.0`–`1.0` completeness score.
   - Tracks `prompt_tokens`, `completion_tokens`, `total_tokens`, and `estimated_cost_usd` per domain.

4. **Fallback & Resilience (`src/pipeline.py`)**
   - Isolates each domain in a fault-tolerant wrapper so HTTP 403/404/429, navigation timeouts, bot-protection pages, or LLM rate-limit/schema errors never crash a batch run.
   - Retries transient Groq API or JSON validation errors with exponential backoff.

## Project Structure

```text
Assessment/
├── main.py                # CLI entrypoint
├── requirements.txt       # Python dependencies
├── .env.example           # Environment variable template
├── .gitignore
├── README.md
└── src/
    ├── __init__.py
    ├── models.py          # Pydantic schemas (CompanyEnrichment, TokenUsage, etc.)
    ├── crawler.py         # Playwright headless crawler & subpage discovery
    ├── cleaner.py         # DOM cleaning, signal extraction & token budgeting
    ├── extractor.py       # Groq structured extraction & cost estimation
    └── pipeline.py        # Per-domain fault isolation & JSON/CSV export
```

## Setup

### 1. Create a virtual environment & install dependencies

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
playwright install chromium
```

### 2. Configure environment variables

Copy `.env.example` to `.env` and add your Groq API key:

```powershell
Copy-Item .env.example .env
```

Edit `.env`:

```env
GROQ_API_KEY=gsk_your_actual_key_here
GROQ_MODEL=openai/gpt-oss-120b
MAX_PAGES_PER_DOMAIN=6
PAGE_TIMEOUT_MS=20000
MAX_CHARS_PER_DOMAIN=24000
```

## Usage

Run on the three target domains and export both JSON and CSV:

```powershell
python main.py --domains postman.com supabase.com vapi.ai --out output.json --csv output.csv
```

Optional flags:

- `--domains`: One or more target domains (default: `postman.com supabase.com vapi.ai`).
- `--out`: Output JSON path (default: `output.json`).
- `--csv`: Optional output CSV path.
- `--max-pages`: Max pages crawled per domain including homepage (default: `6`).
- `--timeout-ms`: Navigation timeout per page in ms (default: `20000`).
- `--max-chars`: Max cleaned characters passed to the LLM per domain (default: `24000`).
- `--model`: Override `GROQ_MODEL` from `.env`.

## Sample Output Schema (`output.json`)

```json
[
  {
    "domain": "supabase.com",
    "status": "success",
    "company_overview": "Supabase is an open-source Postgres development platform providing a database, authentication, instant APIs, edge functions, and storage. It enables developers to build and scale production applications rapidly using standard PostgreSQL.",
    "target_audience_icp": "Software developers, startups, and engineering teams building web, mobile, and AI applications.",
    "contact_points": ["support@supabase.io"],
    "leadership_team": [],
    "confidence_score": 0.78,
    "pages_crawled": ["https://supabase.com", "https://supabase.com/pricing"],
    "pages_failed": [],
    "token_usage": {
      "prompt_tokens": 4120,
      "completion_tokens": 185,
      "total_tokens": 4305,
      "estimated_cost_usd": 0.002577
    },
    "model_used": "llama-3.3-70b-versatile",
    "error": null
  }
]
```
