# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""Canonical JSON and the data hash (plan.md sections 5.3, 4.2, 4.3).

`updated_at` is the only thing that drives either API, and it moves only when
the data hash changes. So the hash has to be stable: the same data must give
the same hash whatever order the builder happened to produce it in, and fields
that move on their own - the build timestamp, the sharing bookkeeping - must
not be part of it, or every nightly build would look like a change.
"""

import hashlib
import json

#: Excluded from the hash: these move without the data changing.
VOLATILE_KEYS = frozenset(
	{
		"data_as_of",
		"stale",
		"updated_at",
		"record_id",
		"request_id",
		"change_type",
		"first_shared_on",
		"last_shared_on",
		"last_shared_updated_at",
		"share_count",
		"share_state",
	}
)


def strip_volatile(value):
	"""A copy of `value` with every volatile key removed, at any depth."""
	if isinstance(value, dict):
		return {k: strip_volatile(v) for k, v in value.items() if k not in VOLATILE_KEYS}
	if isinstance(value, (list, tuple)):
		return [strip_volatile(v) for v in value]
	return value


def canonical_json(payload) -> str:
	"""Sorted-key, separator-stable JSON. The one input to the hash."""
	return json.dumps(
		strip_volatile(payload),
		sort_keys=True,
		separators=(",", ":"),
		ensure_ascii=False,
		default=str,
	)


def data_hash(payload) -> str:
	return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def response_hash(body: str) -> str:
	"""sha256 of a response body exactly as it was sent."""
	return hashlib.sha256(body.encode("utf-8")).hexdigest()
