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

#### Chunked, resumable syncing

A run never processes everything it finds. It plans the work into
**Reput Sync Queue**, then drains that queue `chunk_size` lines at a time
inside a `max_run_minutes` budget, and stops. The scheduler picks the rest up
on its next tick, or press **Continue Sync**.

So no job runs for hours and blocks a Frappe Cloud deploy, an interrupted run
loses only the chunk it was on, and the Sync Queue list view shows exactly
what is done and what is pending. `last_successful_sync` only moves once the
queue is empty, so a half-finished cycle never skips a change.

#### The API user

Create `reput.api@avantioverseas.com` as a **System User** and give it the
`Reput API` role and nothing else. Keep it out of the desk by never setting a
password: it authenticates with an API key and secret.

Do not turn off `desk_access` on the role to achieve that. Frappe's
`Role.on_update` turns every holder of a role into a Website User as soon as
`desk_access` is 0, which is the opposite of what plan.md section 7 asks for.

#### Self check

Frappe Cloud gives no bench shell, so `bench run-tests --app avanti_reput` is
not available on Avanti's sites. **Reput Settings → Tools → Run Self Check**
runs the same unit tests from the form and reports what passed. It refuses to
run while a sync is in progress.

See `docs/RePut_API_Document.md` for the API contract given to RePut.

#### License

MIT
