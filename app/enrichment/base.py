from __future__ import annotations

from dataclasses import dataclass


@dataclass
class EnrichmentResult:
    name: str
    level: str
    detail: str
    status: str


class Enricher:
    """Pluggable phase-4 module. `enrich` must not raise for ordinary misses."""

    name = "enricher"

    def enrich(self, prop) -> EnrichmentResult:
        raise NotImplementedError
