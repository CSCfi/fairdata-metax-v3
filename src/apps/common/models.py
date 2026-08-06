import functools
import re
import uuid
import warnings
from typing import ClassVar, Dict, Iterator

from django.conf import settings
from django.contrib.postgres.fields import HStoreField
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import Manager
from django.db.models.query import QuerySet
from django.utils import timezone
from model_utils.models import TimeStampedModel
from polymorphic.models import PolymorphicModel

from apps.common.copier import ModelCopier
from apps.common.managers import ProxyBasePolymorphicManager
from apps.common.serializers.lazy import LazyInstanceSaver


class SystemCreatorBaseModel(models.Model):
    """Abstact model with system creator field."""

    system_creator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="%(app_label)s_%(class)ss",
        null=True,
        editable=False,
        blank=True,
    )

    class Meta:
        abstract = True


class CustomSoftDeletableQuerySet(QuerySet):
    """Customized version of model_utils SoftDeletableQuerySet
    QuerySet for SoftDeletableModel. Instead of removing instance sets
    its ``removed`` field to timestamp.
    """

    def delete(self):
        """
        Soft delete objects from queryset (set their ``removed``
        field to current timestamp)
        """
        self.update(removed=timezone.now())


class CustomSoftDeletableManager(models.Manager):
    """Customized version of model_utils SoftDeletableManager
    Manager that limits the queryset by default to show only not removed
    instances of model.
    """

    _queryset_class = CustomSoftDeletableQuerySet

    def __init__(self, *args, _emit_deprecation_warnings=False, **kwargs):
        self.emit_deprecation_warnings = _emit_deprecation_warnings
        super().__init__(*args, **kwargs)

    def get_queryset(self):
        """
        Return queryset limited to not removed entries.
        """

        if self.emit_deprecation_warnings:
            warning_message = (
                "{0}.objects model manager will include soft-deleted objects in an "
                "upcoming release; please use {0}.available_objects to continue "
                "excluding soft-deleted objects. See "
                "https://django-model-utils.readthedocs.io/en/stable/models.html"
                "#softdeletablemodel for more information."
            ).format(self.model.__class__.__name__)
            warnings.warn(warning_message, DeprecationWarning)

        kwargs = {"model": self.model, "using": self._db}
        if hasattr(self, "_hints"):
            kwargs["hints"] = self._hints

        return self._queryset_class(**kwargs).filter(removed__isnull=True)


class CustomSoftDeletableModel(models.Model):
    """Customized version of model_utils SoftDeletableModel"""

    objects = CustomSoftDeletableManager()
    available_objects = CustomSoftDeletableManager()
    all_objects = models.Manager()
    removed = models.DateTimeField(null=True, blank=True, editable=False)

    def delete(self, using=None, soft=True, *args, **kwargs):
        """
        Soft delete object (set its ``removed`` field to current time).
        Actually delete object if setting ``soft`` to False.
        """
        if soft:
            self.removed = timezone.now()
            self.save(using=using)
        else:
            return super().delete(using=using, *args, **kwargs)

    class Meta:
        abstract = True


