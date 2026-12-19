# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""Best-effort parsing of Avanti item names.

Several of RePut's data points are not fields in ERPNext; they are buried in
the item name, which Avanti writes to a house convention:

    Polyester-Velboa-Quilted Red Dot Print-60"-200 Gsm
    Thread-Embroidery-2 Ply-10X700 Mtr-Shade 52-Telephone
    Carton Master 5 Ply 62X47X45 Cm

DP-067, DP-078, DP-080, DP-088: composition and GSM.

Nothing here raises. A build must never fail because an item was named in a
way we did not foresee - the raw text is sent alongside, so RePut can always
fall back to it.
"""

import re

# ---------------------------------------------------------------------------
# Material category (plan.md section 4.3, "Material category rule")
# ---------------------------------------------------------------------------
FABRIC = "Fabric"
FIBER = "Fiber"
FOAM = "Foam"
YARN = "Yarn"
TRIM = "Trim"
PACKING = "Packing"
CONSUMABLE = "Consumable"
OTHER = "Other"

#: Avanti item group -> RePut material category.
ITEM_GROUP_CATEGORY = {
	"fabric": FABRIC,
	"fiber": FIBER,
	"fibre": FIBER,
	"foam": FOAM,
	"yarn": YARN,
	"accessories": TRIM,
	"packing material": PACKING,
	"consumable": CONSUMABLE,
	"consumables": CONSUMABLE,
}


def material_category(item_group: str | None) -> str:
	"""Map an Avanti item group to RePut's material category."""
	if not item_group:
		return OTHER

	key = " ".join(str(item_group).strip().lower().split())
	if key in ITEM_GROUP_CATEGORY:
		return ITEM_GROUP_CATEGORY[key]

	# Groups are sometimes prefixed ("RM-Fabric", "FG-Soft Goods").
	for name, category in ITEM_GROUP_CATEGORY.items():
		if re.search(rf"(^|[^a-z]){re.escape(name)}([^a-z]|$)", key):
			return category

	return OTHER


# ---------------------------------------------------------------------------
# Sub category, within Trim and Packing
# ---------------------------------------------------------------------------
#: Ordered: the first pattern that matches wins, so Thread-Emb beats Thread.
#:
#: Tag/Label is tested before Carton, which is the one place this departs from
#: plan.md section 4.3. Avanti has items named "Carton Sticker-4X4" - a label
#: that happens to be stuck on a carton - and the plan's order classed those as
#: Carton, which would have counted stickers as corrugated packaging
#: (DP-103 instead of DP-105). "Carton Master" and "Carton Separator" contain
#: none of the Tag/Label words, so they are unaffected.
SUB_CATEGORY_RULES = (
	(re.compile(r"^\s*thread\s*-\s*emb", re.I), "Embroidery Thread"),
	(re.compile(r"^\s*thread\b", re.I), "Sewing Thread"),
	(re.compile(r"\b(tag|label|sticker|card)\b", re.I), "Tag/Label"),
	(re.compile(r"carton", re.I), "Carton"),
	(re.compile(r"poly\s*bag", re.I), "Polybag"),
	(re.compile(r"\btape\b", re.I), "Tape"),
	(re.compile(r"\bpallet\b", re.I), "Pallet"),
)


def sub_category(item_name: str | None, category: str | None = None) -> str | None:
	"""A finer label inside Trim / Packing. None when nothing matches."""
	if not item_name:
		return None
	if category is not None and category not in (TRIM, PACKING):
		return None

	for pattern, label in SUB_CATEGORY_RULES:
		if pattern.search(item_name):
			return label
	return None


# ---------------------------------------------------------------------------
# GSM (DP-078)
# ---------------------------------------------------------------------------
GSM_RANGE = re.compile(r"(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*gsm\b", re.I)
GSM_SINGLE = re.compile(r"(\d+(?:\.\d+)?)\s*gsm\b", re.I)


def parse_gsm(item_name: str | None) -> tuple[float | None, float | None]:
	"""`… 180-200 Gsm` -> (180.0, 200.0); `… 350 Gsm` -> (350.0, 350.0)."""
	if not item_name:
		return (None, None)

	match = GSM_RANGE.search(item_name)
	if match:
		low, high = float(match.group(1)), float(match.group(2))
		return (min(low, high), max(low, high))

	match = GSM_SINGLE.search(item_name)
	if match:
		value = float(match.group(1))
		return (value, value)

	return (None, None)


# ---------------------------------------------------------------------------
# Composition (DP-067, DP-080)
# ---------------------------------------------------------------------------
#: A material token: starts with a letter and carries no digits. That rules
#: out yarn counts (6/1, 2/10), sizes (60"), measures (10X700 Mtr) and shade
#: numbers, which is everything that sits around the material in these names.
_MATERIAL_TOKEN = re.compile(r"^[A-Za-z][A-Za-z ]*$")

#: How far into the name to look before giving up. Avanti puts the material
#: first or second; past that we are guessing.
_MAX_TOKENS = 3

#: A hyphen separates the name's parts unless it sits between two digits -
#: `180-200 Gsm` and `10X700` are one token, `Polyester-Velboa` is two.
_SEPARATOR = re.compile(r"(?<!\d)-|-(?!\d)")


#: DP-067 and DP-080 are both about fabric and filling. Running the parser over
#: a consumable or a carton yields a brand or a stray word - "Pidilite", "Be",
#: "Carton" - which RePut would read as a fibre composition.
COMPOSITION_CATEGORIES = frozenset({FABRIC, FIBER, YARN, FOAM})


def composition(item_name: str | None, category: str | None) -> str | None:
	"""The composition for one material row, or None where it has no meaning."""
	if category not in COMPOSITION_CATEGORIES:
		return None
	return parse_composition(item_name)


def parse_composition(item_name: str | None) -> str | None:
	"""The material word at the head of a fabric or fiber item name.

	`Polyester-Velboa-Quilted Red Dot Print-60"-200 Gsm` -> `Polyester`
	`Polyester Velboa Dark Aqua 60" 180-200 Gsm`         -> `Polyester`
	`Recycled Polyester-Sherpa-White-200 Gsm`            -> `Recycled Polyester`
	`6/1-Cotton-Sodhi-Green`                             -> `Cotton`
	`2/10-Rpet-Cone-Natural`                             -> `Rpet`

	Yarn is named count first, so the leading token is a number and the
	material is the one after it. Returning nothing there threw away a value
	that is plainly in the name.
	"""
	if not item_name:
		return None

	parts = _SEPARATOR.split(item_name)
	if len(parts) > 1:
		# Hyphen-separated house convention. A part can be several words
		# ("Recycled Polyester").
		candidates = parts
	else:
		# Plain prose. The material is the first word, not the whole phrase.
		candidates = item_name.strip().split()

	for candidate in candidates[:_MAX_TOKENS]:
		token = candidate.strip().strip('"').strip()
		if token and _MATERIAL_TOKEN.match(token):
			return token

	return None
