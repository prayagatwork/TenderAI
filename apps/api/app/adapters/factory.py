from app.adapters.base import TenderSourceAdapter
from app.adapters.cppp import CpppAdapter
from app.adapters.generic import GenericTenderListingAdapter
from app.adapters.json_api import PublicJsonTenderAdapter


def create_adapter(adapter: str, url: str, source_name: str) -> TenderSourceAdapter:
    adapter_key = adapter.strip().lower()
    if adapter_key == "cppp":
        return CpppAdapter(url, source_name)
    if adapter_key in {"nic_eprocure", "nicgep"}:
        return CpppAdapter(url, source_name)
    if adapter_key in {"generic", "generic_table", "gem"}:
        return GenericTenderListingAdapter(url, source_name)
    if adapter_key in {"json_api", "public_json"}:
        return PublicJsonTenderAdapter(url, source_name)
    raise ValueError(f"Unsupported source adapter: {adapter}")
