import uuid

from django.contrib.gis.geos import GEOSGeometry
from django.contrib.postgres.fields import ArrayField, HStoreField
from django.contrib.gis.db import models
from django.utils.translation import gettext as _

from apps.common.copier import ModelCopier
from apps.common.helpers import geometry_has_m, make_2d
from apps.common.models import AbstractBaseModel, AbstractChildProperty
from apps.refdata import models as refdata
from apps.refdata.models import ConceptProxyMixin


def not_implemented_function(*args, **kwargs):
    raise NotImplementedError()


class AccessType(ConceptProxyMixin, refdata.AccessType):
    """Accessibility of the resource"""


class Language(ConceptProxyMixin, refdata.Language):
    """A language of the item.

    This refers to the natural language used for textual metadata (i.e. titles, descriptions, etc)
    of a cataloged resource (i.e. dataset or service) or the textual values of a dataset

    Note:
        Repeat this property if the resource is available in multiple languages.

    Note:
        The value(s) provided for members of a catalog (i.e. dataset or service)
        override the value(s) provided for the catalog if they conflict.

    DRF Property: dcterms:language

    Source: DCAT Version 3, Draft 11,
    https://www.w3.org/TR/vocab-dcat-3/#Property:resource_language
    """


class Theme(ConceptProxyMixin, refdata.Theme):
    """Keyword from KOKO ontology."""


def get_default_license():
    return refdata.License.objects.get(
        url="http://uri.suomi.fi/codelist/fairdata/license/code/other"
    ).id


class License(ConceptProxyMixin, refdata.License):
    """License from reference data."""


class DatasetLicense(AbstractChildProperty):
    """A legal document under which the resource is made available.

    RFD Property: dcterms:license

    Source: DCAT Version 3, Draft 11,
    https://www.w3.org/TR/vocab-dcat-3/#Property:resource_license
    """

    copier = ModelCopier(copied_relations=[], parent_relations=["access_rights"])

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    custom_url = models.URLField(max_length=512, blank=True, null=True)
    reference = models.ForeignKey(refdata.License, on_delete=models.CASCADE)
    title = HStoreField(help_text='example: {"en":"title", "fi":"otsikko"}', null=True, blank=True)
    description = HStoreField(
        help_text='example: {"en":"description", "fi":"kuvaus"}', null=True, blank=True
    )

    class Meta:
        ordering = ["created"]
        indexes = [
            models.Index(fields=["custom_url"]),
        ]

    def __str__(self):
        if self.custom_url:
            return self.custom_url
        return self.reference.pref_label.get("en", "")


class FieldOfScience(ConceptProxyMixin, refdata.FieldOfScience):
    """Field of Science classification of resource.

    Source: https://finto.fi/okm-tieteenala/en/
    """


class ResearchInfra(ConceptProxyMixin, refdata.ResearchInfra):
    """Research infrastructure classification of resource.

    Source: http://www.yso.fi/onto/koko/p34158
    """


class LifecycleEvent(ConceptProxyMixin, refdata.LifecycleEvent):
    """Lifecycle event of the resource."""


class PreservationEvent(ConceptProxyMixin, refdata.PreservationEvent):
    """Preservation event of the resource."""


class EventOutcome(ConceptProxyMixin, refdata.EventOutcome):
    """Event outcome of the resource."""


class IdentifierType(ConceptProxyMixin, refdata.IdentifierType):
    """Identifier type of the resource."""


class UseCategory(ConceptProxyMixin, refdata.UseCategory):
    """Use category type of the resource."""


class FileType(ConceptProxyMixin, refdata.FileType):
    """File type of the resource."""


class Location(ConceptProxyMixin, refdata.Location):
    """Location from reference data."""


class Spatial(AbstractChildProperty):
    """The geographical area covered by the dataset.

    Attributes:
        reference(refdata.Location): Location's reference
        full_address(models.CharField): The complete address written as a string,
            with or without formatting.
        geographic_name(models.CharField): A geographic name is a proper noun applied to
            a spatial object.
        dataset(Dataset): Dataset ForeignKey relation

    """

    copier = ModelCopier(
        copied_relations=["geolocations"], parent_relations=["dataset", "provenance"], bulk=True
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    reference = models.ForeignKey(
        refdata.Location, on_delete=models.CASCADE, blank=True, null=True
    )
    full_address = models.CharField(max_length=512, blank=True, null=True)
    geographic_name = models.CharField(max_length=512, blank=True, null=True)
    altitude_in_meters = models.FloatField(
        blank=True,
        null=True,
        help_text="The altitude of the geographical area (meters from WGS84 reference)",
    )
    custom_wkt = ArrayField(
        models.TextField(),
        blank=True,
        null=True,
        help_text=_("Additional wkt values according to WGS84"),
    )
    dataset = models.ForeignKey(
        "Dataset", on_delete=models.CASCADE, related_name="spatial", null=True, blank=True
    )

    def __str__(self):
        if self.geographic_name:
            return self.geographic_name
        if self.reference:
            return str(next(iter(self.reference.pref_label.items())))
        return "Spatial"

    class Meta(AbstractChildProperty.Meta):
        indexes = []


class GeoLocation(AbstractChildProperty):
    """GeoLocation includes the geographic locations and areas of the spatial data associated with the dataset.

    Attributes:
        spatial: Spatial ForeignKey relation
        geometry: A single geometry that is associated with the spatial/dataset data. Recognized geometries are
        POINT, MULTIPOINT, LINESTRING, MULTILINESTRING, POLYGON and MULTIPOLYGON
    """

    copier = ModelCopier(copied_relations=[], parent_relations=["spatial"])

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    spatial = models.ForeignKey(
        "Spatial", on_delete=models.CASCADE, related_name="geolocations", null=True, blank=True
    )
    geometry_2d = models.GeometryField(geography=True)  # Used for both 2d and 3d geometries
    geometry_3d = models.GeometryField(geography=True, dim=3, null=True, blank=True)
    properties = models.JSONField(null=True, blank=True)

    def __str__(self):
        return "GeoLocation"

    @property
    def geometry(self):
        """Return the highest dimensional version of the geometry."""
        return self.geometry_3d or self.geometry_2d

    @geometry.setter
    def geometry(self, geometry: GEOSGeometry):
        if geometry_has_m(geometry):
            raise ValueError("M coordinates not supported")
        if geometry.hasz:
            # Save 3d geometries as both 2d and 3d
            self.geometry_3d = geometry
            self.geometry_2d = make_2d(geometry)
        else:
            self.geometry_3d = None
            self.geometry_2d = geometry


class RelationType(ConceptProxyMixin, refdata.RelationType):
    """Entity relation type"""


class ResourceType(ConceptProxyMixin, refdata.ResourceType):
    """Type of related entity"""


class RestrictionGrounds(ConceptProxyMixin, refdata.RestrictionGrounds):
    """Reason for access restriction."""


class SensitivityRationale(ConceptProxyMixin, refdata.SensitivityRationale):
    """Rationale for marking data as sensitive"""


class FunderType(ConceptProxyMixin, refdata.FunderType):
    """Funder type"""
