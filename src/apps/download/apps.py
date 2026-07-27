from django.apps import AppConfig


class DownloadConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.download"

    def ready(self):
        from apps.download import signals