class AbstractBaseModel(SystemCreatorBaseModel, TimeStampedModel, CustomSoftDeletableModel):
    """Adds soft-delete and created / modified timestamp functionalities

    Added fields are:
     - created
     - modified
     - removed
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    class Meta:
        abstract = True
        get_latest_by = "modified"
        ordering = ["created", "id"]


class DeprecatedCustomSoftDeletableManager(CustomSoftDeletableManager):
    """Manager where existing soft deletions are respected but new deletions use hard delete."""

    _queryset_class = QuerySet  # QuerySet.delete uses hard delete


class AbstractParent(models.Model):
    """Class for parent models of AbstractChildProperty.

    Subclasses should call delete_orphaned_child_properties in
    their delete function for hard delete.
    """

    # Cached list of child properties
    _child_property_fields: ClassVar[list[models.Field] | None] = None

    # List of relations to ignore
    exclude_child_property_fields: ClassVar[list[str]] = []

    @classmethod
    def get_child_fields(cls) -> list[models.Field]:
        """Get child AbstractChildProperty fields."""
        if cls._child_property_fields is not None:
            return cls._child_property_fields

        fields = []
        for field in cls._meta.get_fields():
            if not field.is_relation:
                continue
            if field.name in cls.exclude_child_property_fields:
                continue

            # Check if the related model is a child of current model
            if issubclass(field.related_model, AbstractChildProperty):
                related_parents = field.related_model.get_parent_relations()
                if field.remote_field.name in related_parents:
                    fields.append(field)

        cls._child_property_fields = fields
        return fields

    def get_child_instances(self) -> list["AbstractChildProperty"]:
        """Return list of direct child instances."""
        child_fields = self.get_child_fields()
        child_instances: list[AbstractChildProperty] = []
        for field in child_fields:
            rel: AbstractChildProperty | Manager | None = getattr(self, field.name, None)
            if isinstance(rel, Manager):
                child_instances.extend(rel.all())
            elif rel is not None:
                child_instances.append(rel)
        return child_instances

    def collect_deletions(self, to_delete: set | None = None) -> set["AbstractChildProperty"]:
        """Return nested child objects that should be deleted if current object is deleted.

        If to_delete is specified, it is modified in-place.
        """
        if to_delete is None:
            to_delete = {self}

        child_instances = self.get_child_instances()
        for child in child_instances:
            child.collect_deletions(to_delete=to_delete)
        return to_delete

    def delete_orphaned_child_properties(self):
        """Delete all nested children that would be orphaned by deletion of self."""
        to_delete = self.collect_deletions()
        to_delete.remove(self)  # Exclude self from delete

        lazy_saver = LazyInstanceSaver()
        lazy_saver.add_delete(*to_delete)
        lazy_saver.save()

    class Meta:
        abstract = True


class AbstractChildProperty(AbstractParent, AbstractBaseModel):
    """Base class for models whose lifecycle is tied to a specific parent model.

    Parent relations should be defined in copier.parent_relations and should not form cycles.
    """

    copier: ClassVar[ModelCopier]  # Subclasses should define a copier

    # Models have 'removed' timestamp but soft deleting is disabled
    # so no new soft deletions should happen.
    objects = DeprecatedCustomSoftDeletableManager()
    available_objects = DeprecatedCustomSoftDeletableManager()
    all_objects = models.Manager()

    # Cached list of child properties
    _child_property_fields: ClassVar[list[models.Field] | None] = None

    @classmethod
    def get_parent_relations(cls) -> list[str]:
        copier = getattr(cls, "copier", None)
        if not isinstance(copier, ModelCopier):
            raise TypeError(f"Expected {cls.__name__}.copier to be a ModelCopier instance")

        return copier.parent_relations

    def has_non_deleted_parents(self, to_delete: set) -> bool:
        """Return True if object has parents that are not being deleted."""
        for parent_rel_name in self.copier.parent_relations:
            parent = getattr(self, parent_rel_name, None)
            if isinstance(parent, Manager):
                if any(p for p in parent.all() if not p.removed and p not in to_delete):
                    return True
            elif parent is not None and not parent.removed and parent not in to_delete:
                return True
        return False

    def collect_deletions(self, to_delete: set | None = None) -> set[models.Model]:
        """Return objects that should be deleted if current object is deleted.

        If to_delete is specified, it is modified in-place.
        """
        if to_delete is None:
            to_delete = {self}

        # Don't add to deleted objects if a non-deleted parent remains
        if self not in to_delete:
            if self.has_non_deleted_parents(to_delete):
                return to_delete
            to_delete.add(self)

        # Recurse child objects that haven't yet been marked for deletion
        child_instances = self.get_child_instances()
        for child in child_instances:
            if child not in to_delete:
                child.collect_deletions(to_delete)
        return to_delete

    def delete(self, *args, soft=False, **kwargs):
        if soft:
            raise ValueError(f"Soft delete is not supported for {self.__class__.__name__}")

        self.delete_orphaned_child_properties()
        return super().delete(*args, soft=False, **kwargs)

    class Meta(AbstractBaseModel.Meta):
        abstract = True


class AbstractFreeformConcept(AbstractBaseModel):
    """Permissive version of concept object with added custom fields

    Necessary for objects that do not conform to the requirements of reference data. Should only be used with core-app.

    Attributes:
        title (HstoreField): property title, usually this would be pref_label in reference data
        pref_label (HStoreField): title of the concept
        description (HStoreField): detailed freeform description of the concept
        in_scheme (models.URLField): scheme of the concept
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    pref_label = HStoreField(
        blank=True, null=True, help_text="The preferred label of the concept."
    )
    definition = HStoreField(
        blank=True, null=True, help_text="Definition or formal explanation of the concept."
    )
    concept_identifier = models.URLField(
        max_length=512, help_text="An URL identifying the concept."
    )
    in_scheme = models.URLField(
        max_length=255, null=True, blank=True, help_text="The scheme the concept belongs to."
    )

    class Meta(AbstractBaseModel.Meta):
        abstract = True

    def __str__(self):
        return str({k: v for k, v in self.__dict__.items() if v is not None})


