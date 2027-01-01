"""Playwright-based headless crawler and same-domain subpage discovery."""

import asyncio
import logging
from urllib.parse import urljoin, urlparse, urlunparse

from bs4 import BeautifulSoup
from playwright.async_api import BrowserContext, Page, TimeoutError as PlaywrightTimeoutError, async_playwright

from src.models import PageFetchResult

logger = logging.getLogger(__name__)

# Priority order for subpage discovery (lower score = higher priority)
PRIORITY_KEYWORDS: list[tuple[str, int]] = [
    ("about", 1),
    ("company", 2),
    ("team", 3),
    ("leadership", 3),
    ("founders", 3),
    ("people", 4),
    ("contact", 5),
    ("pricing", 6),
    ("product", 7),
    ("platform", 8),
]

COMMON_FALLBACK_PATHS: list[str] = [
    "/about",
    "/company",
    "/team",
    "/contact",
    "/pricing",
]

IGNORED_EXTENSIONS = (
    ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp",
    ".ico", ".css", ".js", ".zip", ".tar", ".gz", ".mp4", ".mp3", ".xml", ".json",
)

BOT_BLOCK_MARKERS = (
    "just a moment...",
    "attention required! | cloudflare",
    "verify you are human",
    "access denied",
    "enable javascript and cookies to continue",
    "pardon our interruption",
)

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def normalize_domain_url(domain: str) -> str:
    """Convert a bare domain or URL into a clean https:// base URL."""
    cleaned = domain.strip()
    if not cleaned.startswith(("http://", "https://")):
        cleaned = f"https://{cleaned}"
    parsed = urlparse(cleaned)
    return f"{parsed.scheme}://{parsed.netloc}"


def _canonical_host(netloc: str) -> str:
    host = netloc.lower().split(":")[0]
    return host[4:] if host.startswith("www.") else host


def _normalize_url(url: str) -> str:
    parsed = urlparse(url)
    path = parsed.path.rstrip("/") or "/"
    return urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), path, "", "", ""))


def _score_link(url: str, link_text: str) -> int | None:
    """Return a priority score if the link is relevant for lead enrichment, else None."""
    parsed = urlparse(url)
    path_lower = parsed.path.lower()
    if any(path_lower.endswith(ext) for ext in IGNORED_EXTENSIONS):
        return None
    if path_lower in ("", "/"):
        return None

    combined = f"{path_lower} {link_text.lower()}"
    for keyword, priority in PRIORITY_KEYWORDS:
        if keyword in combined:
            # Prefer shorter, cleaner paths (e.g. /about over /blog/about-something-long)
            depth_penalty = path_lower.count("/")
            return priority * 10 + depth_penalty
    return None


def discover_subpages(homepage_html: str, base_url: str, max_subpages: int) -> list[str]:
    """Extract and prioritize relevant same-domain subpage URLs from homepage HTML."""
    soup = BeautifulSoup(homepage_html, "html.parser")
    base_host = _canonical_host(urlparse(base_url).netloc)
    base_norm = _normalize_url(base_url)

    candidates: dict[str, int] = {}
    for anchor in soup.find_all("a", href=True):
        href = anchor["href"].strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue

        abs_url = urljoin(base_url, href)
        parsed = urlparse(abs_url)
        if parsed.scheme not in ("http", "https"):
            continue
        if _canonical_host(parsed.netloc) != base_host:
            continue

        norm_url = _normalize_url(abs_url)
        if norm_url == base_norm:
            continue

        score = _score_link(norm_url, anchor.get_text(" ", strip=True))
        if score is not None:
            if norm_url not in candidates or score < candidates[norm_url]:
                candidates[norm_url] = score

    ranked = sorted(candidates.items(), key=lambda item: item[1])
    selected = [url for url, _ in ranked[:max_subpages]]

    # Add common fallback paths if we still have room
    if len(selected) < max_subpages:
        existing = set(selected) | {base_norm}
        for path in COMMON_FALLBACK_PATHS:
            fallback_url = _normalize_url(urljoin(base_url, path))
            if fallback_url not in existing:
                selected.append(fallback_url)
                existing.add(fallback_url)
            if len(selected) >= max_subpages:
                break

    return selected


def _is_bot_blocked(title: str, html: str) -> bool:
    title_lower = title.lower()
    snippet_lower = html[:4000].lower()
    return any(marker in title_lower or marker in snippet_lower for marker in BOT_BLOCK_MARKERS)


async def fetch_page(context: BrowserContext, url: str, timeout_ms: int) -> PageFetchResult:
    """Fetch a single page with Playwright, blocking heavy media assets."""
    page: Page = await context.new_page()
    try:
        await page.route(
            "**/*",
            lambda route: route.abort()
            if route.request.resource_type in ("image", "media", "font")
            else route.continue_(),
        )

        response = await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        status_code = response.status if response else None

        # Best-effort wait for dynamic JS hydration without failing on noisy analytics
        try:
            await page.wait_for_load_state("networkidle", timeout=min(5000, timeout_ms))
        except PlaywrightTimeoutError:
            pass

        title = await page.title()
        html = await page.content()

        if status_code is not None and status_code >= 400:
            return PageFetchResult(
                url=page.url or url,
                status_code=status_code,
                title=title,
                html="",
                error=f"HTTP {status_code}",
            )

        if _is_bot_blocked(title, html):
            return PageFetchResult(
                url=page.url or url,
                status_code=status_code,
                title=title,
                html="",
                error="Bot protection / anti-bot challenge detected",
            )

        return PageFetchResult(
            url=page.url or url,
            status_code=status_code,
            title=title,
            html=html,
            error=None,
        )
    except PlaywrightTimeoutError:
        return PageFetchResult(url=url, error=f"Navigation timeout after {timeout_ms}ms")
    except Exception as exc:
        return PageFetchResult(url=url, error=f"Navigation error: {exc}")
    finally:
        await page.close()


async def crawl_domain(
    domain: str,
    max_pages: int = 6,
    timeout_ms: int = 20000,
) -> tuple[list[PageFetchResult], list[dict[str, str]]]:
    """Crawl a domain's homepage and prioritized subpages using headless Chromium."""
    base_url = normalize_domain_url(domain)
    succeeded: list[PageFetchResult] = []
    failed: list[dict[str, str]] = []

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            user_agent=DEFAULT_USER_AGENT,
            viewport={"width": 1280, "height": 800},
            ignore_https_errors=True,
        )
        try:
            homepage = await fetch_page(context, base_url, timeout_ms)
            if homepage.error or not homepage.html:
                failed.append({"url": homepage.url, "error": homepage.error or "Empty HTML"})
                return succeeded, failed

            succeeded.append(homepage)
            effective_base = f"{urlparse(homepage.url).scheme}://{urlparse(homepage.url).netloc}"
            subpage_urls = discover_subpages(homepage.html, effective_base, max_subpages=max(0, max_pages - 1))

            semaphore = asyncio.Semaphore(3)

            async def _fetch_with_limit(target_url: str) -> PageFetchResult:
                async with semaphore:
                    return await fetch_page(context, target_url, timeout_ms)

            subpage_results = await asyncio.gather(*(_fetch_with_limit(u) for u in subpage_urls))
            for result in subpage_results:
                if result.error or not result.html:
                    failed.append({"url": result.url, "error": result.error or "Empty HTML"})
                else:
                    succeeded.append(result)
        finally:
            await context.close()
            await browser.close()

    return succeeded, failed
