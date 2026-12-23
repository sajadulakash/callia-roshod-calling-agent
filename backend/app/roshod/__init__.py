"""Picks the Roshod data source from ROSHOD_SOURCE."""

from __future__ import annotations

from ..config import get_settings
from .base import RoshodSource, RoshodUnavailable  # noqa: F401

_source: RoshodSource | None = None


def get_source() -> RoshodSource:
    global _source
    if _source is None:
        settings = get_settings()
        if settings.roshod_source == "live":
            from .live import LiveRoshodSource

            people = LiveRoshodSource(settings.roshod_database_url)
        elif settings.roshod_source == "upload":
            from .uploaded import UploadedEmployees

            people = UploadedEmployees()
        else:
            from .sample import SampleRoshodSource

            people = SampleRoshodSource(settings.sample_phone_overrides)
        if settings.price_source == "chainlink":
            from .chainlink import ChainlinkPrices
            from .composite import SAMPLE_BRANCH_TO_SHOP, CompositeSource

            prices = ChainlinkPrices(settings.analyst_ro_url, settings.price_cache_seconds,
                                     settings.price_timeout_seconds)
            branch_map = SAMPLE_BRANCH_TO_SHOP if settings.roshod_source == "sample" else {}
            _source = CompositeSource(people, prices, branch_map)
        else:
            _source = people
    return _source


def branch_for_sample(branch_id: str) -> str:
    """The branch id a sample branch has in the current setup (for seeding sample data)."""
    if get_settings().price_source == "chainlink" and get_settings().roshod_source == "sample":
        from .composite import SAMPLE_BRANCH_TO_SHOP

        return SAMPLE_BRANCH_TO_SHOP.get(branch_id, branch_id)
    return branch_id


def set_source(source: RoshodSource | None) -> None:
    """For tests."""
    global _source
    _source = source
