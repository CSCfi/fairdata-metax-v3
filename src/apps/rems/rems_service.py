import logging
from collections.abc import Iterable
from typing import TYPE_CHECKING, List, Optional
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import exceptions

from apps.common.helpers import format_exception, single_translation
from apps.common.locks import lock_rems_publish
from apps.common.tasks import run_task
from apps.rems.email import send_emails_for_event
from apps.rems.events import Event
from apps.rems.form_builder import REMSFormBuilder, REMSTextField
from apps.rems.models import (
    EntityType,
    REMSCatalogueItem,
    REMSEntity,
    REMSForm,
    REMSLicense,
    REMSOrganization,
    REMSResource,
    REMSUser,
    REMSWorkflow,
)
from apps.rems.rems_session import REMSError, REMSSession
from apps.rems.signals import entitlement_ended
from apps.rems.types import (
    ApplicationBase,
    ApplicationCounts,
    ApplicationLicenseData,
    LicenseType,
)
from apps.users.models import AdminOrganization, MetaxUser

if TYPE_CHECKING:
    from apps.core.models import Dataset, DatasetLicense


logger = logging.getLogger(__name__)

not_removed: Q = Q(removed__isnull=True)


class REMSOperation(models.TextChoices):
    create = "create"  # create new entity (archive old if any)
    edit = "edit"  # update existing entity (allowed only for some fields)
    keep = "keep"  # use old entity as-is


