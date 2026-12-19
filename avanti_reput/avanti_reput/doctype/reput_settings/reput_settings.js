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
