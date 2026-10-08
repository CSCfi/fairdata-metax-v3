"""DataCite fundingReferences -> Metax project conversion."""


class FundingMixin:
    def _convert_funding(self, funding_refs: list) -> list:
        """Convert DataCite fundingReferences into Metax dataset projects.

        Each fundingReference becomes its own Metax project, since DataCite
        has no separate grouping construct for projects. DataCite also has no
        field for a project's participating organizations, so the funder
        organization is reused there - it's the only organization tied to the
        funding data.
        """
        projects = []
        for f in funding_refs:
            award_title = f.get("awardTitle") or f.get("awardNumber", "")
            funder_name = f.get("funderName", "")
            funder_id = f.get("funderIdentifier")
            id_scheme = f.get("funderIdentifierType")

            organization = None
            if funder_name or funder_id:
                organization = self._build_organization(funder_name, funder_id, id_scheme)

            funder: dict = {}
            if organization:
                funder["organization"] = organization

            funding: dict = {"funder": funder}
            award_number = f.get("awardNumber")
            if award_number:
                funding["funding_identifier"] = award_number

            project: dict = {
                "title": {"en": award_title},
                "participating_organizations": [organization] if organization else [],
                "funding": [funding],
            }
            award_uri = f.get("awardUri")
            if award_uri:
                project["project_identifier"] = award_uri

            projects.append(project)
        return projects
