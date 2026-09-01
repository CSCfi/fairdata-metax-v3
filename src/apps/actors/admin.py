from django import forms
from django.contrib import admin
from django.db.models import Case, When
from django.urls import reverse
from django.utils.html import format_html, format_html_join

from apps.actors.models import Actor, Organization, Person
from apps.common.admin import CommonAdmin
from apps.core.models import DatasetActor


class OrganizationAdminForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "parent" in self.fields:
            self.fields["parent"].queryset = self.fields["parent"].queryset.exclude(
                id=self.instance.id
            )


@admin.register(Organization)
class OrganizationAdmin(CommonAdmin):
    form = OrganizationAdminForm
    search_fields = ("url", "pref_label")
    list_display = ("id", "url", "label_en", "parent_label")
    ordering = ["url"]
    autocomplete_fields = ("parent",)
    readonly_fields = ("linked_datasets",)

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("parent", "children")

    @admin.display(description="parent")
    def parent_label(self, obj):
        if obj.parent:
            return obj.parent.get_label()
        return None

    @admin.display(
        description="pref_label",
        ordering=Case(  # allow sorting by label, prioritize English if available
            When(pref_label__en__isnull=False, then="pref_label__en"),
            default="pref_label__fi",
        ),
    )
    def label_en(self, obj):
        return obj.get_label()

    @admin.display(description="Datasets")
    def linked_datasets(self, obj):
        dataset_actors = (
            DatasetActor.objects.filter(organization=obj, person__isnull=True)
            .select_related("dataset")
            .exclude(dataset__isnull=True)
        )
        if not dataset_actors:
            return "-"
        return _format_dataset_list(dataset_actors)


def _format_dataset_list(dataset_actors):
    datasets = {}
    for da in dataset_actors:
        if da.dataset_id not in datasets:
            datasets[da.dataset_id] = {"dataset": da.dataset, "roles": set()}
        datasets[da.dataset_id]["roles"].update(da.roles or [])

    items = []
    for entry in datasets.values():
        dataset = entry["dataset"]
        url = reverse("admin:core_dataset_change", args=[dataset.pk])
        title = dataset.title or {}
        label = (
            title.get("en")
            or title.get("fi")
            or next(iter(title.values()), None)
            or str(dataset.id)
        )
        roles = ", ".join(DatasetActor.RoleChoices(r).label for r in sorted(entry["roles"]))
        items.append(format_html('<li><a href="{}">{}</a> ({})</li>', url, label, roles))
    return format_html("<ul>{}</ul>", format_html_join("", "{}", ((i,) for i in items)))


@admin.register(Actor)
class ActorAdmin(CommonAdmin):
    list_display = (
        "person",
        "organization",
        "linked_dataset",
    )
    search_fields = ("person__name", "person__email", "organization__pref_label__values")
    autocomplete_fields = ("organization",)
    readonly_fields = ("linked_dataset",)

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("datasetactor__dataset")

    @admin.display(description="Dataset")
    def linked_dataset(self, obj):
        try:
            da = obj.datasetactor
        except DatasetActor.DoesNotExist:
            return "-"
        dataset = da.dataset
        if dataset is None:
            return "-"
        url = reverse("admin:core_dataset_change", args=[dataset.pk])
        title = dataset.title or {}
        label = (
            title.get("en")
            or title.get("fi")
            or next(iter(title.values()), None)
            or str(dataset.id)
        )
        roles = ", ".join(DatasetActor.RoleChoices(r).label for r in (da.roles or []))
        return format_html('<a href="{}">{}</a> ({})', url, label, roles)


@admin.register(Person)
class PersonAdmin(CommonAdmin):
    list_display = ("name", "email")
    search_fields = ("name", "email")
    readonly_fields = ("linked_datasets",)

    @admin.display(description="Datasets")
    def linked_datasets(self, obj):
        dataset_actors = (
            DatasetActor.objects.filter(person=obj)
            .select_related("dataset")
            .exclude(dataset__isnull=True)
        )
        if not dataset_actors:
            return "-"
        return _format_dataset_list(dataset_actors)
