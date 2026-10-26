import secrets
from dataclasses import dataclass
from typing import Self

from django.conf import settings
from rest_framework.views import Request, Response


@dataclass
class DownloadSession:
    """Simple custom session stored in a session cookie, persists when browser is closed.

    Used for identifying shares that were generated during this browser session without logging in.
    Shares generated for authenticated users are identified by user id.

    In Metax, built in Django sessions are used for admin login and their
    lifecycle does not match SSO authentication, so they weren't a good fit for this.
    """

    id: str

    @classmethod
    def generate_id(cls) -> str:
        """Generate urlsafe token that can be used in cookies."""
        return secrets.token_urlsafe(32)

    @classmethod
    def get_or_create_for_request(cls, request: Request) -> tuple[Self, bool]:
        """Get session ids from cookie or create new."""

        try:
            session_id = request.COOKIES[settings.DOWNLOAD_METAX_SESSION_COOKIE]
            created = False
        except Exception:
            session_id = cls.generate_id()
            created = True
        return cls(id=session_id), created

    def add_to_response(self, response: Response):
        """Add download session id to response cookie."""
        response.set_cookie(
            key=settings.DOWNLOAD_METAX_SESSION_COOKIE,
            value=self.id,
            max_age=6 * 30 * 24 * 60 * 60,  # ~6 months
            httponly=True,
            secure=True,
            samesite="Lax",
            domain=settings.CSRF_COOKIE_DOMAIN,
        )
