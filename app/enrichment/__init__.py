from app.enrichment.crime import PoliceCrimeEnricher
from app.enrichment.flood import AucklandFloodEnricher

# Register new council or agency modules here.
ENRICHERS = (AucklandFloodEnricher, PoliceCrimeEnricher)

__all__ = ["AucklandFloodEnricher", "PoliceCrimeEnricher", "ENRICHERS"]
