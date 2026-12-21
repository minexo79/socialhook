from .base import FetchContext, FetchError, ScrapedPost, SourceSpec
from .playwright_fb import FacebookScraper

_scraper = FacebookScraper()


def fetch_posts(source: SourceSpec, ctx: FetchContext) -> list[ScrapedPost]:
    """Scrape recent posts (link, text, image) from a public Facebook page."""
    return _scraper.fetch(source, ctx)


__all__ = ["FetchContext", "FetchError", "ScrapedPost", "SourceSpec", "fetch_posts"]
