"""
This is a django-split-settings main file.
For more information read this:
https://github.com/sobolevn/django-split-settings
To change settings file:
`DJANGO_ENV=production python manage.py runserver`
"""

from os import environ

from environs import env
from split_settings.tools import include, optional

if environ.get("PYTEST_VERSION"):
    # Enable ENABLE_DRF_TOKEN_AUTH so "rest_framework.authtoken" is
    # always in INSTALLED_APPS when running tests. Doing this dynamically
    # in the test code would be preferable but fails with some errors.
    environ["ENABLE_DRF_TOKEN_AUTH"] = "true"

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
