import logging

from apps.common.throttling import ActionScopedRateThrottle
from apps.download.sessions import PowSession

logger = logging.getLogger(__name__)


class PowSessionRateThrottle(ActionScopedRateThrottle):
    """Rate throttle using POW session as identifier for unauthenticated users."""

    def get_ident(self, request):
        try:
            pow_session: PowSession = request.pow_session
        except Exception as exc:
            logger.error(f"Error getting pow session, is the middleware installed? {exc!s})")
            raise

        return pow_session.id

    def wait(self):
        wait = super().wait()
        if wait is None:
            return wait

        # Add some extra wait when user is blocked
        return wait + self.duration / self.num_requests
