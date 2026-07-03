from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class TenderListing:
    source_portal: str
    listing_type: str
    title: str
    reference_number: str
    closing_date: str
    bid_opening_date: str
    detail_url: str
    source_url: str


class TenderSourceAdapter(ABC):
    name: str

    @abstractmethod
    def fetch_listing_pages(self) -> str:
        raise NotImplementedError

    @abstractmethod
    def parse_listing(self, html: str) -> list[TenderListing]:
        raise NotImplementedError
