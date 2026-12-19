# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""The pending-work queue.

A sync does not process everything it finds in one job. It writes the lines it
intends to build into Reput Sync Queue, then drains that queue a chunk at a
time. So a run is always short, an interrupted run loses nothing but the chunk
it was on, and at any moment you can see in one list view what has been synced
and what is still waiting.

This also keeps any single job short enough that it never stands in the way of
a deploy - which is what a backfill over Avanti's 18k order lines would
otherwise do for hours.
"""

import frappe
from frappe.utils import now_datetime

PENDING = "Pending"
DONE = "Done"
FAILED = "Failed"

DOCTYPE = "Reput Sync Queue"

#: Rows per INSERT. Keeps the statement well under max_allowed_packet.
WRITE_CHUNK = 500


def plan(so_items: list[str], source: str) -> int:
	"""Queue these lines as pending work. Returns how many rows were written.

	A line already in the queue is reset to Pending rather than duplicated, so
	planning twice is harmless and a failed line is naturally retried.
	"""
	so_items = [s for s in dict.fromkeys(so_items) if s]
	if not so_items:
		return 0

	now = now_datetime()
	sales_orders = _sales_orders_of(so_items)
	written = 0

	for start in range(0, len(so_items), WRITE_CHUNK):
		batch = so_items[start : start + WRITE_CHUNK]
		values = []
		params: list = []
		for so_item in batch:
			values.append("(%s,%s,%s,%s,%s,0,0,%s,%s,%s,%s,%s,0)")
			params.extend(
				[
					frappe.generate_hash(length=12),
					now,
					now,
					"Administrator",
					"Administrator",
					so_item,
					sales_orders.get(so_item),
					PENDING,
					source,
					now,
				]
			)

		frappe.db.sql(
			f"""
			INSERT INTO `tab{DOCTYPE}`
				(name, creation, modified, modified_by, owner, docstatus, idx,
				 so_item, sales_order, status, source, queued_on, attempts)
			VALUES {",".join(values)}
			ON DUPLICATE KEY UPDATE
				status = VALUES(status),
				source = VALUES(source),
				queued_on = VALUES(queued_on),
				modified = VALUES(modified),
				processed_on = NULL,
				last_error = NULL
			""",
			params,
		)
		written += len(batch)

	frappe.db.commit()
	return written


def _sales_orders_of(so_items: list[str]) -> dict[str, str]:
	out: dict[str, str] = {}
	for start in range(0, len(so_items), WRITE_CHUNK):
		batch = so_items[start : start + WRITE_CHUNK]
		for row in frappe.db.sql(
			"""SELECT name, parent FROM `tabSales Order Item` WHERE name IN %(items)s""",
			{"items": batch},
			as_dict=True,
		):
			out[row.name] = row.parent
	return out


def take(limit: int, only: list[str] | None = None) -> list[str]:
	"""The next chunk of pending lines, oldest first.

	`only` restricts the chunk to a given set. The Sales Order button needs
	that: its lines join the back of a FIFO queue, so behind a backfill the
	button would spend its run on somebody else's work and appear to do
	nothing for the order the user is looking at.
	"""
	if limit < 1:
		return []

	params = {"pending": PENDING, "limit": limit}
	restrict = ""
	if only is not None:
		if not only:
			return []
		restrict = "AND so_item IN %(only)s"
		params["only"] = only

	return frappe.db.sql_list(
		f"""
		SELECT so_item FROM `tab{DOCTYPE}`
		WHERE status = %(pending)s {restrict}
		ORDER BY queued_on ASC, name ASC
		LIMIT %(limit)s
		""",
		params,
	)


def pending_count() -> int:
	return frappe.db.count(DOCTYPE, {"status": PENDING})


def counts() -> dict:
	rows = frappe.db.sql(
		f"SELECT status, COUNT(*) AS n FROM `tab{DOCTYPE}` GROUP BY status", as_dict=True
	)
	out = {PENDING: 0, DONE: 0, FAILED: 0}
	for row in rows:
		out[row.status] = row.n
	return out


def mark_done(so_item: str, outcome: str):
	frappe.db.sql(
		f"""
		UPDATE `tab{DOCTYPE}`
		SET status = %(done)s, outcome = %(outcome)s, processed_on = %(now)s,
			attempts = attempts + 1, last_error = NULL, modified = %(now)s
		WHERE so_item = %(so_item)s
		""",
		{"done": DONE, "outcome": outcome, "now": now_datetime(), "so_item": so_item},
	)


def mark_failed(so_item: str, error: str):
	frappe.db.sql(
		f"""
		UPDATE `tab{DOCTYPE}`
		SET status = %(failed)s, processed_on = %(now)s, attempts = attempts + 1,
			last_error = %(error)s, modified = %(now)s
		WHERE so_item = %(so_item)s
		""",
		{
			"failed": FAILED,
			"now": now_datetime(),
			"error": (error or "")[:500],
			"so_item": so_item,
		},
	)


def requeue_failed() -> int:
	"""Put every failed line back in the queue."""
	count = frappe.db.count(DOCTYPE, {"status": FAILED})
	frappe.db.sql(
		f"UPDATE `tab{DOCTYPE}` SET status = %(pending)s, modified = %(now)s WHERE status = %(failed)s",
		{"pending": PENDING, "failed": FAILED, "now": now_datetime()},
	)
	frappe.db.commit()
	return count


def clear(status: str | None = None) -> int:
	"""Empty the queue, or just the rows in one state."""
	filters = {"status": status} if status else {}
	count = frappe.db.count(DOCTYPE, filters)
	frappe.db.delete(DOCTYPE, filters)
	frappe.db.commit()
	return count
