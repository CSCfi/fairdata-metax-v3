from enum import Enum


class Event(Enum):
    SUBMITTED = "application.event/submitted"
    APPROVED = "application.event/approved"
    REJECTED = "application.event/rejected"
    RETURNED = "application.event/returned"
    CLOSED = "application.event/closed"
    REVOKED = "application.state/revoked"
