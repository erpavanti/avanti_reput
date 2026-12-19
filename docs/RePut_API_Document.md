# Avanti ↔ RePut Data API

**Version 1.0** · Avanti Overseas Pvt Ltd (ERPNext v15) · prepared by Auriga IT

Two endpoints. Both are **"changed since" pulls**: you send a timestamp, we
return every record that changed after it. You schedule the calls; we never
push.

---

## 1. Before you start

| | |
|---|---|
| Base URL | `https://<avanti-site>/api/method/avanti_reput.api.v1.` |
| Auth | `Authorization: token <api_key>:<api_secret>` |
| Transport | HTTPS only |
| Content type | `application/json` on every response |
| Rate limit | 120 calls per minute |

Avanti will give you the key and secret over a secure channel. Every response
carries a `request_id`; quote it to us and we can show you the exact bytes we
sent.

**The unit of data is the AVT code + Sales Order line.** RePut's data points
are per buyer PO, and the same style is ordered repeatedly, so a record is
identified by `avt_code` *and* `sales_order` / `so_item_id`. Always upsert on
`record_id`.

---

## 2. How "changed since" works

Read this once; it applies to both endpoints.

1. **First pull.** Call without `since`. You get everything in scope, paged.
2. **Paging.** If `has_more` is `true`, call again with
   `cursor=<next_cursor>` and nothing else. Repeat until `has_more` is
   `false`. The cursor is opaque — do not parse it.
3. **Save `next_since`.** The last page carries `next_since`. Store it and
   send it as `since` on your next scheduled pull.

> **Use our `next_since`, never your own clock.** Your clock is not our clock,
> and our high-water mark deliberately trails real time.

### Why nothing is ever missed

Every response is computed only up to a high-water mark **H**:

* `H = now − 5 seconds`, which covers writes that have not been committed yet;
* if our nightly sync is running, `H` is capped at the moment that sync
  started.

The query is `updated_at > since AND updated_at <= H`, ordered by
`(updated_at, name)`. `H` is fixed on the first page and carried inside the
cursor, so every page of one pull shares the same upper bound. Rows written
while a sync is running are stamped after `H` and simply arrive on your next
call.

Paging is **keyset**, on `(updated_at, name)`. Rows that share a timestamp are
never skipped and never repeated.

### Your first pull is a loop, not one call

There are roughly **18,000 order lines** on Avanti live. You will never
receive them in one response, and you should not try to.

```
cursor = null
since  = null
while true:
    response = call(cursor ? {cursor} : {since, page_size})
    process(response.data)          # commit before asking for the next page
    if not response.has_more: break
    cursor = response.next_cursor
save(response.next_since)           # only after the loop ends
```

Suggested page sizes for the first load:

| | page_size | Rough number of calls |
|---|---|---|
| API 1 | 200 | ~90 |
| API 2 | 25–50 | ~400–700 |

API 2 records carry every material, process, month of production, supplier and
dispatch line, so they are large. Start at 25 and raise it only once you know
how your side copes.

Pace yourself: the rate limit is 120 calls a minute, and there is no need to
finish the first load in one sitting. Stop whenever you like and resume with
the last `next_cursor` you were given — it stays valid, and the high-water
mark travels inside it, so a pull spread over hours still returns a consistent
set.

### Recovery

Calls are read-only and idempotent. They never change what the next call
returns. If your side fails mid-pull, call again with your last saved `since`.
You will get the same rows back.

---

## 3. API 1 — `get_changed_orders` (GET)

Sales Order lines that are new, changed or cancelled.

### Parameters

| Param | Required | Default | Notes |
|---|---|---|---|
| `since` | no | `1970-01-01` | ISO 8601, e.g. `2026-12-18T02:30:00.000000+05:30`. Ignored when `cursor` is sent. |
| `cursor` | no | – | `next_cursor` from the previous page. |
| `page_size` | no | `200` | Maximum 500. |

### Request

```
GET /api/method/avanti_reput.api.v1.get_changed_orders?since=2026-12-18T02:30:00%2B05:30&page_size=200
Authorization: token xxxxxxxx:yyyyyyyy
```

