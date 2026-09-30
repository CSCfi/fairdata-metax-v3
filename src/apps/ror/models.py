from __future__ import annotations

from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.fields import ArrayField
from django.db import models


class ActiveOrganizationManager(models.Manager):
    def get_queryset(self) -> models.QuerySet:
        return super().get_queryset().filter(status="active")

    def active(self) -> models.QuerySet:
        return self.get_queryset()


class RorAdminDate(models.Model):
    """Describes a date when action did happen, and the schema that was used.

    Attributes:
        date(CharField): Date in ISO-8601 format
        schema_version(CharField): Ror schema version
    """

    date = models.CharField(max_length=32, blank=True)
    schema_version = models.CharField(max_length=8, blank=True, null=True)


class RorAdmin(models.Model):
    """Administrative data from Ror.org.

    Attributes:
        created(OneToOneField): Describes when the entry was created and
            which version of the schema was used
        last_modified(OneToOneField): Describes when the entry was modified last,
            and which version of the schema was used
    """

    created = models.OneToOneField(RorAdminDate, on_delete=models.CASCADE, related_name="+")
    last_modified = models.OneToOneField(RorAdminDate, on_delete=models.CASCADE, related_name="+")


class RorOrganization(models.Model):
    """The metadata of an organization using ROR schema 2.1.

    Link to schema: https://github.com/ror-community/ror-schema/blob/master/ror_schema_v2_1.json

    Attributes:
        id(CharField): a unique ROR ID for the organization
        admin(OneToOneField): Administrative data from ROR admin
        domains(ArrayField(CharField)): A list of domains of the organization
        established(IntegerField): The year when the organization was founded
        external_ids(ReverseForeignKey): A list of external identifiers for the organization
        links(ReverseForeignKey): A list of URLs related to the organization
        locations(ReverseForeignKey): A list of physical locations where the organization operates in form of GeoNames
        names(ReverseForeignKey): A list of names of the organization
        relationships(ReverseForeignKey): A list of organizations that are related to this organization
        status(CharField(Enum)): The status of the organization. Choices: active, inactive. withdrawn
        types(ArrayField(CharField(Enum))): Organization type(s).
                Allowed types: education, healthcare, company, archive, nonprofit, government,
                               facility, funder, other
    """

    STATUS_ACTIVE = "active"
    STATUS_INACTIVE = "inactive"
    STATUS_WITHDRAWN = "withdrawn"
    STATUS_CHOICES = [
        (STATUS_ACTIVE, "Active"),
        (STATUS_INACTIVE, "Inactive"),
        (STATUS_WITHDRAWN, "Withdrawn"),
    ]
    ROR_TYPE_CHOICES = [
        ("education", "Education"),
        ("healthcare", "Healthcare"),
        ("company", "Company"),
        ("archive", "Archive"),
        ("nonprofit", "NonProfit"),
        ("government", "Government"),
        ("facility", "Facility"),
        ("funder", "Funder"),
        ("other", "Other"),
    ]

    id = models.CharField(max_length=64, unique=True, primary_key=True)
    admin = models.OneToOneField(RorAdmin, on_delete=models.CASCADE, null=True, default=None)
    domains = ArrayField(models.CharField(max_length=64), default=list, blank=True)
    established = models.IntegerField(blank=True, null=True)
    # external_ids (reverse relation)
    # links (reverse relation)
    # locations (reverse relation)
    # names (reverse relation)
    # relationships (reverse relation)
    status = models.CharField(
        max_length=16,
        choices=STATUS_CHOICES,
        default=STATUS_ACTIVE,
    )
    types = ArrayField(
        models.CharField(max_length=32, choices=ROR_TYPE_CHOICES), default=list, blank=True
    )

    objects = ActiveOrganizationManager()
    all_objects = models.Manager()

    class Meta:
        indexes = [
            models.Index(fields=["status", "id"]),
        ]

    def __str__(self) -> str:
        # names list is quaranteed to have exactly one name with type of ror_display by ROR 2.1 specs
        return str(self.id)


class RorOrganizationName(models.Model):
    NAME_TYPE_LABEL = "label"
    NAME_TYPE_ALIAS = "alias"
    NAME_TYPE_ACRONYM = "acronym"
    NAME_TYPE_ROR_DISPLAY = "ror_display"

    NAME_TYPE_CHOICES = [
        (NAME_TYPE_LABEL, "Label"),
        (NAME_TYPE_ALIAS, "Alias"),
        (NAME_TYPE_ACRONYM, "Acronym"),
        (NAME_TYPE_ROR_DISPLAY, "Ror Display"),
    ]

    organization = models.ForeignKey(
        RorOrganization,
        on_delete=models.CASCADE,
        related_name="names",
    )
    value = models.CharField(max_length=512, blank=True, default="")
    types = ArrayField(
        models.CharField(max_length=16, choices=NAME_TYPE_CHOICES), default=list, blank=True
    )
    lang = models.CharField(max_length=2, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["types", "value"]),
            GinIndex(
                fields=["value"], opclasses=["gin_trgm_ops"], name="ror_orgname_value_trgm_gin"
            ),
        ]

    def __str__(self) -> str:  # pragma: no cover - human-readable only
        return self.value


