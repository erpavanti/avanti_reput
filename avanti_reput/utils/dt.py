# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""ISO 8601 in and out, in the site's timezone (plan.md section 14).

Frappe stores naive datetimes in the system timezone. RePut sends and receives
offset-aware ISO 8601, e.g. `2026-12-18T02:30:00.000000+05:30`, so every value
crossing the API boundary goes through here.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

from frappe.utils import get_datetime, get_system_timezone

EPOCH = datetime(1970, 1, 1, 0, 0, 0)


def site_tz() -> ZoneInfo:
	return ZoneInfo(get_system_timezone())


def to_iso(value) -> str | None:
	"""A stored datetime as offset-aware ISO 8601."""
	if not value:
		return None
	dt = get_datetime(value)
	if dt.tzinfo is None:
		dt = dt.replace(tzinfo=site_tz())
	return dt.isoformat()


def from_iso(value) -> datetime:
	"""An ISO 8601 string from RePut as a naive datetime in site time.

	Raises ValueError on anything we cannot read, so the caller can answer
	400 INVALID_PARAMS.
	"""
	if isinstance(value, datetime):
		dt = value
	else:
		text = str(value).strip()
		if text.endswith("Z"):
			text = text[:-1] + "+00:00"
		dt = datetime.fromisoformat(text)

	if dt.tzinfo is not None:
		dt = dt.astimezone(site_tz()).replace(tzinfo=None)
	return dt