class REMSService:
    """REMS service."""

    def __init__(self):
        self.organization = settings.REMS_ORGANIZATION_ID
        self.session = REMSSession()

    def get_entity_data(self, entity: REMSEntity) -> dict:
        """Get data of an entity from REMS."""
        if entity.entity_type == EntityType.USER:
            raise ValueError(f"Not supported for {entity.entity_type=}")

        resp = self.session.get(f"/api/{entity.entity_type}s/{entity.rems_id}")
        return resp.json()

    def archive_entity(self, entity: REMSEntity, disable_only=False):
        """Archive entity in REMS and soft delete it in Metax."""
        entity_type = entity.entity_type
        if entity.entity_type == EntityType.USER:
            raise ValueError(f"Not supported for {entity_type=}")

        logger.info(f"Archiving REMS entity {entity}")
        if entity.entity_type == EntityType.RESOURCE:
            # All linked catalogue items need to be archived before archiving resource.
            logger.info("Archiving related REMS catalogue items")
            resid = self.get_entity_data(entity)["resid"]
            self.archive_catalogue_items_by_resid(resid)
        elif entity.entity_type == EntityType.LICENSE:
            # TODO: Figure out what to do if a reference license changes
            if dataset := getattr(entity, "custom_license_dataset", None):
                # Linked catalogue item needs to be archived before archiving license.
                logger.info("Archiving related REMS resources")
                dataset_resource_id = self.get_dataset_resource_id(dataset)
                self.archive_resources_by_resid(dataset_resource_id)

        # Disabling hides an item from applicants.
        # Archiving also hides it in the administration view.
        self.session.put(
            f"/api/{entity_type}s/enabled",
            json={entity.rems_id_field: entity.rems_id, "enabled": False},
        )
        if not disable_only:
            self.session.put(
                f"/api/{entity_type}s/archived",
                json={entity.rems_id_field: entity.rems_id, "archived": True},
            )
        if not entity._state.adding:  # Don't try to delete temporary entities
            entity.delete(soft=True)

    def archive_catalogue_items_by_resid(self, resid: str):
        """Archive catalogue items by resid."""
        # The resource parameter for this query is the resid value, not the internal REMS id.
        item_data = self.session.get(
            "/api/catalogue-items", params={"resource": resid, "archived": "false"}
        ).json()
        for val in item_data:
            item = REMSCatalogueItem.objects.filter(rems_id=val["id"]).first()
            if not item:
                # Temporary entities, not saved to DB
                item = REMSCatalogueItem(rems_id=val["id"])
            self.archive_entity(item)

    def archive_resources_by_resid(self, resid: str):
        """Archive resources and linked catalogue items by resid."""
        # Linked catalogue item needs to be archived before archiving resource.
        item_data = self.session.get(
            "/api/resources", params={"resid": resid, "archived": "false"}
        ).json()
        for val in item_data:
            resource = REMSResource.objects.filter(rems_id=val["id"]).first()
            if not resource:
                # Temporary entities, not saved to DB
                resource = REMSResource(rems_id=val["id"])
            self.archive_entity(resource)

    def create_user(self, userid: str, name: str, email: Optional[str]) -> REMSEntity:
        """Create or update user."""
        self.session.post(
            "/api/users/create",  # Updates user if user already exists
            json={"userid": userid, "name": name, "email": email},
        )
        entity, _ = REMSUser.objects.get_or_create(key=userid, rems_id=userid)
        return entity

    def create_organization(self, organization_id: str, short_name: dict, name: dict):
        """Create or update organization."""
        data = {
            "organization/id": organization_id,
            "organization/name": name,
            "organization/short-name": short_name,
        }

        # Check if organization with specified id already exists
        exists = (
            self.session.get(
                f"/api/organizations/{organization_id}", json=data, allow_notfound=True
            ).status_code
            == 200
        )

        if exists:
            self.session.put("/api/organizations/edit", json=data)
        else:
            self.session.post("/api/organizations/create", json=data)
        entity, _ = REMSOrganization.objects.get_or_create(
            key=organization_id, rems_id=organization_id
        )
        return entity

    def get_default_organization_data(self):
        return {"organization/id": self.organization}

    def get_workflow_operation(self, new: dict, entity: REMSWorkflow) -> REMSOperation:
        """Determine what needs to be to catalogue item to get it match the new values."""
        if not entity:
            return REMSOperation.create  # Create new entity

        old_value = self.get_entity_data(entity)
        entity_data = {
            "type": old_value["workflow"]["type"],
            "organization": {"organization/id": old_value["organization"]["organization/id"]},
            "handlers": [handler["userid"] for handler in old_value["workflow"]["handlers"]],
            "title": old_value["title"],
            "forms": old_value["workflow"].get("forms", []),
        }

        if (
            new["type"] != entity_data["type"]
            or new["organization"] != entity_data["organization"]
            or new.get("forms", []) != entity_data["forms"]
        ):
            return REMSOperation.create  # Create new item, archive old
        if entity_data["title"] != new["title"] or set(entity_data["handlers"]) != set(
            new["handlers"]
        ):
            return REMSOperation.edit  # Update title and handlers
        return REMSOperation.keep  # No changes, use existing item

    def get_form_data(self, form_id) -> dict:
        return self.session.get(f"/api/forms/{form_id}").json()

    def create_manual_application_form(self) -> REMSForm:
        builder = REMSFormBuilder(
            organization=self.get_default_organization_data(),
            title={"en": "Data access request form", "fi": "Datan lupahakemus"},
            fields=[
                REMSTextField(
                    field_id="project_description",
                    title={
                        "en": "Description of your research project",
                        "fi": "Tutkimusprojektin kuvaus",
                    },
                ),
                REMSTextField(
                    field_id="access_control",
                    title={
                        "en": "Procedures to prevent unauthorized access to the requested data",
                        "fi": "Menettelyt luvattoman pääsyn estämiseksi pyydettyihin tietoihin",
                    },
                    optional=True,
                ),
                REMSTextField(
                    field_id="other_persons",
                    title={
                        "en": "Other persons presumed to get access to the requested data",
                        "fi": "Muut henkilöt joiden oletetaan saavan pääsyn pyydettyihin tietoihin",
                    },
                    optional=True,
                ),
            ],
        )

        # We could check if form is actually in use with /api/forms/<rems_id>/editable
        # and update instead of creating new.
        entity = REMSForm.objects.filter(key="manual-rems-application").first()
        if entity:
            if builder.is_changed(self.get_entity_data(entity)):
                logger.info(f"Form changed, disabling old version, rems_id={entity.rems_id}")
                self.archive_entity(entity, disable_only=True)  # can't archive form that is in use
            else:
                return entity  # No changes, return the existing form

        resp = self.session.post("/api/forms/create", json=builder.data)
        _id = resp.json()["id"]
        return REMSForm.objects.create(key="manual-rems-application", rems_id=_id)

    def create_workflow(
        self,
        key: str,
        title: str,
        handlers: List[str],
        forms: List[REMSForm] = [],
        metax_organization: Optional[
            str
        ] = None,  # Organization id in Metax, not the REMS organization
    ) -> REMSWorkflow:
        """Create or update REMS workflow."""
        entity = REMSWorkflow.objects.filter(key=key).first()
        data = {
            # "anonymize-handling": True, # enable to hide who handled application
            # Default workflow: Handlers can approve/deny applications by themselves.
            "type": "workflow/default",
            "organization": self.get_default_organization_data(),
            "handlers": handlers,  # list of userids, approve-bot for autoapprove
            "title": title,  # Not visible to users who apply
        }
        if forms:
            data["forms"] = [{"form/id": form.rems_id for form in forms}]

        op = self.get_workflow_operation(new=data, entity=entity)
        if op == REMSOperation.keep:
            return entity  # Reuse existing workflow

        if op == REMSOperation.edit:
            # Some workflow values can be edited, mainly title and handlers
            data["id"] = entity.rems_id
            data.pop("type", None)
            data.pop("organization", None)
            self.session.put("/api/workflows/edit", json=data)
            entity.refresh_from_db()
            return entity

        # Create new workflow
        if entity:
            self.archive_entity(entity)
        workflow = self.session.post("/api/workflows/create", json=data).json()
        entity = REMSWorkflow.objects.create(
            key=key, rems_id=workflow["id"], metax_organization=metax_organization
        )
        return entity

    def get_license_type(
        self, url: Optional[str] = None, description: Optional[dict] = None
    ) -> LicenseType:
        """Return license type based on input data."""
        if url and not description:
            return LicenseType.link
        if description and not url:
            return LicenseType.text
        raise ValueError("Expected exactly one of 'url' or 'description' to be set")

    def create_license(
        self,
        key: str,
        title: dict,
        url: Optional[str] = None,
        description: Optional[dict] = None,
        custom_license_dataset: Optional["Dataset"] = None,
        is_data_access_terms: bool = False,
    ):
        """Create REMS license."""
        license_type = self.get_license_type(url=url, description=description)

        entity_data = None
        entity = REMSLicense.objects.filter(key=key).first()
        if entity:
            value = self.get_entity_data(entity)
            entity_data = {
                "licensetype": value["licensetype"],
                "organization": {"organization/id": value["organization"]["organization/id"]},
                "localizations": value["localizations"],
            }

        data = {
            "licensetype": license_type,
            "organization": self.get_default_organization_data(),
        }

        if license_type == LicenseType.link:
            title_languages = list(title.keys())
            data["localizations"] = {
                lang: {"title": title[lang], "textcontent": url} for lang in title_languages
            }
        elif license_type == LicenseType.text:
            description_languages = list(description.keys())
            data["localizations"] = {
                lang: {"title": single_translation(title, lang), "textcontent": description[lang]}
                for lang in description_languages
            }

        if data == entity_data:
            return entity

        if entity:
            self.archive_entity(entity)

        lic = self.session.post("/api/licenses/create", json=data).json()
        entity = REMSLicense.objects.create(
            key=key,
            rems_id=lic["id"],
            custom_license_dataset=custom_license_dataset,
            is_custom_license=bool(custom_license_dataset),
            is_data_access_terms=is_data_access_terms,
        )
        return entity

    def create_license_from_dataset_license(self, dataset: "Dataset", license: "DatasetLicense"):
        is_reference_license = True
        custom_license_dataset = None
        description = None
        title = license.reference.pref_label
        url = license.reference.url
        if license.title or license.description or license.custom_url:
            is_reference_license = False

        if license.title:
            title = license.title

        if license.custom_url:  # User custom url instead of reference url
            url = license.custom_url

        if license.description:  # Use description instead of url
            url = None
            description = license.description

        if is_reference_license:
            # Use common key for identical reference licenses
            key = f"reference-license-{url}"
        else:
            # License has custom data, use per-dataset licenses
            key = f"dataset-{dataset.id}-license-{license.id}"
            custom_license_dataset = dataset

        return self.create_license(
            key=key,
            url=url or None,
            description=description or None,
            title=title,
            custom_license_dataset=custom_license_dataset,
        )

    def create_license_from_data_access_terms(self, dataset: "Dataset", terms: dict):
        key = f"dataset-{dataset.id}-access-terms"
        title = {"en": "Terms for data access", "fi": "Käyttöluvan ehdot"}
        return self.create_license(
            key=key,
            title=title,
            description=terms,
            custom_license_dataset=dataset,
            is_data_access_terms=True,
        )

    def get_license_ids(self, licenses: List[REMSLicense]):
        ids = []
        for lic in licenses:
            if lic.entity_type != EntityType.LICENSE:
                raise ValueError(f"Invalid EntityType for license: {lic.entity_type}")
            ids.append(lic.rems_id)
        return ids

    def create_resource(
        self,
        key: str,
        identifier: str,
        licenses: List[REMSLicense],
        dataset: Optional["Dataset"] = None,
    ) -> REMSResource:
        """Create or update REMS resource."""
        entity_data = None
        entity = REMSResource.objects.filter(key=key).first()
        if entity:
            value = self.get_entity_data(entity)
            entity_data = {
                "resid": value["resid"],
                "organization": {"organization/id": value["organization"]["organization/id"]},
                "licenses": [lic["id"] for lic in value["licenses"]],
            }

        data = {
            "resid": identifier,
            "organization": self.get_default_organization_data(),
            "licenses": self.get_license_ids(licenses),
        }
        if data == entity_data:
            return entity

        if entity:
            self.archive_entity(entity)

        resource = self.session.post("/api/resources/create", json=data).json()
        entity = REMSResource.objects.create(key=key, rems_id=resource["id"], dataset=dataset)
        return entity

    def get_catalogue_item_operation(self, new: dict, entity: REMSCatalogueItem) -> REMSOperation:
        """Determine what needs to be to catalogue item to get it match the new values."""
        if not entity:
            return REMSOperation.create  # Create new entity

        old_value = self.get_entity_data(entity)

        # Resource id works differently on creation vs getting an existing item
        # In POST /api/catalogue-items
        # - resid is resource.id
        #
        # In GET /api/catalogue-items/{item-id}
        # - resid is resource.resid (string assigned by Metax)
        # - resource-id is resource.id
        if (
            new["resid"] != old_value["resource-id"]
            or new["wfid"] != old_value["wfid"]
            or new.get("form") != old_value.get("form")
        ):
            return REMSOperation.create  # Create new item, archive old
        if new["localizations"] != old_value["localizations"]:
            return REMSOperation.edit  # Update localizations
        return REMSOperation.keep  # No changes, use existing item

    def create_catalogue_item(
        self,
        key: str,
        resource: REMSResource,
        workflow: REMSWorkflow,
        localizations: dict,
        form: Optional[REMSForm] = None,
    ):
        """Create or update catalogue item."""
        item = REMSCatalogueItem.objects.filter(key=key).first()
        data = {
            "resid": resource.rems_id,
            "wfid": workflow.rems_id,
            "organization": self.get_default_organization_data(),
            "localizations": localizations,
        }
        if form:
            data["form"] = form.rems_id

        op = self.get_catalogue_item_operation(data, item)
        if op == REMSOperation.keep:
            return item  # No changes, keep existing entity

        if op == REMSOperation.edit:
            # Edits an existing catalogue item.
            # Localizations can be modified even if applications exist
            data.pop("resid")
            data.pop("wfid")
            data.pop("form", None)
            self.session.put(
                "/api/catalogue-items/edit",
                json={"id": item.rems_id, **data},
            )
            item.refresh_from_db()
            return item

        if item:
            self.archive_entity(item)

        # New catalogue item needs to be created
        resp_item = self.session.post("/api/catalogue-items/create", json=data).json()
        new_id = resp_item["id"]

        return REMSCatalogueItem.objects.create(key=key, rems_id=new_id)

    def list_catalogue_items(self):
        resp = self.session.get(f"{self.base_url}/api/catalogue-items")
        return resp.json()

    def get_dataset_localizations(self, dataset: "Dataset"):
        """Get localizations for dataset."""
        localizations = {}
        for lang in ["en", "fi", "sv"]:
            if dataset.title.get(lang):
                localizations[lang] = {
                    "title": dataset.title.get(lang),
                    "infourl": f"https://{settings.ETSIN_URL}/dataset/{dataset.id}",
                }
        if not localizations:
            localizations["en"] = {
                "title": single_translation(dataset.title),
                "infourl": f"https://{settings.ETSIN_URL}/dataset/{dataset.id}",
            }

        return localizations

    def get_dataset(self, dataset: "Dataset") -> Optional[REMSCatalogueItem]:
        dataset_key = self.get_dataset_key(dataset)
        return REMSCatalogueItem.objects.filter(key=dataset_key).first()

    def get_dataset_key(self, dataset: "Dataset") -> str:
        """Get Metax internal key for REMS entities related to a dataset."""
        return f"dataset-{dataset.id}"

    def get_dataset_resource_id(self, dataset: "Dataset"):
        """Get REMS external resource identifier for dataset.

        The prefix is used for identifying which resources are generated
        by a specific Metax instance.
        """
        return f"{settings.REMS_RESOURCE_PREFIX}:{dataset.id}"

    def archive_unused_custom_licenses(
        self, dataset: "Dataset", used_licenses: Iterable[REMSLicense]
    ):
        """Archive custom REMS licenses that are no longer used in the dataset."""
        unused_licenses = dataset.custom_rems_licenses(manager="all_objects").exclude(
            rems_id__in=[l.rems_id for l in used_licenses]
        )
        for lic in unused_licenses:
            if not lic.removed:
                self.archive_entity(lic)
        dataset.custom_rems_licenses(manager="all_objects").remove(*unused_licenses)

    def get_organization_handlers(self, metax_organization: str) -> List[str]:
        organization_users = MetaxUser.objects.get_organization_admins(metax_organization)
        handlers = []
        for user in organization_users:
            handlers.append(
                self.create_user(
                    userid=user.username, name=user.get_full_name(), email=user.email
                ).rems_id
            )
        return sorted(handlers)

    def create_automatic_workflow(self, metax_organization: str) -> REMSWorkflow:
        handlers = self.get_organization_handlers(metax_organization)
        return self.create_workflow(
            key=f"automatic-{metax_organization}",
            title=f"Fairdata Automatic ({metax_organization})",
            handlers=["approver-bot", "rejecter-bot", settings.REMS_USER_ID, *handlers],
            metax_organization=metax_organization,
        )

    def create_manual_workflow(self, metax_organization: str) -> REMSWorkflow:
        handlers = self.get_organization_handlers(metax_organization)
        return self.create_workflow(
            key=f"manual-{metax_organization}",
            title=f"Fairdata Manual ({metax_organization})",
            handlers=["rejecter-bot", settings.REMS_USER_ID, *handlers],
            metax_organization=metax_organization,
        )

    def create_dataset_workflow(self, dataset: "Dataset") -> REMSWorkflow:
        """Get or create REMS workflow for dataset."""
        from apps.core.models.access_rights import REMSApprovalType

        organization_id = dataset.metadata_owner and dataset.metadata_owner.admin_organization
        if not organization_id:
            raise ValueError("Dataset is missing admin_organization.")

        organization: AdminOrganization = AdminOrganization.objects.filter(
            id=organization_id
        ).first()
        if not organization:
            raise ValueError(f"Unknown admin_organization {organization_id}.")

        if dataset.access_rights.rems_approval_type == REMSApprovalType.AUTOMATIC:
            return self.create_automatic_workflow(organization_id)
        if dataset.access_rights.rems_approval_type == REMSApprovalType.MANUAL:
            if not organization.allow_manual_rems_approval:
                raise ValueError(
                    f"Dataset admin organization does not allow manual REMS approval."
                )
            return self.create_manual_workflow(organization_id)
        raise ValueError("Dataset is not enabled for REMS.")

    def update_organization_workflows(self, metax_organization: str) -> List[REMSWorkflow]:
        """Update REMS workflows for Metax organization."""
        updated_workflows = []
        if REMSWorkflow.objects.filter(key=f"automatic-{metax_organization}").exists():
            updated_workflows.append(self.create_automatic_workflow(metax_organization))
        if REMSWorkflow.objects.filter(key=f"manual-{metax_organization}").exists():
            updated_workflows.append(self.create_manual_workflow(metax_organization))
        return updated_workflows

    @transaction.atomic
    def publish_dataset(
        self, dataset: "Dataset", raise_errors=False
    ) -> Optional[REMSCatalogueItem]:
        """Create or update catalogue item from a Metax dataset."""
        lock_rems_publish(id=dataset.id)

        if dataset.state != "published":
            raise ValueError("Dataset needs to be published to enable REMS.")

        if not dataset.data_catalog.rems_enabled:
            raise ValueError(f"Catalog {dataset.data_catalog.id} is not enabled for REMS.")

        if not dataset.is_rems_dataset:
            raise ValueError("Dataset is not enabled for REMS.")
        try:
            if dataset.rems_publish_error:
                dataset.rems_publish_error = None
                models.Model.save(dataset, update_fields=["rems_publish_error"])
            logging.info(f"Syncing dataset {dataset.id} ({dataset.persistent_identifier}) to REMS")
            dataset_key = self.get_dataset_key(dataset)

            old_workflow: REMSWorkflow | None = None
            if old_item := REMSCatalogueItem.objects.filter(key=dataset_key).first():
                old_workflow_id = self.get_entity_data(old_item)["wfid"]
                old_workflow = REMSWorkflow.objects.get(rems_id=old_workflow_id)

            workflow = self.create_dataset_workflow(dataset)
            if old_workflow and workflow.metax_organization != old_workflow.metax_organization:
                logger.info(
                    f"Workflow organization changed for dataset={dataset.id} "
                    f"{old_workflow=} {workflow.rems_id=}, "
                    "closing old applications"
                )
                self.close_dataset_applications(
                    dataset, comment="Permission granter organization has changed."
                )

            old_license_ids = set(self.get_dataset_rems_license_ids(dataset))

            licenses = []
            if terms := dataset.access_rights.data_access_terms:
                licenses.append(self.create_license_from_data_access_terms(dataset, terms))
            licenses.extend(
                [
                    self.create_license_from_dataset_license(dataset, license=dl)
                    for dl in dataset.access_rights.license.all()
                ]
            )

            # If dataset is already in REMS and licenses have changed,
            # old applications should be closed.
            new_license_ids = {lic.rems_id for lic in licenses}
            if old_license_ids and (new_license_ids != old_license_ids):
                logger.info(
                    f"Licenses changed for dataset={dataset.id} "
                    f"{new_license_ids=} {old_license_ids=}, closing old applications"
                )
                self.close_dataset_applications(dataset, comment="Dataset license has changed.")

            self.archive_unused_custom_licenses(dataset, licenses)

            resource = self.create_resource(
                key=dataset_key,
                identifier=self.get_dataset_resource_id(dataset),
                licenses=licenses,
                dataset=dataset,
            )

            form: REMSForm | None = None
            from apps.core.models.access_rights import REMSApprovalType

            if dataset.access_rights.rems_approval_type == REMSApprovalType.MANUAL:
                form = self.create_manual_application_form()

            return self.create_catalogue_item(
                key=dataset_key,
                resource=resource,
                workflow=workflow,
                localizations=self.get_dataset_localizations(dataset),
                form=form,
            )

        except Exception as e:
            if raise_errors:
                raise
            # If REMS sync fails, store error
            timestamp = timezone.now().isoformat(timespec="milliseconds")
            msg = f"REMS sync failed for dataset {dataset.id} {timestamp}\n\n"
            resp = getattr(e, "response", None)
            if resp is not None:
                msg = f"Response status {resp.status_code}:\n {resp.text}\n\n"

            msg += format_exception(e)
            logger.error(f"Dataset {dataset.id} REMS sync failed: {msg}")
            dataset.rems_publish_error = msg
            models.Model.save(dataset, update_fields=["rems_publish_error"])
            return None

    def close_dataset_applications(self, dataset: "Dataset", comment: str = ""):
        """Close all existing applications for dataset."""
        applications = self.get_applications_for_dataset(dataset, include_all=True)
        ids_to_close = [
            a["application/id"]
            for a in applications
            if a["application/state"]
            not in {
                "application.state/closed",
                "application.state/revoked",
                "application.state/rejected",
                # Drafts can't be closed, only the applicant can delete them
                "application.state/draft",
            }
        ]
        if not ids_to_close:
            return

        logger.info(f"Closing {len(ids_to_close)} applications for dataset {dataset.id}")
        for application_id in ids_to_close:
            self.close_application_as_owner(application_id=application_id, comment=comment)
            logger.info(f"Closed application {application_id}")

    @transaction.atomic
    def unpublish_dataset(
        self, dataset: "Dataset", raise_errors=False
    ) -> Optional[REMSCatalogueItem]:
        """Close applications, disable and archive dataset in REMS."""
        lock_rems_publish(id=dataset.id)

        resources = dataset.rems_resources.all()
        if not resources:
            raise ValueError("Dataset is not in REMS.")

        if dataset.rems_publish_error:
            dataset.rems_publish_error = None
            models.Model.save(dataset, update_fields=["rems_publish_error"])

        logging.info(
            f"Unpublishing dataset {dataset.id} ({dataset.persistent_identifier}) from REMS"
        )

        try:
            self.close_dataset_applications(dataset, comment="Dataset is no longer in REMS.")
            resid = self.get_dataset_resource_id(dataset)
            self.archive_catalogue_items_by_resid(resid)
            self.archive_resources_by_resid(resid)
            self.archive_unused_custom_licenses(dataset, used_licenses=[])

        except Exception as e:
            if raise_errors:
                raise

            # If REMS sync fails, store error
            timestamp = timezone.now().isoformat(timespec="milliseconds")
            msg = f"REMS unpublish failed for dataset {dataset.id} {timestamp}\n\n"
            resp = getattr(e, "response", None)
            if resp is not None:
                msg = f"Response status {resp.status_code}:\n {resp.text}\n\n"

            msg += format_exception(e)
            logger.error(f"Dataset {dataset.id} REMS unpublish failed: {msg}")
            dataset.rems_publish_error = msg
            models.Model.save(dataset, update_fields=["rems_publish_error"])
            return None

    def check_user(self, user: MetaxUser):
        """Check that user is a valid user for REMS."""
        if not getattr(user, "fairdata_username", None):
            raise ValueError("User should be a Fairdata user")

    def validate_field_values(self, application: dict, field_values: List[dict]):
        values: dict[tuple[int, str], str] = {}
        required_fields: list[tuple[int, str]] = []
        for form in application["application/forms"]:
            form_id = form["form/id"]
            for field in form["form/fields"]:
                field_id = field["field/id"]
                values[(form_id, field_id)] = None
                if not field.get("field/optional"):
                    required_fields.append((form_id, field_id))

        for field_value in field_values:
            form_id = field_value["form"]
            field_id = field_value["field"]
            if (form_id, field_id) not in values:
                raise exceptions.ValidationError(f"Unknown field {field_id} for form {form_id}")
            values[form_id, field_id] = field_value["value"]

        for field_value in required_fields:
            if not values.get(field_value):
                form_id, field_id = field_value
                raise exceptions.ValidationError(
                    f"Missing value for required field {field_id} for form {form_id}"
                )

    def submit_field_values(self, application_id: int, field_values: List[dict]):
        """Submit form field values for application."""
        application = self.session.get(f"/api/applications/{application_id}").json()

        self.validate_field_values(application, field_values)
        data = {"application-id": application_id, "field-values": field_values}
        self.session.post("/api/applications/save-draft", json=data)

    def validate_accepted_licenses(self, application: dict, accept_licenses: List[int]):
        all_licenses = set([lic["license/id"] for lic in application["application/licenses"]])
        if missing_licenses := all_licenses - set(accept_licenses):
            raise exceptions.ValidationError(
                f"All licenses need to be accepted. Missing: {sorted(missing_licenses)}"
            )

        if extra_licenses := set(accept_licenses) - all_licenses:
            raise exceptions.ValidationError(
                f"The following licenses are not available for the application: {sorted(extra_licenses)}"
            )

    def accept_licenses(self, application_id: int, licenses: List[int]):
        """Accept licenses for application.

        Expects the licenses list to contain all licenses required by the application.
        """
        application = self.session.get(f"/api/applications/{application_id}").json()

        # Accept licenses
        self.validate_accepted_licenses(application, licenses)

        data = {"application-id": application_id, "accepted-licenses": licenses}
        self.session.post("/api/applications/accept-licenses", json=data)

    def send_application_emails(self, application_id: int, event: Event):
        """Send emails for an application event."""
        application = self.session.get(f"/api/applications/{application_id}").json()
        run_task(send_emails_for_event, application=application, event=event)

    def submit_application_for_dataset(
        self,
        user: MetaxUser,
        dataset: "Dataset",
        application_id: int,
        accept_licenses: List[int],
        field_values: List[dict] = {},
    ) -> dict:
        """Update form values and accepted licenses for REMS application and submit it."""
        self.check_user(user)

        if not self.get_user_application_for_dataset(
            user, dataset=dataset, application_id=application_id
        ):
            raise exceptions.NotFound("REMS application not found")

        # Ensure user exists in REMS
        self.create_user(
            userid=user.fairdata_username, name=user.get_full_name(), email=user.email
        )

        # Create application for single dataset
        with self.session.as_user(user.fairdata_username):
            if field_values:
                self.submit_field_values(application_id=application_id, field_values=field_values)
            self.accept_licenses(application_id=application_id, licenses=accept_licenses)

            # On failed submit, may return 200 with success=false e.g.
            # {"success":false,"errors":[{"type":"t.actions.errors/licenses-not-accepted"}]}
            data = {"application-id": application_id}
            resp = self.session.post("/api/applications/submit", json=data)
            data = resp.json()
            data["application-id"] = application_id

        # Add reviewer instructions to the application as a remark made by the Metax user
        instructions = dataset.access_rights.data_access_reviewer_instructions
        if instructions and len(instructions) == 1:
            # When instructions have only one translation, use it directly.
            # Otherwise dict representation is used.
            instructions = next(iter(instructions.values()))
        if instructions:
            msg = f"Instructions for reviewers: {instructions}"
            self.session.post(
                "/api/applications/remark",
                json={"application-id": application_id, "comment": msg, "public": False},
            )

        self.send_application_emails(application_id, Event.SUBMITTED)

        # Check if application has been auto-approved, send email if so.
        # Would be nicer to listen to events from REMS but this works ok for now.
        application = self.session.get(f"/api/applications/{application_id}").json()
        if application["application/state"] == "application.state/approved":
            self.send_application_emails(application_id, Event.APPROVED)
        return data

    def create_application_for_dataset(
        self,
        user: MetaxUser,
        dataset: "Dataset | None",
        accept_licenses: List[int],
        field_values: List[dict] = {},
    ) -> dict:
        """Create and submit a REMS application for dataset."""
        self.check_user(user)

        item = REMSCatalogueItem.objects.filter(key=self.get_dataset_key(dataset)).first()
        if not item:
            raise ValueError("Dataset has not been published to REMS.")

        # Ensure user exists in REMS
        self.create_user(
            userid=user.fairdata_username, name=user.get_full_name(), email=user.email
        )

        # Create draft application for single dataset
        data = {"catalogue-item-ids": [item.rems_id]}
        with self.session.as_user(user.fairdata_username):
            # Create application, get the created application data
            application_id = self.session.post("/api/applications/create", json=data).json()[
                "application-id"
            ]
            logger.info(f"Created REMS application {application_id} for dataset {dataset.id}")

        data = self.submit_application_for_dataset(
            user=user,
            dataset=dataset,
            application_id=application_id,
            accept_licenses=accept_licenses,
            field_values=field_values,
        )
        return data

    def filter_applications(
        self,
        applications: list[dict],
        roles: Iterable | None = None,
        dataset_filter: Q | None = not_removed,
    ) -> list[dict]:
        """Filter applications belonging to datasets in this Metax instance.

        Applications have to match the following conditions:
        - Ext-id of all resources in application matches REMS_RESOURCE_PREFIX
        - All ext-ids match a dataset. By default, only non-removed datasets are matched.
        - When roles is provided, only applications with at least one matching role are returned.
        """
        from apps.core.models import Dataset

        matching_applications = []
        prefix = f"{settings.REMS_RESOURCE_PREFIX}:"

        # List of application dicts and their associated dataset ids
        applications_with_dataset_ids: list[tuple[dict, set[UUID]]] = []
        all_dataset_ids: set[UUID] = set()

        for application in applications:
            resources = application.get("application/resources", [])
            if len(resources) == 0:
                continue

            ext_ids = [res["resource/ext-id"] for res in resources]
            if not all(ext_id.startswith(prefix) for ext_id in ext_ids):
                continue

            # Filter by role
            if roles is not None and set(roles).isdisjoint(
                application.get("application/roles", [])
            ):
                continue

            # Determine dataset ids from ext-ids
            try:
                dataset_ids = {UUID(ext_id[len(prefix) :]) for ext_id in ext_ids}
                all_dataset_ids.update(dataset_ids)
                applications_with_dataset_ids.append((application, dataset_ids))
            except Exception as e:
                logger.error(f"Failed to convert ext-ids to UUIDs {e}")

        # Get applications that match a dataset
        datasets = Dataset.all_objects.filter(id__in=all_dataset_ids)
        if dataset_filter:
            datasets = datasets.filter(dataset_filter)
        matching_datasets = set(datasets.values_list("id", flat=True))
        for application, dataset_ids in applications_with_dataset_ids:
            if dataset_ids.issubset(matching_datasets):
                matching_applications.append(application)

        return matching_applications

    def get_applications_for_dataset(self, dataset: "Dataset", include_all=False) -> List[dict]:
        """Get all available applications for a dataset."""
        dataset_resource_id = self.get_dataset_resource_id(dataset)
        resp = self.session.get(f'/api/applications?query=resource:"{dataset_resource_id}"')

        # Get only applications with correct resource id and no other resources
        applications = []
        for application in self.filter_applications(resp.json()):
            resources = application["application/resources"]
            # All applications where dataset is one of the resources
            if include_all:
                if any(r["resource/ext-id"] == dataset_resource_id for r in resources):
                    applications.append(application)
            # Only applications where dataset is the only resource
            elif len(resources) == 1 and resources[0]["resource/ext-id"] == dataset_resource_id:
                applications.append(application)
        return applications

    def get_application_dataset(self, application: dict) -> "Dataset | None":
        """Get dataset that matches application."""
        from apps.core.models import Dataset

        try:
            extid = application["application/resources"][0]["resource/ext-id"]
        except Exception:
            logger.warning(
                f"No external resource id found for application {application['application/id']}"
            )
            return None

        dataset: Dataset | None = None
        prefix = f"{settings.REMS_RESOURCE_PREFIX}:"
        if extid.startswith(prefix):
            id_ = extid[len(prefix) :]
            try:
                dataset = Dataset.objects.get(id=id_)
            except (Exception, DjangoValidationError):
                logger.warning(
                    f"Dataset with {id_=} not found for application {application['application/id']}"
                )
        return dataset

    def get_dataset_application_counts(self, dataset: "Dataset") -> ApplicationCounts:
        """Count open and approved applications for dataset."""
        applications = self.get_applications_for_dataset(dataset, include_all=True)
        counts = ApplicationCounts()
        for application in applications:
            state = application["application/state"]
            if state == "application.state/approved":
                counts.approved += 1
            elif state in {"application.state/submitted", "application.state/returned"}:
                counts.submitted += 1
        return counts

    def get_user_applications_for_dataset(self, user: MetaxUser, dataset: "Dataset") -> List[dict]:
        self.check_user(user)

        dataset_resource_id = self.get_dataset_resource_id(dataset)
        with self.session.as_user(user.fairdata_username):
            resp = self.session.get(f'/api/my-applications?query=resource:"{dataset_resource_id}"')

        # Get only applications with correct resource id and no other resources
        applications = []
        for application in self.filter_applications(resp.json()):
            resources = application["application/resources"]
            if len(resources) == 1 and resources[0]["resource/ext-id"] == dataset_resource_id:
                applications.append(application)
        return applications

    def get_user_applications(self, user: MetaxUser, roles: Iterable | None = None):
        self.check_user(user)
        with self.session.as_user(user.fairdata_username):
            resp = self.session.get("/api/applications")
            return self.filter_applications(resp.json(), roles=roles)

    def get_user_applications_todo(self, user: MetaxUser):
        self.check_user(user)
        with self.session.as_user(user.fairdata_username):
            resp = self.session.get("/api/applications/todo")
            return self.filter_applications(resp.json())

    def get_user_applications_handled(self, user: MetaxUser):
        self.check_user(user)
        with self.session.as_user(user.fairdata_username):
            resp = self.session.get("/api/applications/handled")
            return self.filter_applications(resp.json())

    def _add_data_access_terms_field(self, application: dict):
        """Add is_data_access_terms boolean to REMS application data."""
        terms_rems_ids = set(  # REMS identifiers of data_access_terms licenses
            REMSLicense.objects.filter(
                rems_id__in=[
                    lic["license/id"] for lic in application.get("application/licenses", [])
                ],
                is_data_access_terms=True,
            ).values_list("rems_id", flat=True)
        )
        for license in application["application/licenses"]:
            license["is_data_access_terms"] = license["license/id"] in terms_rems_ids

    def get_user_application(
        self, user: MetaxUser, application_id: int, allow_errors: Optional[List[int]] = None
    ) -> Optional[dict]:
        self.check_user(user)
        try:
            with self.session.as_user(user.fairdata_username):
                resp = self.session.get(f"/api/applications/{application_id}")
        except REMSError as err:
            if err.response is None:
                raise
            if allow_errors and err.response.status_code in allow_errors:
                return None  # Return None instead of raising error
            raise

        application = resp.json()
        if len(self.filter_applications([application])) != 1:
            return None
        self._add_data_access_terms_field(application)
        return application

    def get_user_application_for_dataset(
        self, user: MetaxUser, dataset: "Dataset", application_id: int
    ) -> Optional[dict]:
        application = self.get_user_application(user, application_id=application_id)
        resources = application.get("application/resources", [])
        dataset_resource_id = self.get_dataset_resource_id(dataset)
        if len(resources) != 1 or resources[0]["resource/ext-id"] != dataset_resource_id:
            return None  # Support only applications where the dataset is the only resource

        return application

    def get_user_entitlements_for_dataset(self, user: MetaxUser, dataset: "Dataset") -> List[dict]:
        """Get active REMS entitlements to a dataset for user."""
        self.check_user(user)
        dataset_resource_id = self.get_dataset_resource_id(dataset)
        resp = self.session.get(
            f"/api/entitlements?resource={dataset_resource_id}&user={user.fairdata_username}"
        )
        return resp.json()

    def get_dataset_rems_license_ids(self, dataset: "Dataset") -> List[int]:
        """Get REMS license ids for dataset resource."""
        if resource := dataset.rems_resources.first():
            resource_data = self.get_entity_data(resource)
            return sorted(lic["id"] for lic in resource_data["licenses"])
        return []

    def get_application_base_for_dataset(self, dataset: "Dataset") -> ApplicationBase:
        """Get data needed for submitting a valid application.

        Normally REMS users cannot see the required forms and licenses for a catalogue item
        directly. This function provides a way to preview what an application would require
        without actually creating an application.

        Implemented
        - Licenses from resource

        Not implemented
        - Licenses from workflow
        - Form (from workflow, catalogue item)
        """
        dataset_key = self.get_dataset_key(dataset)
        resource = REMSResource.objects.get(key=dataset_key)
        catalogue_item = REMSCatalogueItem.objects.get(key=dataset_key)
        # TODO: Check resource and catalogue item are enabled?
        resource_data = self.get_entity_data(resource)
        licenses_data = resource_data.get("licenses")
        terms_rems_ids = set(  # REMS identifiers of data_access_terms licenses
            REMSLicense.objects.filter(
                rems_id__in=[lic["id"] for lic in licenses_data], is_data_access_terms=True
            ).values_list("rems_id", flat=True)
        )
        licenses = []
        for lic_data in licenses_data:
            licenses.append(
                ApplicationLicenseData.from_rems_license_data(
                    lic_data, is_data_access_terms=lic_data["id"] in terms_rems_ids
                )
            )

        # Only catalogue item form implemented, not workflow forms
        catalogue_item_data = self.get_entity_data(catalogue_item)
        forms = []
        if form_id := catalogue_item_data.get("formid"):
            forms.append(self.get_form_data(form_id))

        return ApplicationBase(licenses=licenses, forms=forms)

    def approve_application(self, handler: MetaxUser, application_id: int, comment: str = ""):
        """Approve REMS application."""
        # Ensure the REMS application exists for this user and is for this Metax instance
        application = self.get_user_application(
            user=handler, application_id=application_id, allow_errors=[403, 404]
        )
        if not application:
            raise exceptions.NotFound("REMS application not found")

        data = {
            "application-id": application_id,
        }
        if comment:
            data["comment"] = comment
        with self.session.as_user(handler.fairdata_username):
            resp = self.session.post("/api/applications/approve", json=data)

        self.send_application_emails(application_id, Event.APPROVED)
        return resp.json()

    def reject_application(self, handler: MetaxUser, application_id: int, comment: str = ""):
        """Reject REMS application."""
        # Ensure the REMS application exists for this user and is for this Metax instance
        application = self.get_user_application(
            user=handler, application_id=application_id, allow_errors=[403, 404]
        )
        if not application:
            raise exceptions.NotFound("REMS application not found")

        data = {
            "application-id": application_id,
        }
        if comment:
            data["comment"] = comment
        with self.session.as_user(handler.fairdata_username):
            resp = self.session.post("/api/applications/reject", json=data)

        run_task(send_emails_for_event, application=application, event=Event.REJECTED)
        return resp.json()

    def close_application(self, handler: MetaxUser, application_id: int, comment: str = ""):
        """Close REMS application.

        A submitted or approved application can be closed to mark it as no longer relevant.
        Closing an approved application will also remove the associated entitlements.
        """
        # Ensure the REMS application exists for this user and is for this Metax instance
        application = self.get_user_application(
            user=handler, application_id=application_id, allow_errors=[403, 404]
        )
        if not application:
            raise exceptions.NotFound("REMS application not found")

        data = {"application-id": application_id}
        if comment:
            data["comment"] = comment

        with self.session.as_user(handler.fairdata_username):
            resp = self.session.post("/api/applications/close", json=data)

        entitlement_ended.send(sender=None, application=application, event=Event.CLOSED)
        run_task(send_emails_for_event, application=application, event=Event.CLOSED)
        return resp.json()

    def return_application(self, handler: MetaxUser, application_id: int, comment: str = ""):
        """Request changes to previously submitted REMS application."""
        # Ensure the REMS application exists for this user and is for this Metax instance
        application = self.get_user_application(
            user=handler, application_id=application_id, allow_errors=[403, 404]
        )
        if not application:
            raise exceptions.NotFound("REMS application not found")

        data = {"application-id": application_id}
        if comment:
            data["comment"] = comment

        with self.session.as_user(handler.fairdata_username):
            resp = self.session.post("/api/applications/return", json=data)

        run_task(send_emails_for_event, application=application, event=Event.RETURNED)
        return resp.json()

    def close_application_as_owner(self, application_id: int, comment: str = ""):
        """Close REMS application as the REMS owner."""
        resp = self.session.get(f"/api/applications/{application_id}")
        application = resp.json()
        if not application:
            return None

        data = {"application-id": application_id}
        if comment:
            data["comment"] = comment
        resp = self.session.post("/api/applications/close", json=data)

        entitlement_ended.send(sender=None, application=application, event=Event.CLOSED)
        run_task(send_emails_for_event, application=application, event=Event.CLOSED)
        return resp.json()
