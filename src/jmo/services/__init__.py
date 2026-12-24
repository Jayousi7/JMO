"""Qt-free services over SQLite, plus the time helpers they share.

A "zone" here is a tzinfo, or None for the operating system's local time.
"""

from collections.abc import Callable
from datetime import UTC, datetime, tzinfo
from zoneinfo import ZoneInfo

Clock = Callable[[], datetime]


def local_zone(now: datetime) -> tzinfo | None:
    """The zone behind a clock reading.

    `datetime.now().astimezone()` only carries today's fixed offset, which would be wrong across
    a DST change, so an offset that agrees with the system clock means "system local time".
    """
    if isinstance(now.tzinfo, ZoneInfo) or now.astimezone().utcoffset() != now.utcoffset():
        return now.tzinfo
    return None


def to_local(instant: datetime, zone: tzinfo | None) -> datetime:
    return instant.astimezone(zone)


def from_wall(wall: datetime, zone: tzinfo | None) -> datetime:
    """The UTC instant of a naive wall time.

    A time skipped by DST moves later by the gap (02:30 rings at 03:30); a repeated time means
    its first pass.
    """
    try:
        aware = wall.replace(tzinfo=zone, fold=0) if zone else wall.replace(fold=0)
        return aware.astimezone(UTC)
    except (OverflowError, OSError):
        raise ValueError(f"The date {wall:%Y-%m-%d} is out of range.") from None


def dump(instant: datetime) -> str:
    """Fixed-width UTC text, so string order is time order."""
    return instant.astimezone(UTC).isoformat(timespec="microseconds")


def load(text: str | None, zone: tzinfo | None) -> datetime | None:
    return to_local(datetime.fromisoformat(text), zone) if text else None