### Response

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
      "sales_order": "AOC-013-00140",
      "so_item_id": "3tf0dgradp",
      "so_date": "2026-12-10",
      "delivery_date": "2027-02-15",
      "buyer": { "code": "AOC-013", "name": "Buyer Name" },
      "buyer_po_no": "4500123456",
      "buyer_po_date": "2026-12-08",
      "avt_code": "FG-SF-002396",
      "item_code": "FG-SF-002396",
      "item_name": "Toy Wizard Frog 14\"X8\"X6.5\" Green",
      "customer_item_code": "9224282",
      "qty": 3024.0,
      "uom": "Pcs"
    }
  ]
}
```

`change_type` is `new`, `updated` or `cancelled`. It is informational —
always upsert by `record_id`.

`record_status` is `active`, `cancelled` or `frozen`. A **frozen** record is
one whose order was fully delivered more than 30 days ago: still served, no
longer refreshed.

---

## 4. API 2 — `get_changed_style_details` (POST)

Full style, material, production, supplier and dispatch detail. Two modes on
one endpoint.

### Mode A — changed since (your scheduled pull)

```json
{ "since": "2026-12-18T02:30:00.000000+05:30", "page_size": 50 }
```

Next page:

```json
{ "cursor": "eyJ1IjoiMjAyNi0xMi0xOVQwMjowNDo1MS40MTgyMDEiLCJuIjoiUlNELTAwMTIzIn0", "page_size": 50 }
```

`page_size` defaults to 50 and may not exceed 50 — these records are large.

An empty body is treated as Mode A from the beginning of time.

### Mode B — look up one AVT code

```json
{ "avt_code": "FG-SF-002396", "sales_order": "AOC-013-00140" }
```

* `sales_order` and `so_item_id` are optional. With `avt_code` alone you get
  every record for that style, newest first.
* Not paged. More than 50 matches returns `400`; add `sales_order`.
* `404` if nothing matches.
* May trigger a live rebuild if our copy is more than 24 hours old. If the
  rebuild cannot finish in 20 seconds we serve the stored copy with
  `"stale": true`.
* Paging fields come back `null`.

Use Mode B for ad-hoc look-ups only — for example right after API 1 shows you
a new order. Your scheduled pull should always be Mode A.

### Response

One record shown. Sections map one-to-one onto our stored tables.

```json
{
  "request_id": "…",
  "since": "2026-12-18T02:30:00+05:30",
  "high_water_mark": "2026-12-19T09:15:04.112233+05:30",
  "count": 1,
  "has_more": false,
  "next_cursor": null,
  "next_since": "2026-12-19T09:15:04.112233+05:30",
  "data": [
    {
      "record_id": "RSD-00123",
      "avt_code": "FG-SF-002396",
      "updated_at": "2026-12-19T02:04:51.902114+05:30",
      "change_type": "updated",
      "record_status": "active",
      "data_as_of": "2026-12-19T02:05:12+05:30",
      "stale": false,
      "production_status": "In Progress",
      "order": {
        "sales_order": "AOC-013-00140", "so_item_id": "3tf0dgradp",
        "buyer_po_no": "4500123456", "buyer": "AOC-013",
        "order_qty": 3024.0, "uom": "Pcs", "delivery_date": "2027-02-15"
      },
      "product": {
        "item_code": "FG-SF-002396", "item_name": "…", "description": "…",
        "item_group": "FG-Soft Goods", "product_division": "Toy",
        "image_url": "https://…/files/….jpg", "hsn_code": "95030099",
        "country_of_origin": "India", "type_of_packing": "Poly Sheet Wrap",
        "master_carton_qty": 40.0, "inner_carton_qty": null, "no_of_cartons": 126.0
      },
      "manufacturer": {
        "legal_name": "AVANTI OVERSEAS PVT LTD", "country": "India",
        "site_location": "Noida",
        "plant_address": { "line1": "…", "line2": null, "city": "Noida",
          "state": "Uttar Pradesh", "pincode": "…", "country": "India" },
        "plant_addresses": [ "…" ]
      },
      "manufacturing": {
        "bom_no": "BOM-FG-SF-002396-004", "bom_source": "Work Order",
        "wo_qty": 3024.0, "produced_qty": 1500.0,
        "start_date": "2026-12-12", "end_date": null
      },
      "delivery": { "delivered_qty": 1512.0, "last_delivery_date": "2027-02-10" },
      "materials_per_piece": [
        { "item_code": "RM-FAB-002538",
          "item_name": "Polyester Velboa Dark Aqua 60\" 180-200 Gsm",
          "item_group": "Fabric", "category": "Fabric", "sub_category": null,
          "qty_per_piece": 0.085, "uom": "Meter",
          "composition_text": "Polyester", "gsm_min": 180.0, "gsm_max": 200.0,
          "description": "…" }
      ],
      "processes": [
        { "sequence": 1, "operation": "Cutting", "workstation": "Cutting",
          "time_in_mins": 2.0, "bom_no": "BOM-Cut-001726-004" }
      ],
      "production": [
        { "operation": "Cutting", "month": "2026-12", "input_qty": 3024.0,
          "completed_qty": 3024.0, "process_loss_qty": 0.0, "job_cards": 3,
          "time_mins": 410.0, "working_days": 2 }
      ],
      "material_issues": [
        { "item_code": "RM-FAB-002538", "item_name": "…", "category": "Fabric",
          "sub_category": null, "month": "2026-12", "qty": 262.5, "uom": "Meter" }
      ],
      "suppliers": [
        { "item_code": "RM-FAB-002538", "supplier": "SUP-0045",
          "supplier_name": "…", "city": "Panipat", "state": "Haryana",
          "country": "India", "last_receipt_date": "2026-11-28" }
      ],
      "dispatch": [
        { "delivery_note": "DN-…", "date": "2027-02-10", "qty": 1512.0,
          "uom": "Pcs", "mode_of_transport": "Road", "ship_to_city": "…",
          "ship_to_state": "…", "ship_to_country": "…" }
      ]
    }
  ]
}
```

**Fields we have no value for are sent as `null`, never dropped.** Your
mapping can rely on the shape being constant.

---

## 5. Errors

```json
{ "request_id": "…", "error_code": "…", "message": "…" }
```

| HTTP | `error_code` | When |
|---|---|---|
| 400 | `INVALID_PARAMS` | Bad `since`, bad or expired `cursor`, `page_size` over the maximum, too many matches for one AVT code |
| 401 | `UNAUTHORIZED` | Missing or invalid token |
| 403 | `FORBIDDEN` | IP not whitelisted, or the user lacks the `Reput API` role |
| 404 | `NOT_FOUND` | Mode B found nothing |
| 429 | `RATE_LIMITED` | Over 120 calls a minute |
| 503 | `DISABLED` | The integration is switched off at Avanti's end |
| 500 | `SERVER_ERROR` | Unhandled error. The traceback stays in our log and is never sent to you |

Every call is logged at our end, successful or not, with the exact response
body.

---

## 6. Recommended polling

Our sync runs **once a day at 02:00 IST**. Polling more often returns nothing
new.

| | |
|---|---|
| First load | page through with `next_cursor` until `has_more` is false; see §2 |
| API 1 | once a day, about 04:00 IST, with its own saved `next_since` |
| API 2 Mode A | once a day, after API 1, with its **own separate** saved `next_since` |
| API 2 Mode B | ad-hoc look-ups only |

Keep one `next_since` per endpoint. They move independently: a change in
production data moves only the style record, while a change in order quantity
moves both.

---

## 7. Data point mapping

Every field below carries RePut's own data point ID. Only the rows marked
green in *RePut Data Points - Avanti ERP Mapping (Live Verified).xlsx* are
built.

### API 1

| DP | JSON field |
|---|---|
| DP-010 | `avt_code`, `item_code`, `customer_item_code` |
| DP-017 | `buyer.code`, `buyer.name` |
| DP-022 | `item_name` |
| DP-023 | `buyer_po_no` |
| DP-024 | `qty`, `uom` |
| DP-027 | (see API 2 `manufacturer.site_location`) |

### API 2

| DP | JSON field |
|---|---|
| DP-002, DP-004, DP-197 | `manufacturer.plant_address`, `manufacturer.plant_addresses` |
| DP-005, DP-176 | `manufacturer.country` |
| DP-008, DP-011 | `product.item_group` |
| DP-009 | `product.product_division` |
| DP-012 | `product.image_url` |
| DP-013 | `product.description` |
| DP-021 | `manufacturer.legal_name` |
| DP-024, DP-075 | `order.order_qty` |
| DP-025 | `manufacturing.start_date`, `manufacturing.end_date` |
| DP-026, DP-084, DP-091 | `suppliers[].supplier`, `suppliers[].supplier_name` |
| DP-027 | `manufacturer.site_location` |
| DP-032 | `processes[].operation` |
| DP-033, DP-034, DP-073 | `manufacturing.produced_qty` |
| DP-035, DP-036 | `materials_per_piece[].item_name`, `.category` |
| DP-037, DP-048, DP-049, DP-052, DP-069, DP-071, DP-113 | `material_issues[]` |
| DP-047, DP-112 | `materials_per_piece[].description` |
| DP-050, DP-051, DP-059, DP-060, DP-063, DP-064, DP-101, DP-110 | `production[]` |
| DP-053 | `materials_per_piece[]` where `sub_category` is `Embroidery Thread` |
| DP-054, DP-058, DP-062, DP-106 | `material_issues[]` for thread / tape items |
| DP-067, DP-080 | `materials_per_piece[].composition_text` |
| DP-070, DP-072 | `production[]` for `Filling` / `Finishing` / `Toy Making` |
| DP-076, DP-077, DP-089 | `materials_per_piece[].qty_per_piece` |
| DP-078 | `materials_per_piece[].gsm_min`, `.gsm_max` |
| DP-081 | `product.type_of_packing` |
| DP-082 | `product.master_carton_qty`, `product.inner_carton_qty` |
| DP-085, DP-092 | `suppliers[].city`, `.state`, `.country` |
| DP-087, DP-088 | `materials_per_piece[]` where `category` is `Trim` |
| DP-103, DP-104, DP-105, DP-108, DP-109 | `material_issues[]` by `sub_category` |
| DP-111 | `product.no_of_cartons` |
| DP-126 | `production[].time_mins` |
| DP-127 | `production[].working_days` |
| DP-128 | distinct `production[].month` |
| DP-141 | `dispatch[].mode_of_transport` |
| DP-142 | `manufacturer.plant_address` |
| DP-143 | `dispatch[].ship_to_city`, `.ship_to_country` |
| DP-146, DP-147 | `delivery.delivered_qty`, `dispatch[].qty` |
| DP-149 | `product.item_code`, `product.item_name` |

---

## 8. Caveats you should know about

These come from the fill-rate check on Avanti live and from the remarks column
of the mapping sheet. We send what is there; we never invent a value.

| What | Caveat |
|---|---|
| **UOM** | Thread and tape sit in mixed UOMs (Box / Cone / Meter / Pcs / Kg) and **we do not convert**. Every quantity is sent in the UOM as stored, with that UOM beside it. Conversion is yours. |
| **`buyer_po_no`** | Often holds several buyer PO numbers, comma-separated, on one Sales Order. Sent exactly as captured. |
| **`mode_of_transport`** | Reads `Road` on effectively every record because it is a default, not a real capture. Treat with care. |
| **GSM and composition** | Parsed out of the item name, which follows a house convention. `item_name` is always sent too, so you can re-parse. |
| **`composition_text`** | Sent only for `Fabric`, `Fiber`, `Yarn` and `Foam` rows. It is `null` on trims, packaging and consumables, where the leading word of the item name is a brand or a shape rather than a material. Yarn is named count first (`6/1-Cotton-…`), so the count is skipped and the material after it is used. Where the material is not near the front of the name it is `null` rather than a guess — `item_name` is always sent, so you can re-parse. |
| **`gsm_min` / `gsm_max`** | `null` when the item name carries no GSM. Never `0` - that would read as a real weight. |
| **`sub_category` on stickers** | An item named `Carton Sticker-4"X4"` is a label, and is reported as `Tag/Label`, not `Carton`. Only `Carton Master` and `Carton Separator` style items count as `Carton`. |
| **`produced_qty` / `wo_qty`** | Avanti raises Work Orders per production stage (cutting, stitching, finishing, finished good). Only the Work Orders producing the finished good itself are counted, otherwise the figure would be several times the order quantity. |
| **Filling vs Finishing** | A separate `Filling` operation is rarely used; stuffing is mostly booked under `Finishing` or `Toy Making`. Read DP-070/072 across those operations. |
| **Embroidery** | There is no in-house embroidery operation in Job Cards; embroidery is outsourced. DP-056/057 are not served in v1. |
| **Product image** | Attached on roughly 3,700 items, so `image_url` is often `null`. |
| **Brand** | The Brand master is not used. `buyer` stands in for it (DP-017). |
| **Waste, diesel, AC gas** | Plant-level, not per style, and sparsely booked. Out of scope for v1 — see below. |

### Not in v1

* **Plant-level monthly data** — diesel, fuel type, refrigerant refills, waste
  and scrap (DP-114 to DP-128 facility rows, DP-137 to DP-140, DP-152 to
  DP-159). These do not fit a per-AVT-code API. Proposed as a later
  `get_facility_monthly` endpoint, monthly per site location.
* **Batch / lot ID** (DP-030), **outsourced embroidery** (DP-056, DP-057) and
  **number of trips** (DP-150). Available in ERP but outside the agreed
  response shape; say the word and we will add them.
* Every blank row of the mapping sheet. Those are not in ERP at all.
