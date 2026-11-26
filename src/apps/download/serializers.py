from rest_framework import serializers

# Relative path. No leading slash allowed, and no trailing slash needed for directory.
scope_regex = r"^([^/][^\x00]+)*$"


class ScopeField(serializers.RegexField):
    default_error_messages = {
        "invalid": "Expected scope to be in format 'path/subdir' or 'path/subdir/file'."
    }

    def __init__(self, *args, **kwargs):
        kwargs["trim_whitespace"] = False
        super().__init__(scope_regex, *args, **kwargs)

    class Meta:
        swagger_schema_fields = {"example": "path/file.txt"}


class AuthorizationBodySerializer(serializers.Serializer):
    dataset_id = serializers.UUIDField()
    scope = ScopeField(
        default="", allow_blank=True, help_text="Path to download. Can be directory or file."
    )
    challenge = serializers.DictField(default=None, allow_null=True)


class AuthorizationResponseSerializer(serializers.Serializer):
    dataset_id = serializers.UUIDField()
    scope = serializers.CharField(allow_null=True, allow_blank=True)
    access_id = serializers.CharField()
    access_token = serializers.CharField()
    expires = serializers.DateTimeField()

    sitemap_url = serializers.CharField()
    resourcelist_url = serializers.CharField()
    changelist_url = serializers.CharField()
    preview_url = serializers.CharField()
    metadata_url = serializers.CharField()

    # Fields useful for end-users
    download_url = serializers.CharField()
    curl = serializers.CharField()
    wget = serializers.CharField()
    rclone_ls = serializers.CharField()
    rclone_copy = serializers.CharField()
    rclone_mount = serializers.CharField()
    windows_mount_en = serializers.CharField()
    windows_mount_fi = serializers.CharField()
    windows_mount_sv = serializers.CharField()
    macos_mount_en = serializers.CharField()
    macos_mount_fi = serializers.CharField()
    macos_mount_sv = serializers.CharField()
    linux_mount_en = serializers.CharField()
    linux_mount_fi = serializers.CharField()
    linux_mount_sv = serializers.CharField()