class RorExternalId(models.Model):
    EXT_ID_TYPE_FUNDREF = "fundref"
    EXT_ID_TYPE_GRID = "grid"
    EXT_ID_TYPE_ISNI = "isni"
    EXT_ID_TYPE_WIKIDATA = "wikidata"
    EXT_ID_TYPE_CHOICES = [
        (EXT_ID_TYPE_FUNDREF, "fundref"),
        (EXT_ID_TYPE_GRID, "grid"),
        (EXT_ID_TYPE_ISNI, "isni"),
        (EXT_ID_TYPE_WIKIDATA, "wikidata"),
    ]

    organization = models.ForeignKey(
        RorOrganization,
        on_delete=models.CASCADE,
        related_name="external_ids",
    )
    all = ArrayField(models.CharField(max_length=255), blank=True, default=list)
    preferred = models.CharField(max_length=255, blank=True, null=True)
    type = models.CharField(max_length=255, choices=EXT_ID_TYPE_CHOICES, blank=True)


class RorOrgLink(models.Model):
    """an URL of the organization

    attributes:
        type(CharField(Enum)): A type of the link. Choices: website, wikipedia.
        value(CharField): An URL link.
    """

    LINK_TYPE_WEBSITE = "website"
    LINK_TYPE_WIKIPEDIA = "wikipedia"
    LINK_TYPE_CHOICES = [
        (LINK_TYPE_WEBSITE, "website"),
        (LINK_TYPE_WIKIPEDIA, "wikipedia"),
    ]

    organization = models.ForeignKey(
        RorOrganization,
        on_delete=models.CASCADE,
        related_name="links",
    )
    type = models.CharField(max_length=32, choices=LINK_TYPE_CHOICES, blank=True)
    value = models.CharField(max_length=1024, blank=True)


class GeonamesDetails(models.Model):
    """A Partial details of the geonames record.

    Attributes:
        continent_code(CharField): Two digit continent code.
                Choices: af,an,as,eu,na,oc,sa
        continent_name(CharField): The name of the continent in english
        country_code(CharField): Two digit country code in ISO 3166-1 alpha-2 standard
        country_name(CharField): The name of the country in english
        country_subdivision_code(CharField): 2 or 3-character code for the highest-level country subdivision
        country_subdivision_name(CharField): Name of the subdivision
        lat(DecimalField): Geolocation Latitude in WGS84 standard
        lng(DecimalField): Geolocation Longitude in WGS84 standard
        name(CharField): Name of the location described in geonames entry
    """

    CONTINENT_CODE_CHOICES = [
        ("af", "Africa"),
        ("an", "Antarctica"),
        ("as", "Asia"),
        ("eu", "Europe"),
        ("na", "North America"),
        ("oc", "Oceania"),
        ("sa", "South America"),
    ]

    continent_code = models.CharField(max_length=2, choices=CONTINENT_CODE_CHOICES, blank=True)
    continent_name = models.CharField(max_length=32, blank=True, null=True)
    country_code = models.CharField(max_length=2, blank=True, null=True)
    country_name = models.CharField(max_length=512, blank=True, null=True)
    country_subdivision_code = models.CharField(max_length=3, blank=True, null=True)
    country_subdivision_name = models.CharField(max_length=512, blank=True, null=True)
    lat = models.DecimalField(max_digits=10, decimal_places=7, blank=True, null=True)
    lng = models.DecimalField(max_digits=10, decimal_places=7, blank=True, null=True)
    name = models.CharField(max_length=512, blank=True, null=True)

    class Meta:
        indexes = [
            models.Index(fields=["continent_code", "country_code"]),
        ]


class Geonames(models.Model):
    """A locational data in the form of GeoNames extract.

    attributes:
        geoname_details(One2One): Details ot the geonames record
        geonames_id(BigIntegerField): An identifier in the GeoNames database
    """

    organization = models.ForeignKey(
        RorOrganization,
        on_delete=models.CASCADE,
        related_name="locations",
    )
    geonames_id = models.BigIntegerField()
    geonames_details = models.OneToOneField(GeonamesDetails, on_delete=models.CASCADE)


class RorRelationship(models.Model):
    """A relation between two organizations.

    Attributes:
    ror_id(CharField): ROR ID of another organization
    label(CharField): Name of the another organization
    type(CharField): Type of relationship between the organization and
        another organization identified in relationships.id
        Choices: child, parent, related, successor, predecessor
    """

    RELATIONSHIP_TYPE_CHOICES = [
        ("child", "child"),
        ("parent", "parent"),
        ("related", "related"),
        ("successor", "successor"),
        ("predecessor", "predecessor"),
    ]
    organization = models.ForeignKey(
        RorOrganization,
        on_delete=models.CASCADE,
        related_name="relationships",
    )

    ror_id = models.CharField(max_length=64)
    type = models.CharField(max_length=32, choices=RELATIONSHIP_TYPE_CHOICES, blank=True)
    label = models.CharField(max_length=512, blank=True)
