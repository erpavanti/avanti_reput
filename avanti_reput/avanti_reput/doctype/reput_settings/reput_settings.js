// Copyright (c) 2026, Auriga IT and contributors
// For license information, please see license.txt

frappe.ui.form.on("Reput Settings", {
	refresh(frm) {
		frm.add_custom_button(__("Sync Now"), () => run(frm, "enqueue_sync"));

		if (frappe.user.has_role("System Manager")) {
			frm.add_custom_button(__("Full Rebuild"), () => {
				frappe.confirm(
					__("Rebuild every in-scope record from scratch? On live volumes this takes a while and runs on the long queue."),
					() => run(frm, "enqueue_full_rebuild")
				);
			});
		}

		frm.add_custom_button(__("Run Self Check"), () => self_check(frm), __("Tools"));
		frm.add_custom_button(__("Diagnostics"), () => diagnostics(frm), __("Tools"));
		if (frappe.user.has_role("System Manager")) {
			frm.add_custom_button(__("Repair Doctypes"), () => tool(frm, "repair_doctypes"), __("Tools"));
		}
		frm.add_custom_button(__("Continue Sync"), () => tool(frm, "continue_sync"), __("Tools"));
		frm.add_custom_button(__("Requeue Failed"), () => tool(frm, "requeue_failed"), __("Tools"));
		frm.add_custom_button(__("Sync Queue"), () => frappe.set_route("List", "Reput Sync Queue"), __("View"));

		show_queue_progress(frm);

		if (frm.doc.sync_running_since) {
			frm.add_custom_button(__("Clear Stuck Sync"), () => clear_stuck(frm), __("Tools"));
			frm.dashboard.set_headline_safe(
				__("A sync has been running since {0}. While this is set, the APIs serve nothing newer than that moment. If no sync is really running, use Tools &gt; Clear Stuck Sync.", [
					frappe.datetime.str_to_user(frm.doc.sync_running_since),
				])
			);
		}

		frm.add_custom_button(__("Sync Log"), () => frappe.set_route("List", "Reput Sync Log"), __("View"));
		frm.add_custom_button(__("API Log"), () => frappe.set_route("List", "Reput API Log"), __("View"));
		frm.add_custom_button(__("Order Register"), () => frappe.set_route("List", "Reput Order Register"), __("View"));
		frm.add_custom_button(__("Style Data"), () => frappe.set_route("List", "Reput Style Data"), __("View"));

		if (!frm.doc.enabled) {
			frm.dashboard.set_headline_safe(
				`<span class="text-muted">${__("The RePut integration is off. The scheduled sync does nothing and both APIs answer 503 DISABLED.")}</span>`
			);
		}
	},

	sync_now(frm) {
		run(frm, "enqueue_sync");
	},

	full_rebuild(frm) {
		run(frm, "enqueue_full_rebuild");
	},
});

function run(frm, method) {
	frappe.call({
		method: `avanti_reput.avanti_reput.doctype.reput_settings.reput_settings.${method}`,
		freeze: true,
		freeze_message: __("Queueing..."),
		callback(r) {
			if (r.message) frappe.msgprint(r.message);
		},
	});
}

// The site has no bench shell on Frappe Cloud, so this runs the same unit
// tests `bench run-tests --app avanti_reput` would run, from the form.
function self_check(frm) {
	frappe.call({
		method: "avanti_reput.selfcheck.run_self_check",
		freeze: true,
		freeze_message: __("Running the self check..."),
		callback(r) {
			const res = r.message;
			if (!res) return;

			const rows = [...res.failures, ...res.errors]
				.map(
					(f) => `<tr>
						<td style="white-space:nowrap"><code>${frappe.utils.escape_html(f.test)}</code></td>
						<td>${frappe.utils.escape_html(f.message)}</td>
					</tr>`
				)
				.join("");

			const summary = res.ok
				? `<div class="alert alert-success">${__("All {0} checks passed", [res.total])} &middot; ${res.duration_ms} ms</div>`
				: `<div class="alert alert-danger">${__("{0} of {1} checks failed", [res.failed, res.total])} &middot; ${res.duration_ms} ms</div>`;

			const table = rows
				? `<table class="table table-bordered table-sm">
						<thead><tr><th>${__("Test")}</th><th>${__("Message")}</th></tr></thead>
						<tbody>${rows}</tbody>
					</table>`
				: "";

			new frappe.ui.Dialog({
				title: __("Self Check"),
				size: "large",
				fields: [{ fieldtype: "HTML", fieldname: "result", options: summary + table }],
			}).show();
		},
	});
}

function clear_stuck(frm) {
	frappe.confirm(
		__("Release the sync lock? Only do this when no sync is actually running."),
		() => {
			frappe.call({
				method: "avanti_reput.avanti_reput.doctype.reput_settings.reput_settings.clear_stuck_sync",
				freeze: true,
				callback(r) {
					if (r.message) frappe.msgprint(r.message);
					frm.reload_doc();
				},
			});
		}
	);
}

// What is synced and what is still pending, on the form itself.
function show_queue_progress(frm) {
	if (!frm.doc.enabled) return;
	frappe.call({
		method: "avanti_reput.avanti_reput.doctype.reput_settings.reput_settings.queue_status",
		callback(r) {
			const q = r.message;
			if (!q || !q.total) return;

			const bits = [
				`${__("Synced")}: <b>${q.done}</b>`,
				`${__("Pending")}: <b>${q.pending}</b>`,
			];
			if (q.failed) bits.push(`${__("Failed")}: <b>${q.failed}</b>`);

			frm.dashboard.add_progress(__("Sync Queue"), [
				{
					title: `${q.percent}%`,
					width: `${q.percent}%`,
					progress_class: q.failed ? "progress-bar-warning" : "progress-bar-success",
				},
			]);
			frm.dashboard.set_headline_safe(
				`${bits.join(" &nbsp;·&nbsp; ")} &nbsp;·&nbsp; ${__("of")} ${q.total}`
			);
		},
	});
}

function tool(frm, method) {
	frappe.call({
		method: `avanti_reput.avanti_reput.doctype.reput_settings.reput_settings.${method}`,
		freeze: true,
		callback(r) {
			if (r.message) frappe.msgprint(r.message);
			frm.reload_doc();
		},
	});
}

function diagnostics(frm) {
	// What the endpoints will actually serve, and which build decided it.
	// An empty page from the APIs looks the same whether there is genuinely
	// nothing new or the high-water mark is broken; this tells them apart.
	frappe.call({
		method: "avanti_reput.api.health.status",
		freeze: true,
		freeze_message: __("Checking..."),
		callback(r) {
			if (!r.message) return;
			const h = r.message.high_water_mark || {};
			const warning = h.looks_sane
				? ""
				: `<p style="color: var(--red-600)"><b>${__("The high-water mark is not close to now, so both APIs will return nothing.")}</b></p>`;
			frappe.msgprint({
				title: __("RePut Diagnostics"),
				wide: true,
				message: warning + `<pre style="white-space: pre-wrap">${frappe.utils.escape_html(
					JSON.stringify(r.message, null, 2)
				)}</pre>`,
			});
		},
	});
}
