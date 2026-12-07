from __future__ import annotations

import hashlib
from dataclasses import dataclass, field


@dataclass
class ListingDraft:
    source: str
    external_id: str
    url: str = ""
    title: str = ""
    address: str = ""
    suburb: str = ""
    city: str = ""
    region: str = ""
    bedrooms: int | None = None
    bathrooms: float | None = None
    parking: int | None = None
    rent_weekly: float | None = None
    property_type: str = ""
    description: str = ""
    photos: list[str] = field(default_factory=list)
    lat: float | None = None
    lng: float | None = None
    acquisition: str = "scraper"
    fixture: bool = False
    raw: dict = field(default_factory=dict)

    def content_hash(self) -> str:
        photos = ",".join(self.photos)
        payload = "|".join(
            [
                self.source,
                self.external_id,
                self.title.strip(),
                self.address.strip(),
                self.suburb.strip(),
                "" if self.rent_weekly is None else f"{self.rent_weekly:.2f}",
                "" if self.bedrooms is None else str(self.bedrooms),
                "" if self.bathrooms is None else str(self.bathrooms),
                "" if self.parking is None else str(self.parking),
                self.property_type,
                self.description.strip(),
                photos,
            ]
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()
