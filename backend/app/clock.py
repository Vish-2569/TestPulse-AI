"""The application's own clock.

Scheduling and job selection use the database clock (now()) only, so they never depend on
two clocks agreeing. The app clock is used solely to turn an external absolute time (GitHub's
rate-limit reset epoch) into a duration; tests replace utcnow() to simulate a skewed app clock.
"""

from datetime import UTC, datetime


def utcnow() -> datetime:
    return datetime.now(UTC)
