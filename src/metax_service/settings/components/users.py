import secrets
import string

from environs import env

alphabet = string.ascii_letters + string.digits
default_password = "".join(secrets.choice(alphabet) for i in range(20))

METAX_SUPERUSER = {
    "username": env.str("METAX_USER_USERNAME", default="metax"),
    "email": env.str("METAX_USER_EMAIL", default="it-support@csc.fi"),
    "password": env.str("METAX_USER_PASSWORD", default=default_password),
}

SIMPLE_JWT = {
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
}
