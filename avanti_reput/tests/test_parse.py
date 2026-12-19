# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""plan.md section 10: parse.py on real Avanti item names."""

import unittest

from avanti_reput.sync import parse


class TestMaterialCategory(unittest.TestCase):
	def test_known_groups(self):
		self.assertEqual(parse.material_category("Fabric"), parse.FABRIC)
		self.assertEqual(parse.material_category("Fiber"), parse.FIBER)
		self.assertEqual(parse.material_category("Foam"), parse.FOAM)
		self.assertEqual(parse.material_category("Yarn"), parse.YARN)
		self.assertEqual(parse.material_category("Accessories"), parse.TRIM)
		self.assertEqual(parse.material_category("Packing Material"), parse.PACKING)
		self.assertEqual(parse.material_category("Consumable"), parse.CONSUMABLE)

	def test_prefixed_group(self):
		self.assertEqual(parse.material_category("RM-Fabric"), parse.FABRIC)

	def test_unknown_and_blank_fall_to_other(self):
		# Live item groups that RePut has no category for.
		self.assertEqual(parse.material_category("Circle"), parse.OTHER)
		self.assertEqual(parse.material_category("SS Coil"), parse.OTHER)
		self.assertEqual(parse.material_category(None), parse.OTHER)
		self.assertEqual(parse.material_category(""), parse.OTHER)


class TestSubCategory(unittest.TestCase):
	def test_embroidery_thread_beats_thread(self):
		name = "Thread-Embroidery-2 Ply-10X700 Mtr-Shade 52-Telephone"
		self.assertEqual(parse.sub_category(name, parse.TRIM), "Embroidery Thread")

	def test_sewing_thread(self):
		self.assertEqual(
			parse.sub_category("Thread-St-40/2-5000 Mtr-White", parse.TRIM), "Sewing Thread"
		)

	def test_packing(self):
		self.assertEqual(
			parse.sub_category("Carton Master 5 Ply 62X47X45 Cm", parse.PACKING), "Carton"
		)
		self.assertEqual(parse.sub_category("Poly bag 10X14", parse.PACKING), "Polybag")
		self.assertEqual(parse.sub_category("Tape-Bopp-48 Mm", parse.PACKING), "Tape")
		self.assertEqual(parse.sub_category("Pallet Wooden 48X40", parse.PACKING), "Pallet")

	def test_tag_label(self):
		self.assertEqual(parse.sub_category("Tag-Hang-Kraft-350 Gsm", parse.TRIM), "Tag/Label")
		self.assertEqual(parse.sub_category("Label-Care-Taffeta", parse.TRIM), "Tag/Label")

	def test_only_for_trim_and_packing(self):
		self.assertIsNone(parse.sub_category("Carton Master 5 Ply", parse.FABRIC))

	def test_carton_sticker_is_a_label_not_a_carton(self):
		# Seen on Avanti staging: a sticker that goes on a carton. Counting it
		# as Carton would report stickers as corrugated packaging.
		self.assertEqual(
			parse.sub_category('Carton Sticker-4"X4"', parse.TRIM), "Tag/Label"
		)
		self.assertEqual(
			parse.sub_category('Carton Sticker-5"X1.5"-Pink', parse.TRIM), "Tag/Label"
		)

	def test_real_cartons_are_still_cartons(self):
		for name in (
			"Carton Master 5 Ply 40X23X30 Cm 20589176",
			"Carton Separator 3 Ply 35X21 Cm",
		):
			self.assertEqual(parse.sub_category(name, parse.PACKING), "Carton")

	def test_no_match(self):
		self.assertIsNone(parse.sub_category("Squeaker 35 Mm", parse.TRIM))
		self.assertIsNone(parse.sub_category(None, parse.TRIM))


class TestGsm(unittest.TestCase):
	def test_range(self):
		name = 'Polyester Velboa Dark Aqua 60" 180-200 Gsm'
		self.assertEqual(parse.parse_gsm(name), (180.0, 200.0))

	def test_single(self):
		name = 'Polyester-Velboa-Quilted Red Dot Print-60"-200 Gsm'
		self.assertEqual(parse.parse_gsm(name), (200.0, 200.0))

	def test_tag_gsm(self):
		self.assertEqual(parse.parse_gsm("Tag-Hang-Kraft-350 Gsm"), (350.0, 350.0))

	def test_absent(self):
		self.assertEqual(parse.parse_gsm("Squeaker 35 Mm"), (None, None))
		self.assertEqual(parse.parse_gsm(None), (None, None))

	def test_reversed_range_is_ordered(self):
		self.assertEqual(parse.parse_gsm("Fabric 200-180 Gsm"), (180.0, 200.0))


