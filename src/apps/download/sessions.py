import json
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Self

from django.conf import settings
from django.core import signing
from django.utils import timezone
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


@dataclass
class PowSession:
    """Session for storing data related to proof-of-work challenges.

    Stored in a signed cookie and expires when the browser is closed.
    Not meant for security critical uses.
    """

    id: str  # Id that proof of work challenges are associated with
    timestamp: datetime  # When session was created

    @classmethod
    def generate_id(cls) -> str:
        """Generate urlsafe token that can be used in cookies."""
        return secrets.token_urlsafe(16)

    @classmethod
    def get_or_create_for_request(cls, request: Request) -> tuple[Self, bool]:
        """Get session ids from cookie or create new."""

        session: Self
        try:
            cookie = request.COOKIES[settings.DOWNLOAD_POW_SESSION_COOKIE]
            value = signing.loads(
                cookie,
                salt="pow-session",
                max_age=timedelta(hours=24),
            )
            loaded = json.loads(value)
            session = cls(
                id=loaded["id"],
                timestamp=datetime.fromtimestamp(loaded["ts"], tz=UTC),
            )
            created = False
        except Exception:
            created = True
            session = cls(
                id=cls.generate_id(),
                timestamp=timezone.now(),
            )
        return (session, created)

    def add_to_response(self, response: Response):
        """Add session data to response cookie."""
        data = json.dumps(
            {
                "id": self.id,
                "ts": self.timestamp.timestamp(),
            }
        )
        signed = signing.dumps(data, salt="pow-session")
        response.set_cookie(
            key=settings.DOWNLOAD_POW_SESSION_COOKIE,
            value=signed,
            max_age=None,  # Expires when browser is closed
            httponly=True,
            secure=True,
            samesite="Lax",
            domain=settings.CSRF_COOKIE_DOMAIN,  # Also available for Etsin
        )


class PowSessionMiddleware:
    """Middleware that adds a PowSession to each request."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.pow_session, created = PowSession.get_or_create_for_request(request)
        response = self.get_response(request)
        if created:
            request.pow_session.add_to_response(response)
        return response
