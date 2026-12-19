## Avanti RePut

Data API between Avanti Overseas (ERPNext v15) and RePut, the carbon-footprint
platform.

RePut never reads live ERPNext tables. A scheduled job copies the required data
into this app's own register tables, and two whitelisted endpoints serve data
only from those tables:

| Endpoint | Method | What it returns |
|---|---|---|
| `avanti_reput.api.v1.get_changed_orders` | GET | Sales Order lines (by AVT code) created, changed or cancelled since a timestamp |
| `avanti_reput.api.v1.get_changed_style_details` | POST | Full style / production / material detail, either "changed since" or looked up by AVT code |

Both are timestamp-based "changed since" pulls with keyset cursor paging.

**This app never writes to ERPNext.** It reads Sales Order, Item, BOM, Work
Order, Job Card, Stock Entry, Purchase Receipt, Delivery Note and Address, and
writes only to its own doctypes.

The whole feature is off until `Reput Settings.enabled` is ticked. The daily
sync additionally needs `sync_enabled`, and runs at `Reput Settings.sync_time`.

#### Self check

Frappe Cloud gives no bench shell, so `bench run-tests --app avanti_reput` is
not available on Avanti's sites. **Reput Settings → Tools → Run Self Check**
runs the same unit tests from the form and reports what passed. It refuses to
run while a sync is in progress.

See `docs/RePut_API_Document.md` for the API contract given to RePut.

#### License

MIT
