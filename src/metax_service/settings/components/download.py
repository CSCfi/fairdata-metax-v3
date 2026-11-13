from django.conf import settings

from metax_service.settings.components.base import env

DOWNLOAD_ENABLED = env.bool("DOWNLOAD_ENABLED", False)
DOWNLOAD_HOST = env.str("DOWNLOAD_HOST", "")
DOWNLOAD_SECRET = env.str("DOWNLOAD_SECRET", "define-me")

DOWNLOAD_METAX_SESSION_COOKIE = "dl_session"

DOWNLOAD_ALTCHA_HMAC_SECRET = env.str("DOWNLOAD_ALTCHA_HMAC_SECRET", settings.SECRET_KEY)
DOWNLOAD_ALTCHA_CHALLENGE_COST = env.int("DOWNLOAD_ALTCHA_CHALLENGE_COST", 2500)
