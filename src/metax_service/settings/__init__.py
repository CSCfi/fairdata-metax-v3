"""
This is a django-split-settings main file.
For more information read this:
https://github.com/sobolevn/django-split-settings
To change settings file:
`DJANGO_ENV=production python manage.py runserver`
"""

from os import environ

import environs
from split_settings.tools import include, optional

environs.env.read_env()
# Managing environment via DJANGO_ENV variable:
environ.setdefault("DJANGO_ENV", "development")
ENV = environ["DJANGO_ENV"]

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
    f"environments/{ENV}.py",
    optional("local.py"),  # Local settings, not committed to git
]
# Include settings:
include(*base_settings)

