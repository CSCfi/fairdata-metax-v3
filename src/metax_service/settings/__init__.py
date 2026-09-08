"""
This is a django-split-settings main file.
For more information read this:
https://github.com/sobolevn/django-split-settings
To change settings file:
`DJANGO_ENV=production python manage.py runserver`
"""

from environs import env
from split_settings.tools import include, optional

# Read .env to global env object. Does not mutate environment variables.
env.read_env()

# Managing environment via DJANGO_ENV variable:
ENV = env.str("DJANGO_ENV", "development")

base_settings = [
    "components/base.py",
    "components/logging.py",
    "components/refdata.py",
    "components/actors.py",
    "components/users.py",
    "components/cache.py",
    "components/tasks.py",
    "components/rems.py",
    "components/download.py",
    "components/ldap.py",
    "components/ror.py",
    f"environments/{ENV}.py",
    optional("local.py"),  # Local settings, not committed to git
]
# Include settings:
include(*base_settings)
