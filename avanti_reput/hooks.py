app_name = "avanti_reput"
app_title = "Avanti Reput"
app_publisher = "Auriga IT"
app_description = "Avanti <-> RePut carbon-footprint data API"
app_email = "ronak@aurigait.com"
app_license = "mit"

required_apps = ["erpnext"]

# ---------------------------------------------------------------------------
# Client scripts
# ---------------------------------------------------------------------------
# A client script only. This app never adds a field to, or otherwise modifies,
# the Sales Order doctype (plan.md section 3: read-only towards ERPNext).
doctype_js = {"Sales Order": "public/js/sales_order.js"}

# ---------------------------------------------------------------------------
# Request logging
# ---------------------------------------------------------------------------
# plan.md section 4.4: every call is logged, including the ones Frappe rejects
# before the endpoint runs (a malformed token, a rate-limit refusal). The
# endpoint logs the rest itself and sets a flag this hook checks, so no call is
# logged twice.
after_request = ["avanti_reput.api.logging.log_rejected_call"]

# ---------------------------------------------------------------------------
# Scheduler
# ---------------------------------------------------------------------------
# The tick runs every 15 minutes and does nothing at all unless
# Reput Settings.enabled and Reput Settings.sync_enabled are both on. It starts
# the daily sync at Reput Settings.sync_time, and only once per day.
#
# The schedule lives in Settings, not here, so Avanti can move the sync without
# a deploy.
scheduler_events = {
	"cron": {
		"*/15 * * * *": [
			"avanti_reput.sync.scheduler.tick",
		],
		# Deletes expired API logs, share logs and stored response files.
		"40 3 * * 0": [
			"avanti_reput.sync.retention.purge_expired_logs",
		],
	}
}

# ---------------------------------------------------------------------------
# Install
# ---------------------------------------------------------------------------
after_install = "avanti_reput.install.after_install"

fixtures = [
	{
		"dt": "Role",
		"filters": [["name", "in", ["Reput API", "Reput Integration Manager"]]],
	}
]
