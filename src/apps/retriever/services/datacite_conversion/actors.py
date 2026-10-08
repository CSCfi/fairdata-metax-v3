"""Creator/contributor/publisher conversion into Metax actors.

Handles person vs. organizational actors, affiliation/ROR/ORCID lookups, and
merging actors that appear more than once (e.g. a creator who is also a
contributor) into a single entry with combined roles.
"""


class ActorMixin:
    # TODO: Check mapping validity
    CONTRIBUTOR_ROLE_MAP = {
        "ContactPerson": "contributor",
        "DataCollector": "contributor",
        "DataCurator": "curator",
        "DataManager": "contributor",
        "Distributor": "contributor",
        "Editor": "contributor",
        "HostingInstitution": "contributor",
        "Producer": "creator",
        "ProjectLeader": "contributor",
        "ProjectManager": "contributor",
        "ProjectMember": "contributor",
        "RegistrationAgency": None,
        "RegistrationAuthority": None,
        "RelatedPerson": "contributor",
        "Researcher": "contributor",
        "ResearchGroup": "contributor",
        "RightsHolder": "rights_holder",
        "Sponsor": "contributor",
        "Supervisor": "contributor",
        "Translator": "contributor",
        "WorkPackageLeader": "contributor",
        "Other": "contributor",
    }

    def _build_organization(self, name: str, identifier: str | None = None,
                            id_scheme: str | None = None) -> dict:
        org: dict = {"pref_label": {"en": name}}
        if identifier:
            org["url"] = identifier
            if id_scheme == "ROR":
                org["in_scheme"] = "http://uri.suomi.fi/codelist/fairdata/organization"
        return org

    def _convert_actor(self, entry: dict, roles: list) -> dict:
        actor: dict = {"roles": roles}
        name_type = entry.get("nameType", "Personal")
        name_ids = entry.get("nameIdentifiers", [])
        affiliations = entry.get("affiliation", [])

        if name_type == "Organizational":
            ror = next((n["nameIdentifier"] for n in name_ids
                        if n.get("nameIdentifierScheme") == "ROR"), None)
            actor["organization"] = self._build_organization(
                entry.get("name", ""), ror, "ROR" if ror else None
            )
        else:
            given = entry.get("givenName", "")
            family = entry.get("familyName", "")
            full = f"{given} {family}".strip() or entry.get("name", "")
            person: dict = {"name": full}
            orcid = next((n["nameIdentifier"] for n in name_ids
                          if n.get("nameIdentifierScheme") == "ORCID"), None)
            if orcid:
                person["external_identifier"] = orcid
            actor["person"] = person

            if affiliations:
                aff = affiliations[0]
                if isinstance(aff, str):
                    actor["organization"] = self._build_organization(aff)
                else:
                    actor["organization"] = self._build_organization(
                        aff.get("name", ""),
                        aff.get("affiliationIdentifier"),
                        aff.get("affiliationIdentifierScheme"),
                )

        return actor

    @staticmethod
    def _actor_key(actor: dict) -> tuple:
        person = actor.get("person", {})
        org = actor.get("organization", {})
        pref_label = org.get("pref_label", {})
        return (
            "person" in actor,
            person.get("name", ""),
            person.get("external_identifier", ""),
            "organization" in actor,
            tuple(sorted(pref_label.items())),
            org.get("url", ""),
        )

    def _convert_actors(self, creators: list, contributors: list, publisher) -> list:
        merged: dict = {}

        def _add(actor: dict):
            key = self._actor_key(actor)
            if key in merged:
                for role in actor["roles"]:
                    if role not in merged[key]["roles"]:
                        merged[key]["roles"].append(role)
            else:
                merged[key] = {**actor, "roles": list(actor["roles"])}

        for c in creators:
            _add(self._convert_actor(c, ["creator"]))

        if publisher:
            pub_name = publisher.get("name", "") if isinstance(publisher, dict) else str(publisher)
            pub_id = None
            if isinstance(publisher, dict) and publisher.get("publisherIdentifierScheme") == "ROR":
                pub_id = publisher.get("publisherIdentifier")
            _add({
                "roles": ["publisher"],
                "organization": self._build_organization(pub_name, pub_id, "ROR" if pub_id else None),
            })

        for c in contributors:
            role = self.CONTRIBUTOR_ROLE_MAP.get(c.get("contributorType", "Other"))
            if role is None:
                continue
            _add(self._convert_actor(c, [role]))

        return list(merged.values())
