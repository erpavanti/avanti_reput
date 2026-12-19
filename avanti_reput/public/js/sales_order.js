// Copyright (c) 2026, Auriga IT and contributors
// For license information, please see license.txt
//
// A "Sync to RePut" button on the Sales Order form, shown only when the order
// is submitted, is not yet 100% delivered, and has not been picked up for
// RePut yet.
//
// This is a client script attached through hooks.doctype_js. It adds no field
// to Sales Order and changes nothing on it.

frappe.ui.form.on("Sales Order", {
	refresh(frm) {
		if (frm.is_new() || frm.doc.docstatus !== 1) return;
		if (flt(frm.doc.per_delivered) >= 100) return;

		frappe.call({
			method: "avanti_reput.api.manual.get_sales_order_sync_state",
			args: { sales_order: frm.doc.name },
			callback(r) {
				const state = r.message;
				if (!state || !state.enabled || !state.can_sync) return;
				if (state.in_register) return; // already picked up
				if (!state.in_scope) return; // dated before the RePut cut-off

				frm.add_custom_button(__("Sync to RePut"), () => {
					frappe.call({
						method: "avanti_reput.api.manual.sync_sales_order",
						args: { sales_order: frm.doc.name },
						freeze: true,
						freeze_message: __("Queueing for RePut..."),
						callback(res) {
							if (res.message) {
								frappe.show_alert({ message: res.message, indicator: "green" }, 7);
							}
						},
					});
				}).addClass("btn-primary");
			},
		});
	},
});
