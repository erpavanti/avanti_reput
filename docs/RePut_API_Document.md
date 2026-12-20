# Avanti → RePut Data API

**v1.0** · 20 December 2026 · Avanti Overseas Pvt Ltd · prepared by Auriga IT

Two read-only endpoints. You call them on your own schedule; we never push.
Each one answers a single question: **what has changed since the timestamp I
gave you last time?**

---

## 1. Connect

| Setting | Value |
|---|---|
| Base URL | `https://<avanti-site>/api/method/avanti_reput.api.v1.` |
| Auth header | `Authorization: token <api_key>:<api_secret>` |
| Transport | HTTPS only |
| Rate limit | 120 calls / minute |

Avanti will send you the key and secret over a secure channel.

Every response carries a `request_id`. We keep every call and the exact bytes
of its response for two years, so quote one to us and we can show you precisely
what you were sent.

**The unit of data is AVT code + Sales Order line.** The same style is ordered
many times, and your data points are per PO, so a record is identified by
`avt_code` *and* `sales_order` / `so_item_id`. **Always upsert on `record_id`.**

**`avt_code` is a style code, not a variant code.** One AVT code covers every
colour and size of that style, so many records share one - `WA05` alone spans
35 Avanti item codes. `item_code` is always sent beside it if you need the
variant. Where a style has no AVT code on file - roughly one in ten - we send
the Avanti item code in its place rather than nothing, so the key is never
empty.

---

## 2. The two endpoints

| Endpoint | Method | Returns |
|---|---|---|
| `get_changed_orders` | GET | Order lines: buyer, PO, style, quantity |
| `get_changed_style_details` | POST | Everything else: materials, process, production, suppliers, dispatch |

They move independently. A change in production moves only the style record; a
change in order quantity moves both. **Keep one saved timestamp per endpoint.**

---

## 3. How "changed since" works

1. **First call** — send no `since`. You get everything, paged.
2. **Page** — while `has_more` is `true`, call again with
   `cursor=<next_cursor>` and nothing else. The cursor is opaque; don't parse it.
3. **Save `next_since`** — the last page carries it. Send it as `since` next time.

> Use the `next_since` we give you, never your own clock. Ours deliberately
> trails real time so that nothing in flight is missed.

**`count: 0` is a normal answer.** With `has_more: false` it means nothing has
changed since your `since` - not that something is wrong. Save `next_since` and
come back at your next scheduled run. On a quiet day every call looks like this.

Paging is keyset-based on `(updated_at, name)`, so rows sharing a timestamp are
never skipped or repeated. Calls are idempotent — repeating one changes nothing.
If your side fails mid-pull, call again with your last saved `since`.

### Your first load is a loop

There are about **18,000 order lines**. Don't ask for them in one call.

```
cursor = null
loop:
    r = call(cursor ? {cursor} : {since: null, page_size})
    process(r.data)            # commit before asking for the next page
    if not r.has_more: break
    cursor = r.next_cursor
save(r.next_since)             # only after the loop ends
```

| API | page_size | Approx. calls |
|---|---|---|
| API 1 | 200 | ~90 |
| API 2 | 25–50 | ~400–700 |

API 2 records are large. Start at 25. You can stop any time and resume from the
last `next_cursor` — the result stays consistent.

---

## 4. API 1 — `get_changed_orders` (GET)

| Param | Required | Default | Notes |
|---|---|---|---|
| `since` | no | 1970-01-01 | ISO 8601. Ignored when `cursor` is sent. |
| `cursor` | no | – | `next_cursor` from the previous page |
| `page_size` | no | 200 | Max 500 |

```
GET /api/method/avanti_reput.api.v1.get_changed_orders?since=2026-12-18T02:30:00%2B05:30&page_size=200
Authorization: token xxxxxxxx:yyyyyyyy
```

```json
{
  "request_id": "6f1c2b7e-0f6a-4f0e-9a1f-9d0a1b2c3d4e",
  "since": "2026-12-18T02:30:00+05:30",
  "high_water_mark": "2026-12-19T09:15:04.112233+05:30",
  "count": 1,
  "has_more": false,
  "next_cursor": null,
  "next_since": "2026-12-19T09:15:04.112233+05:30",
  "data": [
    {
      "record_id": "ROR-00123",
      "updated_at": "2026-12-19T02:04:51.418201+05:30",
      "change_type": "new",
      "record_status": "active",
      "sales_order": "AOC-013-00158",
      "so_item_id": "50uaih4r7f",
      "so_date": "2026-10-15",
      "delivery_date": "2027-02-15",
      "buyer": { "code": "AOC-013", "name": "Buyer Name" },
      "buyer_po_no": "119408108,119408106,119408102",
      "buyer_po_date": "2026-10-12",
      "avt_code": "AVT-7960",
      "item_code": "FG-SF-001557",
      "item_name": "Toy Medium Curly Bunny Blue 11\" Blue",
      "customer_item_code": "9224282",
      "qty": 2880,
      "uom": "Pcs"
    }
  ]
}
```

