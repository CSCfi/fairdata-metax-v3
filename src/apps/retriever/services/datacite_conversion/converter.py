"""Top-level DataCite -> Metax V3 conversion orchestrator."""

from .access_rights import AccessRightsMixin
from .actors import ActorMixin
from .dates import DateMixin
from .funding import FundingMixin
from .geolocations import GeoLocationMixin
from .languages import LanguageMixin
from .refdata import RefdataMixin
from .relations import RelationMixin
from .subjects import SubjectMixin
from .titles import TitleMixin


class DataciteToMetax(
    TitleMixin,
    LanguageMixin,
    ActorMixin,
    AccessRightsMixin,
    SubjectMixin,
    DateMixin,
    RelationMixin,
    GeoLocationMixin,
    FundingMixin,
    RefdataMixin,
):
    """Convert a DataCite record (full API response or bare attributes) to Metax V3.

    Each concern (actors, access rights, dates, subjects, relations,
    geolocations, funding, ...) lives in its own mixin module alongside this
    one; `convert` just wires their outputs together into the Metax shape.
    """

    def convert(self, datacite: dict) -> dict:
        if "data" in datacite:
            attrs = datacite["data"]["attributes"]
        elif "attributes" in datacite:
            attrs = datacite["attributes"]
        else:
            attrs = datacite

        doi = attrs.get("doi", "")
        persistent_identifier = f"doi:{doi}" if doi and not doi.startswith("doi:") else doi

        default_lang = self._infer_default_language(attrs)
        title = self._convert_title(attrs.get("titles", []), default_lang)
        description = self._convert_description(attrs.get("descriptions", []), default_lang)
        actors = self._convert_actors(
            attrs.get("creators", []),
            attrs.get("contributors", []),
            attrs.get("publisher"),
        )

        lang_code = attrs.get("language")
        languages = [self._convert_language(lang_code)] if lang_code else []
        languages = [l for l in languages if l]

        access_rights = self._convert_access_rights(attrs.get("rightsList", []), attrs.get("dates", []))
        keywords, field_of_science = self._convert_subjects(attrs.get("subjects", []))
        issued, temporal = self._convert_dates(attrs.get("dates", []), attrs.get("publicationYear"))
        relation = self._convert_related_identifiers(attrs.get("relatedIdentifiers", []))
        spatial = self._convert_geo_locations(attrs.get("geoLocations", []))
        projects = self._convert_funding(attrs.get("fundingReferences", []))
        metadata_owner = {"user": "Metax service", "organization": "csc.fi", "admin_organization": "csc.fi", }

        metax: dict = {
            "access_rights": access_rights,
            "actors": actors,
            "description": description,
            "field_of_science": field_of_science,
            "infrastructure": [],
            "keyword": keywords,
            "language": languages,
            "other_identifiers": [],
            "projects": projects,
            "provenance": [],
            "relation": relation,
            "remote_resources": [],
            "spatial": spatial,
            "temporal": temporal,
            "theme": [],
            "title": title,
            "metadata_owner": metadata_owner,
        }

        if persistent_identifier:
            metax["persistent_identifier"] = persistent_identifier
        if issued:
            metax["issued"] = issued

        return metax
