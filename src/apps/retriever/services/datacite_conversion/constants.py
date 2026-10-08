"""Shared URLs and cross-vocabulary lookup tables used across the conversion mixins."""

OPEN_ACCESS_TYPE_URL = "http://uri.suomi.fi/codelist/fairdata/access_type/code/open"
EMBARGO_ACCESS_TYPE_URL = "http://uri.suomi.fi/codelist/fairdata/access_type/code/embargo"
RESTRICTED_ACCESS_TYPE_URL = "http://uri.suomi.fi/codelist/fairdata/access_type/code/restricted"
OTHER_LICENSE_URL = "http://uri.suomi.fi/codelist/fairdata/license/code/other"
DEFAULT_RELATION_TYPE_URL = "http://purl.org/dc/terms/relation"

# Known access-right vocabularies used by DataCite rightsList entries, mapped to
# Metax access types. Covers COAR Access Rights, OpenAIRE's info:eu-repo/semantics
# terms, and the EU Publications Office access-right authority table (the same
# vocabulary referenced by AccessType.same_as in local_data/access_type.json).
ACCESS_RIGHT_URI_TO_ACCESS_TYPE = {
    "http://purl.org/coar/access_right/c_abf2": OPEN_ACCESS_TYPE_URL,
    "http://purl.org/coar/access_right/c_f1cf": EMBARGO_ACCESS_TYPE_URL,
    "http://purl.org/coar/access_right/c_16ec": RESTRICTED_ACCESS_TYPE_URL,
    "http://purl.org/coar/access_right/c_14cb": RESTRICTED_ACCESS_TYPE_URL,
    "info:eu-repo/semantics/openaccess": OPEN_ACCESS_TYPE_URL,
    "info:eu-repo/semantics/embargoedaccess": EMBARGO_ACCESS_TYPE_URL,
    "info:eu-repo/semantics/restrictedaccess": RESTRICTED_ACCESS_TYPE_URL,
    "info:eu-repo/semantics/closedaccess": RESTRICTED_ACCESS_TYPE_URL,
    "http://publications.europa.eu/resource/authority/access-right/public": OPEN_ACCESS_TYPE_URL,
    "http://publications.europa.eu/resource/authority/access-right/non_public": EMBARGO_ACCESS_TYPE_URL,
    "http://publications.europa.eu/resource/authority/access-right/restricted": RESTRICTED_ACCESS_TYPE_URL,
}
