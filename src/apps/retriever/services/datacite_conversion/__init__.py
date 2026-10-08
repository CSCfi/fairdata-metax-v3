"""Convert DataCite JSON format to Metax V3 format."""
from .constants import (
    DEFAULT_RELATION_TYPE_URL,
    EMBARGO_ACCESS_TYPE_URL,
    OPEN_ACCESS_TYPE_URL,
    OTHER_LICENSE_URL,
    RESTRICTED_ACCESS_TYPE_URL,
)
from .converter import DataciteToMetax

__all__ = [
    "DataciteToMetax",
    "OPEN_ACCESS_TYPE_URL",
    "EMBARGO_ACCESS_TYPE_URL",
    "RESTRICTED_ACCESS_TYPE_URL",
    "OTHER_LICENSE_URL",
    "DEFAULT_RELATION_TYPE_URL",
]
