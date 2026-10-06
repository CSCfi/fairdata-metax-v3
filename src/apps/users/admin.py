from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.utils.translation import gettext as _

from apps.users.forms import OptionalPasswordUserCreationForm
from apps.users.models import AdminOrganization, MetaxUser


class MetaxUserAdmin(BaseUserAdmin):
    add_form = OptionalPasswordUserCreationForm

    def get_fieldsets(self, request, obj=None):
        # Superuser can overwrite password and see personal data
        is_superuser = request.user.is_superuser

        basic_fields = ("username",)
        if is_superuser:
            if obj is None:
                basic_fields = ("username", "password1", "password2")
            else:
                basic_fields = ("username", "password")

        fieldsets = [
            (None, {"fields": basic_fields}),
            (
                "Fairdata",
                {
                    "fields": (
                        "fairdata_username",
                        "csc_projects",
                        "synced",
                        "organization",
                        "admin_organizations",
                    )
                },
            ),
        ]

        if is_superuser:
            # Personal fields from BaseUserAdmin
            fieldsets.append(
                (_("Personal info"), {"fields": ("first_name", "last_name", "email")})
            )

        # Remaining fields from BaseUserAdmin
        fieldsets.extend(
            [
                (
                    _("Permissions"),
                    {
                        "fields": (
                            "is_active",
                            "is_staff",
                            "is_superuser",
                            "groups",
                            "user_permissions",
                        ),
                    },
                ),
                (_("Important dates"), {"fields": ("last_login", "date_joined")}),
            ]
        )
        return fieldsets


admin.site.register(MetaxUser, MetaxUserAdmin)


class AdminOrganizationAdmin(admin.ModelAdmin):
    fields = [
        "id",
        "pref_label",
        "other_identifier",
        "url",
        "allow_manual_rems_approval",
        "manual_approval_rems_datasets",
        "dac_email",
    ]
    readonly_fields = ["manual_approval_rems_datasets"]
    list_display = ["id", "pref_label", "allow_manual_rems_approval"]

    def get_readonly_fields(self, request, obj: AdminOrganization):
        fields = [*super().get_readonly_fields(request, obj)]
        if obj.count_manual_rems_approval_datasets() > 0 and obj.allow_manual_rems_approval:
            fields.append("allow_manual_rems_approval")

        return fields

    def manual_approval_rems_datasets(self, obj: AdminOrganization):
        return obj.count_manual_rems_approval_datasets()


admin.site.register(AdminOrganization, AdminOrganizationAdmin)