class ProxyBasePolymorphicModel(PolymorphicModel):
    """Base class for models instantiated as one of their proxy classes.

    Provider helper functions for choosing proxy class based on value
    defined by proxy_lookup_field.

    Mapping of proxy_lookup_field values to proxy models is determined by
    the proxy_mapping dict.

    Actual class is determined by polymorphic_ctype_id ContentType field.
    """

    objects = ProxyBasePolymorphicManager()

    # Subclasses need to define these values
    proxy_mapping: Dict[str, str]  # map field value to proxy class name
    proxy_lookup_field: str  # field used for determining proxy class

    class Meta:
        abstract = True

    @classmethod
    def get_proxy_instance(cls, *args, **kwargs) -> models.Model:
        """Return new proxy model instance with supplied arguments.

        Proxy model is determined from proxy lookup field value in keyword arguments."""
        if not cls.proxy_lookup_field in kwargs:
            raise ValueError(f"Expected {cls.proxy_lookup_field} keyword argument.")
        model = cls.get_proxy_model(kwargs[cls.proxy_lookup_field])
        return model(*args, **kwargs)

    @classmethod
    @functools.lru_cache
    def get_proxy_model(cls, lookup_value) -> models.Model:
        """Return proxy model corresponding to lookup_value."""
        proxy_name = cls.proxy_mapping.get(lookup_value)
        if not proxy_name:
            raise ValueError(f"Unknown {cls.proxy_lookup_field} value {lookup_value}.")
        for proxy_cls in cls.get_proxy_classes():
            if proxy_name == proxy_cls.__name__:
                return proxy_cls
        raise ValueError(
            f"{cls.__name__} proxy {proxy_name} "
            f"not found for {cls.proxy_lookup_field} value {lookup_value}."
        )

    @classmethod
    def get_proxy_classes(cls) -> Iterator[models.Model]:
        """Get proxy subclasses and also current class if it's a proxy."""
        if cls._meta.proxy:
            yield cls
        yield from cls.get_proxy_subclasses()

    @classmethod
    def get_proxy_subclasses(cls) -> Iterator[models.Model]:
        """Get all proxy subclasses recursively."""
        for subclass in cls.__subclasses__():
            if subclass._meta.proxy:
                yield from subclass.get_proxy_subclasses()
                yield subclass

    def save(self, *args, **kwargs):
        """Raise error if proxy_lookup_field value does not match current model."""
        proxy = self.get_proxy_model(getattr(self, self.proxy_lookup_field))
        is_correct_proxy_model = self.__class__ == proxy
        if not is_correct_proxy_model:
            raise ValueError(
                f"Wrong type {self.__class__.__name__} "
                f"for {self.proxy_lookup_field} value '{self.storage_service}', "
                f"expected {proxy.__name__}."
            )
        return super().save(*args, **kwargs)


# Very permissive regex for validating "type/subtype" style string
# https://www.rfc-editor.org/rfc/rfc2045#section-5.1
mediatype_regex = re.compile(r".+/.+")


class MediaTypeValidator(RegexValidator):
    """Validator for media types (formerly MIME types)."""

    def __init__(self, **kwargs):
        super().__init__(regex=mediatype_regex, **kwargs)
