"""Placement edits against a miniature assembly tree, without an assembler."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from retrolarium_kit.games.alien_soldier import levels, objects
from retrolarium_kit.platform.megadrive.asl import SourceTree


class PlacementTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "src/data").mkdir(parents=True)
        (self.root / levels.PADDING).write_text(" org $1FFFFF\nLastByte: dc.b $FF\n")
        (self.root / levels.RECORD_SOURCE).parent.mkdir()
        (self.root / levels.RECORD_SOURCE).write_text(
            "".join(
                f"Room{i}: dc.w 0\n dc.l {name}\n dc.w 0\n dc.b 0,0\n dc.w 0,0,0,0,0,0,0\n dc.b 0,0\n dc.l Colors\n"
                for i, name in enumerate(("A", "B", "Shared", "Shared"))
            )
        )
        self.binary = bytes.fromhex("0020 0010 0004 0000 c680 cf80")
        (self.root / "objects.bin").write_bytes(self.binary)
        (self.root / "src/main.s").write_text(
            f' include "{levels.RECORD_SOURCE}"\n'
            f"{levels.HANDLERS}: dc.l None,Enemy\n"
            f"{levels.INITIALIZERS}: dc.w Init-Base\n"
            "Init:\n lea Room0(pc),a0\n"
            "Shared: dc.w $7FFF\n"
            "A: dc.w 8,16,5,0,$C680,$CF80\n"
            'AfterSpawnList: binclude "objects.bin"\n'
            "AfterSpawnList_End:\n"
            'B: binclude "objects.bin"\n'
            "B_End:\n"
            "StopSpawnList: dc.w $7FFF\n"
            f' include "{levels.PADDING}"\n'
        )
        self.tree = SourceTree(self.root)
        self.doc = levels.export(self.tree)
        self.lists = self.doc["spawn_lists"]
        self.first = self.lists[0]["placements"][0]
        self.assertEqual(len(self.doc["records"]), 4)
        domain = patch.object(levels, "_domains", return_value={})
        domain.start()
        self.addCleanup(domain.stop)

    def save(self):
        levels.apply(self.tree, self.doc)
        return self.tree.save()

    def test_unchanged_and_cancelled_edits_leave_sources_alone(self):
        self.lists[0]["placements"].append(self.first.copy())
        self.lists[0]["placements"].pop()
        self.assertEqual(self.save(), [])

    def test_same_size_stays_in_place(self):
        self.first["x"] = 9
        self.assertEqual(self.save(), ["src/main.s"])
        self.assertEqual(levels.export(SourceTree(self.root)), self.doc)

    def test_resize_moves_entire_chain_in_physical_order(self):
        self.lists[0]["placements"].clear()
        self.lists[1]["placements"].append(self.first)
        self.assertEqual(self.save(), [levels.PADDING, "src/main.s"])
        fresh = SourceTree(self.root)
        self.assertEqual(levels.export(fresh), self.doc)
        labels = fresh.labels_in(levels.PADDING)
        self.assertEqual(
            [x for x in labels if not x.endswith("_End")][1:5], ["A", "AfterSpawnList", "B", "StopSpawnList"]
        )
        self.assertEqual(fresh.data("AfterSpawnList"), self.binary)
        self.assertEqual(fresh.data("StopSpawnList"), b"\x7f\xff")
        self.assertEqual((self.root / "objects.bin").read_bytes(), self.binary)

    def test_split_an_empty_alias_for_one_record(self):
        self.doc["records"][2]["placements"] = [self.first]
        self.save()
        fresh = SourceTree(self.root)
        records = levels.records(fresh)
        self.assertEqual(records["Room3"]["spawn_list"], "Shared")
        self.assertEqual(fresh.data("Shared"), b"\x7f\xff")
        self.assertEqual(fresh.data(records["Room2"]["spawn_list"]), fresh.data("A") + b"\x7f\xff")

    def test_cannot_populate_shared_list_directly(self):
        self.lists[2]["placements"].append(self.first)
        with self.assertRaisesRegex(levels.LevelError, "individual stage"):
            self.save()

    def test_invalid_placement_and_termination_are_rejected(self):
        for key, value in (("x", 0x7FFF), ("type", 7), ("type", 12), ("slot_first", 1), ("parameter", True)):
            with self.subTest(key=key), self.assertRaises(levels.LevelError):
                self.lists[0]["placements"] = [{**self.first, key: value}]
                self.save()
        self.lists[0]["placements"] = [self.first]
        self.lists[0]["terminated"] = True
        with self.assertRaisesRegex(levels.LevelError, "terminator"):
            self.save()

    def previews(self, **fields):
        path = self.root / objects.ART
        path.parent.mkdir(exist_ok=True)
        recipe = {"record": "Room0", "handlers": {"$4": "Enemy"}, **fields}
        path.write_text(json.dumps({"schema": objects.ART_SCHEMA, "schema_version": 1, "placement_previews": [recipe]}))
        return objects.placement_previews(
            self.tree, {"Part": {"mappings": [{"pieces": []}]}}, {"Part": {"attribute": 89}}
        )["$4"]

    def test_preview_recipes_resolve_source_labels_and_keep_mapping_links(self):
        self.assertEqual(objects.placement_previews(self.tree, {}, {}), {})
        marker = [-8, -8]
        single = {"attribute": "$4003", "size": 5, "x": -8, "y": -8}
        direct = self.previews(single=single)
        self.assertEqual(direct["single"]["attributes"], 0x4003)
        self.assertNotIn("marker", direct)
        self.assertEqual(self.previews(single=single, marker=marker)["marker"], marker)
        self.assertEqual(self.previews(pattern_table="A", marker=marker)["patterns"], list(self.binary[-2:]))
        self.assertEqual(self.previews(region=[32, 64, 96, 32], marker=marker)["region"], [32, 64, 96, 32])
        placed = self.previews(parts=[["Part", 0, 2], ["Part", -10, 5]], marker=marker)
        self.assertEqual(placed["stage"], 0)
        self.assertEqual(placed["parts"][1], {"block": "Part", "attribute": 89, "x": -10, "y": 5})

    def test_invalid_placement_art_stops_export(self):
        for recipe in (
            {"record": "missing"},
            {"handlers": {"$4": "Unknown"}},
            {"handlers": {"$0": "Enemy"}},
            {"marker": [True, 0]},
            {"parts": [["Missing", 0, 0]]},
            {"parts": []},
            {"region": [0, 0, 65, 32]},
            {"region": [0, 0, 1024, 64]},
            {"pattern_table": "Missing"},
            {"single": {"attribute": "$7FF", "size": 5, "x": 0, "y": 0}},
            {"unknown": True},
        ):
            with self.subTest(recipe=recipe), self.assertRaises(objects.ObjectError):
                fields = {"marker": [0, 0], **recipe}
                if recipe.keys() & {"record", "handlers", "marker"}:
                    fields["parts"] = [["Part", 0, 0]]
                self.previews(**fields)

    def test_capacity_includes_neighbours(self):
        self.lists[0]["placements"].append(self.first)
        with patch.object(levels, "POOL_LIMIT", 24), self.assertRaisesRegex(levels.LevelError, "tail"):
            self.save()
