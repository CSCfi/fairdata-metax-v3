import json
import logging

from django.contrib import admin
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models
from django.utils.encoding import force_str
from django.utils.functional import Promise
from simple_history.admin import SimpleHistoryAdmin

logger = logging.getLogger(__name__)


class LogEntryJSONEncoder(DjangoJSONEncoder):
    """JSON encoder for values in admin log."""

    def default(self, o):
        if isinstance(o, models.Model):
            return f"{o!r}, pk={o.pk}"  # Example: '<Group: restricted_data_access>, pk=62'
        if isinstance(o, Promise):
            return force_str(o)
        elif isinstance(o, models.QuerySet):
            return tuple(o)
        elif isinstance(o, str):  # ErrorDetail is a subclass of str
            return str(o)
        return super().default(o)


def convert_entry_value(value):
    """Make value JSON compatible for inclusion in LogEntry message."""
    try:
        return json.loads(json.dumps(value, cls=LogEntryJSONEncoder))
    except Exception:
        logger.warning(f"Object of type {type(value)} is not JSON serializable, converting to str")
        return str(value)


class SystemCreatorBaseAdmin(admin.ModelAdmin):
    def save_model(self, request, obj, form, change):
        obj.system_creator = request.user
        super().save_model(request, obj, form, change)


def get_changed_values(form) -> list[dict]:
    changes = []
    for field in form.changed_data:
        changes.append(
            {
                "field": field,
                "old": convert_entry_value(form.initial.get(field)),
                "new": convert_entry_value(form.cleaned_data.get(field)),
            }
        )
    return changes


def construct_inline_change_message(formset) -> dict:
    """Constructs changes for inline admin formset.

    Assumes models have "id" as the primary key field.
    """
    changes = {}
    added = []
    changed = []
    deleted = []
    added_forms = []
    changed_forms = []
    deleted_forms = []
    changed_objects = [instance for instance, _data in formset.changed_objects]
    for form in formset.forms:
        if form.instance in formset.new_objects:
            added_forms.append(form)
        elif form.instance in changed_objects:
            changed_forms.append(form)
        elif form.instance in formset.deleted_objects:
            deleted_forms.append(form)

    for form in added_forms:
        added_data = {key: convert_entry_value(value) for key, value in form.cleaned_data.items()}
        added_data["id"] = str(form.instance.id)
        added_data.pop("DELETE", None)  # omit deletion flag
        added.append(added_data)

    for form in changed_forms:
        changed_data = {
            "id": str(form.instance.id),
            "changed_values": get_changed_values(form),
        }
        changed.append(changed_data)

    for form in deleted_forms:
        deleted_data = {key: convert_entry_value(value) for key, value in form.initial.items()}
        deleted_data["id"] = str(form.cleaned_data.get("id").id)
        deleted.append(deleted_data)

    if added:
        changes["added"] = added
    if changed:
        changes["changed"] = changed
    if deleted:
        changes["deleted"] = deleted

    return changes


def construct_changed_values_message(form, formsets: list) -> dict | None:
    changes = []
    if form.changed_data:
        changes = get_changed_values(form)

    if formsets:
        for formset in formsets:
            field = formset.fk.remote_field.get_accessor_name()  # reverse relation field name
            field_changes = construct_inline_change_message(formset)
            if field_changes:
                changes.append({"field": field, **field_changes})

    if changes:
        return {"changed_values": changes}
    return None


class AdminLogChangesMixin(admin.ModelAdmin):
    def construct_change_message(self, request, form, formsets, add):
        messages = super().construct_change_message(request, form, formsets, add)
        if changes_msg := construct_changed_values_message(form, formsets):
            messages.append(changes_msg)
        return messages


class CommonAdmin(AdminLogChangesMixin, admin.ModelAdmin):
    def __init__(self, model, admin_site):
        # Add help text to indicate what fields are used in the search
        if self.search_fields and not self.search_help_text:
            self.search_help_text = f"Searched fields: {', '.join(self.search_fields)}"
        super().__init__(model, admin_site)


class AbstractBaseModelAdmin(SystemCreatorBaseAdmin, SimpleHistoryAdmin, CommonAdmin):
    list_filter = ("created", "modified")
    exclude = ("removed",)
