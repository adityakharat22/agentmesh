import re
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .registry import LocalTool

CATALOG_TOOL_ID = "search-catalog"
CATALOG_VERSION = 1


class CatalogQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    limit: int = Field(default=3, ge=1, le=3, strict=True)


class CatalogExcerpt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    source_id: str
    title: str
    excerpt: str


class CatalogResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")

    catalog_version: int
    excerpts: tuple[CatalogExcerpt, ...]


_EXCERPTS = (
    CatalogExcerpt(
        source_id="cache-aside",
        title="Cache-aside for read-heavy services",
        excerpt=(
            "The application reads the cache first. On a miss, it loads the record from the "
            "database and populates the cache. This keeps cache entries focused on accessed "
            "records, but cache misses add latency. Database writes need an invalidation policy "
            "or an expiry window to limit stale reads."
        ),
    ),
    CatalogExcerpt(
        source_id="write-through",
        title="Write-through caching",
        excerpt=(
            "The write path updates the cache and the backing store before acknowledging "
            "success. This keeps successfully updated keys warm, at the cost of added write "
            "latency and work on records that may never be read. Partial updates need a "
            "failure-handling policy."
        ),
    ),
    CatalogExcerpt(
        source_id="cache-expiry",
        title="Expiry and cache measurements",
        excerpt=(
            "A time-to-live limits how long an outdated entry can survive without refresh. "
            "Choose it from the freshness requirement and measure hit rate, database load, "
            "and tail latency before increasing expiry or cache capacity."
        ),
    ),
)


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.casefold()))


def search_catalog(arguments: CatalogQuery) -> CatalogResult:
    terms = _words(arguments.query)
    matches = []
    for entry in _EXCERPTS:
        score = len(terms & _words(f"{entry.title} {entry.excerpt}"))
        if score:
            matches.append((score, entry))

    matches.sort(key=lambda match: (-match[0], match[1].source_id))
    return CatalogResult(
        catalog_version=CATALOG_VERSION,
        excerpts=tuple(entry for _, entry in matches[:arguments.limit]),
    )


CATALOG_TOOL = LocalTool(
    description="Find curated caching excerpts and their stable source IDs by keyword.",
    input_schema=CatalogQuery,
    output_schema=CatalogResult,
    handler=search_catalog,
)
