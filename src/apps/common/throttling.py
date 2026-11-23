from django.conf import settings
from rest_framework.throttling import ScopedRateThrottle, SimpleRateThrottle


class ActionScopedRateThrottle(ScopedRateThrottle):
    """Like ScopedRateThrottle but allows scope to be set per handler method."""

    @property
    def THROTTLE_RATES(self):
        # Get settings dynamically so they are easier to override in tests
        return settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]

    def allow_request(self, request, view):
        # ScopedRateThrottle.allow_request modified to read scope from handler if possible

        handler = getattr(view, request.method.lower(), None)
        if not handler:
            return True  # Invalid method, dispatch handles this

        self.scope = getattr(handler, self.scope_attr, None)  # Try to read scope from handler
        if not self.scope:
            self.scope = getattr(view, self.scope_attr, None)  # Try to read scope from view class

        # If a view does not have a `throttle_scope` always allow the request
        if not self.scope:
            return True

        self.rate = self.get_rate()
        self.num_requests, self.duration = self.parse_rate(self.rate)

        return SimpleRateThrottle.allow_request(self, request, view)
