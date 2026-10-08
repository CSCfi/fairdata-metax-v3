"""Access rights, license, and embargo-date resolution.

Note: `_find_embargo_date` and `_convert_access_rights` rely on
`_fix_date_format` from DateMixin, and license/access-type resolution relies
on `_serialize_refdata` from RefdataMixin - both are mixed into the same
DataciteToMetax class alongside this one.
"""
from typing import Optional

from apps.refdata.models import AccessType, License

from .constants import (
    ACCESS_RIGHT_URI_TO_ACCESS_TYPE,
    EMBARGO_ACCESS_TYPE_URL,
    OPEN_ACCESS_TYPE_URL,
    OTHER_LICENSE_URL,
)


class AccessRightsMixin:
    def _resolve_license(self, rights: dict) -> dict:
        """Resolve a DataCite rights entry to a serialized Metax License."""
        rights_id = rights.get("rightsIdentifier", "")
        if rights_id:
            lic = License.objects.filter(license_identifier__iexact=rights_id).first()
            if lic:
                return self._serialize_refdata(lic)

        rights_uri = rights.get("rightsUri", "")
        if rights_uri:
            lic = (
                License.objects.filter(url=rights_uri).first()
                or License.objects.filter(same_as__contains=[rights_uri]).first()
            )
            if lic:
                return self._serialize_refdata(lic)

        lic = License.objects.filter(url=OTHER_LICENSE_URL).first()
        return self._serialize_refdata(lic) if lic else {"url": OTHER_LICENSE_URL}

    def _find_embargo_date(self, dates: list) -> Optional[str]:
        """DataCite records embargoes with a dateType=Available entry holding the lift date."""
        for d in dates:
            if d.get("dateType") == "Available":
                return self._fix_date_format(d.get("date", ""))
        return None

    def _resolve_access_type_url(self, rights_list: list) -> Optional[str]:
        for r in rights_list:
            for candidate in (r.get("rightsUri", ""), r.get("rightsIdentifier", "")):
                if not candidate:
                    continue
                access_type_url = ACCESS_RIGHT_URI_TO_ACCESS_TYPE.get(candidate.strip().lower())
                if access_type_url:
                    return access_type_url
        return None

    def _convert_access_rights(self, rights_list: list, dates: Optional[list] = None) -> dict:
        dates = dates or []
        available = self._find_embargo_date(dates)
        access_type_url = self._resolve_access_type_url(rights_list)
        if not access_type_url and available:
            access_type_url = EMBARGO_ACCESS_TYPE_URL
        if not access_type_url:
            access_type_url = OPEN_ACCESS_TYPE_URL

        access_type = AccessType.objects.filter(url=access_type_url).first()
        licenses = [self._resolve_license(r) for r in rights_list]

        access_rights = {
            "license": licenses,
            "access_type": self._serialize_refdata(access_type) if access_type else {"url": access_type_url},
            "restriction_grounds": [],
        }
        if access_type_url == EMBARGO_ACCESS_TYPE_URL and available:
            access_rights["available"] = available

        return access_rights
