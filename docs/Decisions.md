# Avanti → RePut: decisions on record

What was open in plan.md, what Avanti decided, and what each one means for the
numbers RePut receives. Every one of these is a judgement about what a figure
*means*, not about how it is computed, so none of them would ever show up as an
error if it were wrong - the data would simply be filed under the wrong idea.

All four were confirmed by Avanti (Ajay) in December 2026.

---

## 13-1 · What the AVT code maps to

**Decided 20 Dec 2026: `Item.custom_old_item_code`** - "Old Item code" on the
Item form.

It is a **style** code, not a variant code. On live, `WA05` covers 35 finished
goods: one Silicone Matt in all its colours and sizes. Several item codes
sharing one AVT code is intended.

- `record_id` stays per Sales Order line, so RePut's upserts are unaffected.
  Only the grouping changes.
- About one finished good in ten has it blank. Those fall back to the Avanti
  item code; an empty AVT code would be an unusable key.
- Formats vary by product line - `AVT-7960`, `AV-26-00123`, `WAD-07`, `311422`
  are all real. It is an opaque key.
- Changing this setting needs a **Full Rebuild** to apply. An incremental sync
  only revisits lines whose source documents moved, and a setting is not one.

Implemented in `avanti_reput/utils/avt.py`; patch `v1_6`.

---

## `produced_qty` counts finished-good Work Orders only

**Confirmed 21 Dec 2026.**

plan.md section 4.3 said to sum over the Work Orders linked to a line. Avanti
raises a Work Order **per production stage** - `Cut-`, `Sti-`, `Fin-` and the
`FG-` item itself. One Sales Order line on live had **63**. Summing them all
would report several times the order quantity.

So `wo_qty` and `produced_qty` (DP-033/034/073) count only the Work Orders that
make the line's own finished good. The stage Work Orders are not discarded -
they still drive the manufacturing dates and the process list.

Implemented in `avanti_reput/sync/queries.py`.

---

## `delivered_qty` is read from the order line

**Confirmed 21 Dec 2026.**

DP-146/147 come from `Sales Order Item.delivered_qty`, which ERPNext maintains,
rather than from summing the dispatch rows we send alongside.

The two agreed on the line checked on live - `FG-HG-001596` dispatched
360 + 360 = 720, matching its `delivered_qty`. That is one line, not a survey.
The order line is the figure
Avanti's own reports use, so RePut and Avanti answer the same question the same
way. If they ever diverge, the dispatch rows are in the payload and the
difference is visible rather than hidden.

Implemented in `avanti_reput/sync/builders.py`.

---

## `only_open_orders` leaves out lines already fully delivered

**Confirmed 21 Dec 2026.** Avanti's own instruction, and it stays on.

A line is in scope when it is dated on or after the cut-off and is not yet
100% delivered. One thing worth being precise about, because it is easy to
misread: **a line already in the register stays in scope after it is
delivered.** Its final deliveries and its freeze still land. What the setting
excludes is lines that were *already* complete when the cut-off was set - those
are never picked up at all.

That is the trade-off, stated plainly: a finished line carries the most complete
production data there is, and for anything completed before the cut-off, RePut
never sees it. Widening this later means moving `backfill_from_date` back and
running a Full Rebuild.

Implemented in `avanti_reput/sync/detect.py`.

---

## `avt_code` is sent exactly as it is stored

**Decided 21 Dec 2026: no normalising.** Not case, not spacing.

The rebuild showed the codes are not written to one pattern - `Avt-7911` and
`AVT-8438` differ in case, `PB0774OXR 2` has a space, `AVR-28022024-1` is a
date. Avanti's call is that what is on the Item is the code, and this app does
not improve it.

So the key RePut receives is byte-for-byte the key in the ERP, which is what
makes "quote us the record and we will show you where it came from" true. The
risk it leaves is real and worth naming: if `Avt-7911` and `AVT-7911` both
exist on different items and RePut matches case-sensitively, one style's data
splits in two, and nothing anywhere reports an error. The API document already
tells RePut to treat the code as an opaque key. If that ever bites, the fix
belongs in the Item master, not in this app - cleaning it here would hide a
data-entry problem from the only people who can fix it.

---

## Still open

- **13-2 · Granularity sign-off** - whether AVT code + Sales Order line is the
  right unit for every data point, or whether some belong at style level only.
- **13-5 · Plant-level monthly data** - diesel, fuel type, refrigerant, waste,
  scrap. Not per style, so not in v1; proposed as a later
  `get_facility_monthly` endpoint. The API document says so.
