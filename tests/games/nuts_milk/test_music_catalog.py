"""Synthetic native catalog/alias/cadence regressions, without ROM data."""

from __future__ import annotations

import hashlib
import unittest
from unittest.mock import patch

from retrolarium_kit.core.authoring import ResourceSpec
from retrolarium_kit.games.nuts_milk import audio_preview, music
from retrolarium_kit.platform.nes.resources import NesResourceError


def fixture():
    pool = bytearray([0x14] * music.POOL_SIZE)
    for definition in music.ALL_TRACKS:
        stride, lanes = music.layout(definition[0])
        for _name, offset, count, _frames, _counter in lanes:
            pool[definition[2] - music.POOL_CPU_START + offset + count * stride] = 0
    spec = ResourceSpec(
        "music",
        "sound",
        music.CODEC,
        "fixed",
        {"file_offset": music.POOL_FILE_OFFSET, "size": music.POOL_SIZE, "cpu_start": music.POOL_CPU_START},
    )
    with patch.object(music, "SOURCE_POOL_SHA256", hashlib.sha256(pool).hexdigest()):
        doc = music._decode(bytes(music.POOL_FILE_OFFSET) + pool, spec)
    return bytes(pool), doc


def preview():
    return {
        "audio": {
            "base_periods": [900 + i * 19 for i in range(12)],
            "pulse_controls": {"pulse1": 0x92, "pulse2": 0x94},
            "triangle_linear_reload": 48,
            "effect_sweeps": {"pulse2": 0x9B, "pulse2-alt": 0xA2},
            "noise_periods": [2, 5, 9],
            "noise_control": 9,
            "noise_length": 0x48,
        }
    }


class MusicCatalogTests(unittest.TestCase):
    def test_expanded_catalog_preserves_owner_and_merges_alias_edits(self):
        pool, doc = fixture()
        digest = hashlib.sha256(pool).hexdigest()
        with patch.object(music, "SOURCE_POOL_SHA256", digest):
            self.assertEqual(music.resolve_pool(doc), pool)
            title = next(t for t in doc["tracks"] if t["id"] == "sequence-f37a")
            suffix = next(t for t in doc["tracks"] if t["id"] == "sequence-f3da")
            title["channels"][0]["values"][32] = 0x15
            edited = music.resolve_pool(doc)
            self.assertEqual([i for i, (a, b) in enumerate(zip(pool, edited)) if a != b], [0x60])
            suffix["channels"][0]["values"][0] = 0x16
            with self.assertRaisesRegex(NesResourceError, "conflicting"):
                music.resolve_pool(doc)

    def test_bonus_uses_second_title_lane_and_preserves_legacy_documents(self):
        pool, doc = fixture()
        bonus_definition = next(d for d in music.ALL_TRACKS if d[0] == "sequence-f37b")
        title = next(t for t in doc["tracks"] if t["id"] == "sequence-f37a")
        bonus = next(t for t in doc["tracks"] if t["id"] == "sequence-f37b")
        self.assertEqual((bonus["step_count"], bonus["stride"]), (64, 3))
        self.assertEqual(bonus["channels"][0]["values"], title["channels"][1]["values"])
        bonus_index = doc["tracks"].index(bonus)
        doc["tracks"][bonus_index] = music.track_document(pool, bonus_definition, legacy_bonus=True)
        legacy = doc["tracks"][bonus_index]
        legacy["channels"][0]["values"][1] = 0x15  # old adjacent owner byte
        legacy["channels"][0]["values"][3] = 0x16  # native bonus note 1
        digest = hashlib.sha256(pool).hexdigest()
        with patch.object(music, "SOURCE_POOL_SHA256", digest):
            edited = music.resolve_pool(doc)
        self.assertEqual([i for i, (a, b) in enumerate(zip(pool, edited)) if a != b], [2, 4])
        with patch.object(audio_preview, "SOURCE_POOL_SHA256", digest):
            _, trace = audio_preview.render_track_pcm(doc, "sequence-f37b", native_preview=preview(), sample_rate=8000)
        self.assertEqual(trace["game_frames"], 585)
        events = trace["events"]
        self.assertEqual(len(events), 64)
        self.assertEqual({e["channel"] for e in events}, {"triangle"})
        self.assertEqual(events[1]["period"], preview()["audio"]["base_periods"][6] >> 1)

    def test_single_pulse_effect_uses_native_counter_and_lane(self):
        pool, doc = fixture()
        with patch.object(audio_preview, "SOURCE_POOL_SHA256", hashlib.sha256(pool).hexdigest()):
            pcm, trace = audio_preview.render_track_pcm(doc, "effect-f591", native_preview=preview(), sample_rate=8000)
        self.assertTrue(any(pcm))
        self.assertEqual({e["channel"] for e in trace["events"]}, {"pulse2"})
        self.assertEqual(trace["events"][0]["game_frame"], 1)
        self.assertEqual(trace["initial_silence_frames"], 1)

    def test_three_noise_effects_produce_distinct_non_silent_pcm(self):
        outputs = []
        for i in range(3):
            pcm, trace = audio_preview.render_track_pcm({}, f"noise-{i}", native_preview=preview(), sample_rate=8000)
            self.assertGreater(trace["active_samples"], 0)
            outputs.append(hashlib.sha256(pcm).hexdigest())
        self.assertEqual(len(set(outputs)), 3)