`change_type` — `new` / `updated` / `cancelled`. Informational only; upsert regardless.
`record_status` — `active` / `cancelled` / `frozen`. **Frozen** means delivered and
closed: still served, no longer refreshed.

---

## 5. API 2 — `get_changed_style_details` (POST)

### Mode A — changed since (your scheduled pull)

```json
{ "since": "2026-12-18T02:30:00+05:30", "page_size": 50 }
```
Next page: `{ "cursor": "eyJ1Ijoi…", "page_size": 50 }`

`page_size` default 50, max 50. An empty body means "everything, from the start".

### Mode B — look up one AVT code (ad-hoc only)

```json
{ "avt_code": "AVT-7960", "sales_order": "AOC-013-00158" }
```

`sales_order` and `so_item_id` are optional. Not paged; more than 200 matches
returns `400` - narrow it with `sales_order`, or read in bulk with Mode A.
`404` if nothing matches. Paging fields come back `null`.

Because an AVT code is a style, a bare lookup returns every open order line
for every colour and size of it. Expect several records, not one.

### Response

```json
{
  "record_id": "RSD-00188",
  "avt_code": "AVT-7960",
  "updated_at": "2026-12-19T23:24:15.189161+05:30",
  "change_type": "updated",
  "record_status": "active",
  "data_as_of": "2026-12-19T23:24:15+05:30",
  "stale": false,
  "production_status": "In Progress",

  "order": {
    "sales_order": "AOC-013-00158", "so_item_id": "50uaih4r7f",
    "buyer_po_no": "119408108,119408106", "buyer": "AOC-013",
    "order_qty": 2880, "uom": "Pcs", "delivery_date": "2027-02-15"
  },
  "product": {
    "item_code": "FG-SF-001557", "item_name": "…", "description": "…",
    "item_group": "FG-Soft Goods", "product_division": "Toy",
    "image_url": "https://…/files/….jpg", "hsn_code": "95030099",
    "country_of_origin": "India", "type_of_packing": "Poly Bag",
    "master_carton_qty": 24, "inner_carton_qty": 6, "no_of_cartons": 120
  },
  "manufacturer": {
    "legal_name": "AVANTI OVERSEAS PVT LTD", "country": "India",
    "site_location": "Noida",
    "plant_address": { "line1": "J-28, J-Block", "line2": null, "city": "Noida",
                       "state": "Uttar Pradesh", "pincode": "201301", "country": "India" },
    "plant_addresses": [ "…" ]
  },
  "manufacturing": {
    "bom_no": "BOM-FG-SF-001557-016", "bom_source": "Work Order",
    "wo_qty": 2880, "produced_qty": 2880,
    "start_date": "2026-10-22", "end_date": "2026-11-13"
  },
  "delivery": { "delivered_qty": 2304, "last_delivery_date": "2026-12-10" },

  "materials_per_piece": [
    { "item_code": "RM-YN-000022", "item_name": "6/1-Cotton-Sodhi-Green",
      "item_group": "Yarn", "category": "Yarn", "sub_category": null,
      "qty_per_piece": 0.1815, "uom": "Kg",
      "composition_text": "Cotton", "gsm_min": null, "gsm_max": null,
      "description": "…" }
  ],
  "processes": [
    { "sequence": 1, "operation": "Cutting", "workstation": "Cutting",
      "time_in_mins": 2.0, "bom_no": "BOM-Cut-001726-004" }
  ],
  "production": [
    { "operation": "Cutting", "month": "2026-12", "input_qty": 3024,
      "completed_qty": 3024, "process_loss_qty": 0, "job_cards": 3,
      "time_mins": 410, "working_days": 2 }
  ],
  "material_issues": [
    { "item_code": "RM-FAB-002538", "item_name": "…", "category": "Fabric",
      "sub_category": null, "month": "2026-12", "qty": 262.5, "uom": "Meter" }
  ],
  "suppliers": [
    { "item_code": "RM-FAB-002538", "supplier": "SUP-0045", "supplier_name": "…",
      "city": "Panipat", "state": "Haryana", "country": "India",
      "last_receipt_date": "2026-11-28" }
  ],
  "dispatch": [
    { "delivery_note": "DN-26-27-02764", "date": "2026-12-08", "qty": 360,
      "uom": "Pcs", "mode_of_transport": "Road",
      "ship_to_city": "Arkansas", "ship_to_state": null,
      "ship_to_country": "United States" }
  ]
}
```

**Fields we have no value for are `null`, never dropped.** The shape is constant.

---

## 6. Errors

```json
{ "request_id": "…", "error_code": "…", "message": "…" }
```

| HTTP | `error_code` | When |
|---|---|---|
| 400 | `INVALID_PARAMS` | Bad `since` or `cursor`, `page_size` too large, too many matches for one AVT code |
| 401 | `UNAUTHORIZED` | Missing or invalid token |
| 403 | `FORBIDDEN` | IP not whitelisted, or user lacks the role |
| 404 | `NOT_FOUND` | Mode B found nothing |
| 429 | `RATE_LIMITED` | Over 120 calls / minute |
| 503 | `DISABLED` | Switched off at Avanti's end |
| 500 | `SERVER_ERROR` | Unhandled error — details stay in our log |