class TestComposition(unittest.TestCase):
	def test_hyphenated(self):
		name = 'Polyester-Velboa-Quilted Red Dot Print-60"-200 Gsm'
		self.assertEqual(parse.parse_composition(name), "Polyester")

	def test_space_separated(self):
		name = 'Polyester Velboa Dark Aqua 60" 180-200 Gsm'
		self.assertEqual(parse.parse_composition(name), "Polyester")

	def test_multi_word_head(self):
		self.assertEqual(
			parse.parse_composition("Recycled Polyester-Sherpa-White-200 Gsm"),
			"Recycled Polyester",
		)

	def test_a_numeric_head_is_skipped_not_returned(self):
		# "2/10" is a yarn count. It is never the answer, but it no longer
		# ends the search either - see TestCompositionPastACount.
		self.assertNotEqual(
			parse.parse_composition("2/10-Cotton-Yarn-UV Clear-Orange"), "2/10"
		)

	def test_a_name_with_no_material_at_all_gives_none(self):
		self.assertIsNone(parse.parse_composition('60"-200 Gsm-2/10'))

	def test_blank(self):
		self.assertIsNone(parse.parse_composition(None))
		self.assertIsNone(parse.parse_composition(""))


class TestCompositionIsOnlyForFabricLikeMaterials(unittest.TestCase):
	"""DP-067 / DP-080 are about fabric and filling, nothing else."""

	def test_fabric_and_fiber_get_a_composition(self):
		name = 'Polyester-Velboa-Quilted Red Dot Print-60"-200 Gsm'
		for category in (parse.FABRIC, parse.FIBER, parse.YARN, parse.FOAM):
			self.assertEqual(parse.composition(name, category), "Polyester")

	def test_everything_else_gets_none(self):
		# Real staging names. Without the gate these became "Pidilite",
		# "Be", "Black" and "Carton" - brands and stray words that RePut
		# would read as a fibre composition.
		cases = (
			("Pidilite Pigment Yellow Fine Paste P 783", parse.CONSUMABLE),
			("Be-101-45Mb/101-45% Paste", parse.CONSUMABLE),
			("Black Masterbatch", parse.CONSUMABLE),
			("Carton Master 5 Ply 40X23X30 Cm", parse.PACKING),
			('Carton Sticker-4"X4"', parse.TRIM),
			("Circle-7.25 Inch-Thick : 0.30 MM-SD 201", parse.OTHER),
		)
		for name, category in cases:
			self.assertIsNone(parse.composition(name, category), name)

	def test_unknown_category_gets_none(self):
		self.assertIsNone(parse.composition("Polyester-Velboa", None))


if __name__ == "__main__":
	unittest.main()


class TestCompositionPastACount(unittest.TestCase):
	"""Avanti names yarn count first, so the material is the second token."""

	def test_yarn_count_is_skipped(self):
		self.assertEqual(parse.parse_composition("6/1-Cotton-Sodhi-Green"), "Cotton")
		self.assertEqual(parse.parse_composition("2/10-Rpet-Cone-Natural"), "Rpet")
		self.assertEqual(
			parse.parse_composition("2/10-Cotton-Yarn-UV Clear-Orange"), "Cotton"
		)

	def test_a_leading_material_still_wins(self):
		self.assertEqual(
			parse.parse_composition('Polyester-Velboa-Quilted Red Dot-60"-200 Gsm'),
			"Polyester",
		)

	def test_measures_and_shades_are_never_taken(self):
		# Nothing here is a material, and we would rather send null than
		# "10X700 Mtr" or "Shade 52".
		self.assertIsNone(parse.parse_composition('60"-10X700 Mtr-Shade 52'))

	def test_it_scans_a_little_way_in(self):
		# Third token is still close enough to the front to trust.
		self.assertEqual(parse.parse_composition("6/1-20X30-500 Gsm-Cotton"), "Cotton")

	def test_it_gives_up_rather_than_wander(self):
		# Synthetic, to pin the limit itself: with the material only in the
		# fourth part we would be guessing, so send null and let RePut read
		# item_name, which is always sent alongside.
		self.assertEqual(parse._MAX_TOKENS, 3)
		self.assertIsNone(parse.parse_composition("X1-X2-X3-Cotton"))
		self.assertEqual(parse.parse_composition("X1-X2-Cotton-X3"), "Cotton")

	def test_yarn_composition_now_reaches_the_builder(self):
		self.assertEqual(parse.composition("6/1-Cotton-Sodhi-Green", parse.YARN), "Cotton")
		self.assertIsNone(parse.composition("6/1-Cotton-Sodhi-Green", parse.PACKING))
