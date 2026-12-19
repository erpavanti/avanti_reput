// Copyright (c) 2026, Auriga IT and contributors
// For license information, please see license.txt

frappe.ui.form.on("Reput API Log", {
	refresh(frm) {
		if (frm.doc.response_file || frm.doc.response_body) {
			frm.add_custom_button(__("View Response"), () => view_response(frm));
		}
		if (frm.doc.request_id) {
			frm.add_custom_button(__("Share Log"), () => {
				frappe.set_route("List", "Reput Share Log", { request_id: frm.doc.request_id });
			});
		}
	},
});

function view_response(frm) {
	frappe.call({
		method: "avanti_reput.avanti_reput.doctype.reput_api_log.reput_api_log.get_response_body",
		args: { request_id: frm.doc.request_id },
		freeze: true,
		callback(r) {
			if (!r.message) return;
			const d = new frappe.ui.Dialog({
				title: __("Response sent to RePut"),
				size: "extra-large",
				fields: [
					{
						fieldtype: "HTML",
						fieldname: "body",
						options: `<div class="text-muted small" style="margin-bottom:8px">
								sha256 ${frappe.utils.escape_html(r.message.response_hash || "")}
							</div>
							<pre style="max-height:60vh;overflow:auto">${frappe.utils.escape_html(r.message.body)}</pre>`,
					},
				],
			});
			d.show();
		},
	});
}
