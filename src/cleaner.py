"""DOM pre-processing, signal extraction, and token-budgeted Markdown cleaning."""

import re
from bs4 import BeautifulSoup
from markdownify import markdownify as md

from src.models import PageFetchResult

NOISE_TAGS = (
    "script", "style", "svg", "noscript", "iframe",
    "canvas", "video", "audio", "picture", "source",
)

EMAIL_REGEX = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
LINKEDIN_REGEX = re.compile(r"https?://(?:www\.)?linkedin\.com/(?:in|company)/[a-zA-Z0-9\-_%]+/?")


def _extract_signals(soup: BeautifulSoup) -> tuple[list[str], list[str]]:
    """Extract mailto/text emails and LinkedIn URLs before stripping nav/footer noise."""
    emails: set[str] = set()
    linkedin_urls: set[str] = set()

    for anchor in soup.find_all("a", href=True):
        href = anchor["href"].strip()
        if href.lower().startswith("mailto:"):
            addr = href[7:].split("?")[0].strip()
            if EMAIL_REGEX.fullmatch(addr):
                emails.add(addr.lower())
        elif "linkedin.com/" in href.lower():
            match = LINKEDIN_REGEX.search(href)
            if match:
                linkedin_urls.add(match.group(0).rstrip("/"))

    full_text = soup.get_text(" ", strip=True)
    for email_match in EMAIL_REGEX.findall(full_text):
        lower = email_match.lower()
        if not lower.endswith((".png", ".jpg", ".svg", ".webp")):
            emails.add(lower)

    return sorted(emails), sorted(linkedin_urls)


def clean_html_to_markdown(html: str) -> tuple[str, list[str], list[str]]:
    """Strip scripts/styles/SVGs/boilerplate and return compact Markdown + extracted signals."""
    soup = BeautifulSoup(html, "html.parser")
    emails, linkedin_urls = _extract_signals(soup)

    for tag in soup.find_all(NOISE_TAGS):
        tag.decompose()

    # Remove navigation, footer, and common cookie/banner boilerplate after signal extraction
    for tag in soup.find_all(["nav", "footer", "aside"]):
        tag.decompose()

    for el in soup.find_all(attrs={"role": ["navigation", "banner", "contentinfo"]}):
        el.decompose()

    target_root = soup.find("main") or soup.body or soup
    markdown_text = md(str(target_root), heading_style="ATX", strip=["img"])

    # Collapse excessive whitespace and blank lines
    lines = [line.strip() for line in markdown_text.splitlines()]
    compact = "\n".join(line for line in lines if line)
    compact = re.sub(r"\n{3,}", "\n\n", compact)
    return compact, emails, linkedin_urls


def build_domain_context(pages: list[PageFetchResult], max_chars: int = 24000) -> str:
    """Assemble cleaned, token-budgeted Markdown across all crawled pages for a domain."""
    if not pages:
        return ""

    all_emails: set[str] = set()
    all_linkedin: set[str] = set()
    cleaned_sections: list[tuple[str, str, str]] = []

    for page in pages:
        markdown_body, emails, linkedin_urls = clean_html_to_markdown(page.html)
        all_emails.update(emails)
        all_linkedin.update(linkedin_urls)
        cleaned_sections.append((page.url, page.title, markdown_body))

    header_parts: list[str] = []
    if all_emails:
        header_parts.append("Discovered Email Addresses: " + ", ".join(sorted(all_emails)[:15]))
    if all_linkedin:
        header_parts.append("Discovered LinkedIn URLs: " + ", ".join(sorted(all_linkedin)[:20]))

    header_block = ("\n".join(header_parts) + "\n\n") if header_parts else ""
    remaining_budget = max(1000, max_chars - len(header_block))
    per_page_budget = max(1200, remaining_budget // len(cleaned_sections))

    chunks: list[str] = [header_block] if header_block else []
    used_chars = len(header_block)

    for url, title, body in cleaned_sections:
        if used_chars >= max_chars:
            break
        allowance = min(per_page_budget, max_chars - used_chars)
        snippet = body[:allowance]
        section = f"=== PAGE: {url} (Title: {title}) ===\n{snippet}\n\n"
        chunks.append(section)
        used_chars += len(section)

    return "".join(chunks)[:max_chars]
