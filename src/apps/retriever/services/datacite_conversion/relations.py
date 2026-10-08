"""Related-identifier, relation-type, and resource-type resolution."""
from typing import Optional

from apps.refdata.models import RelationType, ResourceType

from .constants import DEFAULT_RELATION_TYPE_URL


class RelationMixin:
    # DataCite relationType -> Metax RelationType refdata url (the url is the
    # semantic-web URI of the relation, e.g. dcterms/cito/frbr - see
    # apps/refdata/local_data/relation_type.json).
    # TODO: Check mapping validity. DataCite relationTypes without a close
    # equivalent fall back to the generic dcterms:relation url.
    RELATION_TYPE_MAP = {
        "Cites": "http://purl.org/spar/cito/cites",
        "IsCitedBy": "http://purl.org/spar/cito/isCitedBy",
        "IsSupplementTo": "http://purl.org/vocab/frbr/core#isSupplementTo",
        "Continues": "http://purl.org/vocab/frbr/core#successorOf",
        "IsNewVersionOf": "http://www.w3.org/ns/adms#previous",
        "IsPreviousVersionOf": "http://www.w3.org/ns/adms#next",
        "HasPart": "http://purl.org/dc/terms/hasPart",
        "IsPartOf": "http://purl.org/dc/terms/isPartOf",
        "References": "http://purl.org/spar/cito/citesForInformation",
        "IsCompiledBy": "http://purl.org/spar/cito/isCompiledBy",
        "IsVariantFormOf": "http://purl.org/vocab/frbr/core#alternate",
        "IsIdenticalTo": "http://www.w3.org/2002/07/owl#sameAs",
        "IsDerivedFrom": "http://www.w3.org/ns/prov#wasDerivedFrom",
    }

    # DataCite resourceTypeGeneral -> Metax ResourceType refdata url. Derived
    # from the DataCite kernel-4 vocabulary terms recorded in each entry's
    # `same_as` in apps/refdata/local_data/resource_type.json.
    # TODO: Check mapping validity. resourceTypeGeneral values with no Metax
    # equivalent (e.g. Award, Book, JournalArticle) are left unresolved.
    RESOURCE_TYPE_MAP = {
        "Dataset": "http://uri.suomi.fi/codelist/fairdata/resource_type/code/dataset",
        "Software": "http://uri.suomi.fi/codelist/fairdata/resource_type/code/software",
        "Service": "http://uri.suomi.fi/codelist/fairdata/resource_type/code/service",
        "Model": "http://uri.suomi.fi/codelist/fairdata/resource_type/code/model",
        "Collection": "http://uri.suomi.fi/codelist/fairdata/resource_type/code/collection",
        "PhysicalObject": "http://uri.suomi.fi/codelist/fairdata/resource_type/code/physical_object",
        "Audiovisual": "http://uri.suomi.fi/codelist/fairdata/resource_type/code/audiovisual",
        "Image": "http://uri.suomi.fi/codelist/fairdata/resource_type/code/image",
        "Sound": "http://uri.suomi.fi/codelist/fairdata/resource_type/code/sound",
        "Text": "http://uri.suomi.fi/codelist/fairdata/resource_type/code/text",
        "Event": "http://uri.suomi.fi/codelist/fairdata/resource_type/code/event",
        "Workflow": "http://uri.suomi.fi/codelist/fairdata/resource_type/code/workflow",
        "Other": "http://uri.suomi.fi/codelist/fairdata/resource_type/code/other",
    }

    def _resolve_relation_type(self, relation_type: str) -> dict:
        """Resolve a DataCite relationType to a serialized Metax RelationType.

        Falls back to the generic dcterms:relation url, since relation_type
        is a required field on EntityRelation.
        """
        url = self.RELATION_TYPE_MAP.get(relation_type, DEFAULT_RELATION_TYPE_URL)
        rt = RelationType.objects.filter(url=url).first()
        return self._serialize_refdata(rt) if rt else {"url": url}

    def _resolve_resource_type(self, resource_type_general: str) -> Optional[dict]:
        """Resolve a DataCite resourceTypeGeneral to a serialized Metax ResourceType.

        Unlike relation_type, Entity.type is optional, so an unmapped or
        unresolved resourceTypeGeneral is simply left out.
        """
        url = self.RESOURCE_TYPE_MAP.get(resource_type_general)
        if not url:
            return None
        rt = ResourceType.objects.filter(url=url).first()
        return self._serialize_refdata(rt) if rt else {"url": url}

    def _convert_related_identifiers(self, related_ids: list) -> list:
        relations = []
        for r in related_ids:
            rel_id = r.get("relatedIdentifier", "")
            id_type = r.get("relatedIdentifierType", "")
            rel_type = r.get("relationType", "")
            resource_type = r.get("resourceTypeGeneral", "")

            if id_type == "DOI" and not rel_id.startswith("http"):
                identifier = f"https://doi.org/{rel_id}"
            else:
                identifier = rel_id

            entity: dict = {"entity_identifier": identifier}
            resolved_type = self._resolve_resource_type(resource_type)
            if resolved_type:
                entity["type"] = resolved_type

            relations.append({
                "entity": entity,
                "relation_type": self._resolve_relation_type(rel_type),
            })
        return relations