---

## 7. When to call

Our data refreshes **once a day at 02:00 IST**. Polling more often returns nothing new.

| Call | Schedule |
|---|---|
| API 1 | daily, ~04:00 IST, with its own saved `next_since` |
| API 2 Mode A | daily, after API 1, with its **own separate** saved `next_since` |
| API 2 Mode B | ad-hoc look-ups only |

---

## 8. Things to know

| Point | Detail |
|---|---|
| **Quantities are sent in the UOM as stored** | Thread and tape sit in mixed UOMs (Box / Cone / Meter / Pcs / Kg). We do not convert. Every quantity has its `uom` beside it. |
| **`buyer_po_no` may hold several POs** | Comma-separated, as captured on the order. |
| **`mode_of_transport` reads `Road` almost always** | It is a system default, not a real capture. Treat with care. |
| **`produced_qty` counts finished goods only** | Avanti raises Work Orders per stage (cutting, stitching, finishing, FG). Only the finished-good ones are counted. |
| **GSM and composition are parsed from the item name** | `item_name` is always sent too, so you can re-parse. `null` where we could not read one — never `0`. |
| **`image_url` is often `null`** | Images exist on roughly 3,700 items. |
| **`buyer` stands in for brand** | The brand master is not used. |
| **`avt_code` comes from Item "Old Item code"** | Avanti's legacy style code. Formats vary by product line - `AVT-7960`, `AV-26-00123`, `WAD-07`, `311422` are all real. Treat it as an opaque key. |
| **Stuffing is booked under Finishing / Toy Making** | A separate `Filling` operation is rarely used — read those operations together. |

### Not in v1

- **Plant-level monthly data** — diesel, fuel type, refrigerant, waste, scrap.
  Not per style; proposed as a later `get_facility_monthly` endpoint.
- **Batch / lot ID**, **outsourced embroidery**, **number of trips** — in the
  ERP but outside this response shape. Tell us if you need them.

---

## 9. Data point mapping

### API 1

| DP | Field |
|---|---|
| DP-010 | `avt_code`, `item_code`, `customer_item_code` |
| DP-017 | `buyer.code`, `buyer.name` |
| DP-022 | `item_name` |
| DP-023 | `buyer_po_no` |
| DP-024 | `qty`, `uom` |

### API 2

| DP | Field |
|---|---|
| DP-002, 004, 197 | `manufacturer.plant_address`, `.plant_addresses` |
| DP-005, 176 | `manufacturer.country` |
| DP-008, 011 | `product.item_group` |
| DP-009 | `product.product_division` |
| DP-012 | `product.image_url` |
| DP-013 | `product.description` |
| DP-021 | `manufacturer.legal_name` |
| DP-024, 075 | `order.order_qty` |
| DP-025 | `manufacturing.start_date`, `.end_date` |
| DP-026, 084, 091 | `suppliers[].supplier`, `.supplier_name` |
| DP-027 | `manufacturer.site_location` |
| DP-032 | `processes[].operation` |
| DP-033, 034, 073 | `manufacturing.produced_qty` |
| DP-035, 036 | `materials_per_piece[].item_name`, `.category` |
| DP-037, 048, 049, 052, 069, 071, 113 | `material_issues[]` |
| DP-047, 112 | `materials_per_piece[].description` |
| DP-050, 051, 059, 060, 063, 064, 101, 110 | `production[]` |
| DP-053 | `materials_per_piece[]` where `sub_category` = `Embroidery Thread` |
| DP-054, 058, 062, 106 | `material_issues[]` for thread / tape items |
| DP-067, 080 | `materials_per_piece[].composition_text` |
| DP-070, 072 | `production[]` for `Filling` / `Finishing` / `Toy Making` |
| DP-076, 077, 089 | `materials_per_piece[].qty_per_piece` |
| DP-078 | `materials_per_piece[].gsm_min`, `.gsm_max` |
| DP-081 | `product.type_of_packing` |
| DP-082 | `product.master_carton_qty`, `.inner_carton_qty` |
| DP-085, 092 | `suppliers[].city`, `.state`, `.country` |
| DP-087, 088 | `materials_per_piece[]` where `category` = `Trim` |
| DP-103, 104, 105, 108, 109 | `material_issues[]` by `sub_category` |
| DP-111 | `product.no_of_cartons` |
| DP-126 | `production[].time_mins` |
| DP-127 | `production[].working_days` |
| DP-128 | distinct `production[].month` |
| DP-141 | `dispatch[].mode_of_transport` |
| DP-142 | `manufacturer.plant_address` |
| DP-143 | `dispatch[].ship_to_city`, `.ship_to_country` |
| DP-146, 147 | `delivery.delivered_qty`, `dispatch[].qty` |
| DP-149 | `product.item_code`, `.item_name` |

---

*Questions: Auriga IT. Quote the `request_id` of any call you want us to look at.*
