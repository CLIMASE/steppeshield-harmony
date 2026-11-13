"""FilterState (spec T3): the single source of truth for map, calendar, export and AI."""
import hashlib
import json
from dataclasses import dataclass, field
from datetime import date


@dataclass(frozen=True)
class FilterState:
    date_from: date                      # inclusive, UTC
    date_to: date                        # exclusive, UTC
    platforms: frozenset = frozenset({"Aqua", "S-NPP", "NOAA-20"})
    products: frozenset = frozenset({"standard", "nrt"})
    daynight: frozenset = frozenset({"D", "N"})
    region_ids: frozenset | None = None  # None = all regions
    bbox: tuple | None = None            # (min_lon, min_lat, max_lon, max_lat)
    min_confidence: str | None = None
    show_empty_rows: bool = field(default=True)

    def __post_init__(self):
        if self.date_to <= self.date_from:
            raise ValueError("date_to must be after date_from (half-open interval)")

    def to_json(self):
        return {
            "date_from": self.date_from.isoformat(), "date_to": self.date_to.isoformat(),
            "platforms": sorted(self.platforms), "products": sorted(self.products),
            "daynight": sorted(self.daynight),
            "region_ids": None if self.region_ids is None else sorted(self.region_ids),
            "bbox": None if self.bbox is None else list(self.bbox),
            "min_confidence": self.min_confidence, "show_empty_rows": self.show_empty_rows,
        }

    def digest(self):
        """sha256 of canonical JSON; goes into filter_snapshot of every AI answer."""
        canon = json.dumps(self.to_json(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canon.encode()).hexdigest()
