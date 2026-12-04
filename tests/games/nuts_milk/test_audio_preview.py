from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from retrolarium_kit.games.nuts_milk import audio_preview
from retrolarium_kit.games.nuts_milk.music import TRACKS


def fixture_resource() -> dict[str, object]:
    track_id, entry, address, steps, label = TRACKS[0]
    pool = bytearray(617)
    values = [0x14] * steps
    channels = []
    for channel_index, channel_id in enumerate(("pulse1", "pulse2", "triangle")):
        channels.append(
            {
                "id": channel_id,
                "cpu_address": address + channel_index,
                "values": list(values),
            }
        )
    return {
        "id": "music",
        "kind": "sound",
        "codec": "nuts-milk.audio-score.v1",
        "source_pool": list(pool),
        "tracks": [
            {
                "id": track_id,
                "label": label,
                "entry_point": entry,
                "cpu_address": address,
                "step_count": steps,
                "channels": channels,
            }
        ],
    }


def fixture_preview() -> dict[str, object]:
    # Deliberately synthetic registers/periods, not an extracted game table.
    return {
        "audio": {
            "base_periods": [800 + 31 * i for i in range(12)],
            "pulse_controls": {"pulse1": 0x9A, "pulse2": 0x97},
            "triangle_linear_reload": 48,
        }
    }


class NutsMilkAudioPreviewTests(unittest.TestCase):
    def test_timer_trace_pcm_and_unsaved_pitch_change(self) -> None:
        resource = fixture_resource()
        pool = bytes(resource["source_pool"])
        track_id = str(resource["tracks"][0]["id"])
        with patch.object(audio_preview, "SOURCE_POOL_SHA256", hashlib.sha256(pool).hexdigest()):
            original_pcm, original_trace = audio_preview.render_track_pcm(
                resource, track_id, native_preview=fixture_preview(), sample_rate=8_000
            )
        self.assertEqual(original_trace["game_frames"], 288)
        self.assertEqual(original_trace["initial_silence_frames"], 9)
        pulse_event = next(
            item for item in original_trace["events"] if item["channel"] == "pulse1" and item["step"] == 0
        )
        self.assertEqual(pulse_event["game_frame"], 9)
        self.assertEqual(pulse_event["period"], fixture_preview()["audio"]["base_periods"][4] >> 1)
        self.assertTrue(pulse_event["pulse_phase_reset"])
        triangle_event = next(
            item for item in original_trace["events"] if item["channel"] == "triangle" and item["step"] == 0
        )
        self.assertFalse(triangle_event["pulse_phase_reset"])
        self.assertIn("nonlinear NES mixer", original_trace["audio_model"])
        self.assertIn("HP90/HP440/LP14k", original_trace["audio_model"])

        edited = fixture_resource()
        edited_hash = hashlib.sha256(bytes(edited["source_pool"])).hexdigest()
        edited["tracks"][0]["channels"][0]["values"][0] = 0x15
        with patch.object(audio_preview, "SOURCE_POOL_SHA256", edited_hash):
            edited_pcm, edited_trace = audio_preview.render_track_pcm(
                edited, track_id, native_preview=fixture_preview(), sample_rate=8_000
            )
        changed_event = next(
            item for item in edited_trace["events"] if item["channel"] == "pulse1" and item["step"] == 0
        )
        self.assertEqual(changed_event["period"], fixture_preview()["audio"]["base_periods"][5] >> 1)
        self.assertNotEqual(original_pcm, edited_pcm)

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "preview.wav"
            with patch.object(audio_preview, "SOURCE_POOL_SHA256", edited_hash):
                report = audio_preview.render_nuts_milk_track_wav(
                    edited, track_id, output, native_preview=fixture_preview(), sample_rate=8_000
                )
            self.assertEqual(report["frames"], len(edited_pcm) // 2)
            with wave.open(str(output), "rb") as wav:
                self.assertEqual(wav.getnchannels(), 1)
                self.assertEqual(wav.getsampwidth(), 2)
                self.assertEqual(wav.getframerate(), 8_000)
                self.assertEqual(wav.getnframes(), len(edited_pcm) // 2)
                self.assertGreater(max(wav.readframes(wav.getnframes())), 0)

    def test_hold_is_not_a_timer_write(self) -> None:
        resource = fixture_resource()
        pool = bytearray(resource["source_pool"])
        track = resource["tracks"][0]
        lane = 0
        step = 1
        source_offset = track["cpu_address"] - 0xF37A + step * 3 + lane
        pool[source_offset] = 0x81
        resource["source_pool"] = list(pool)
        expected_hash = hashlib.sha256(bytes(pool)).hexdigest()
        track["channels"][0]["values"][step] = 0x81
        with patch.object(audio_preview, "SOURCE_POOL_SHA256", expected_hash):
            hold_pcm, trace = audio_preview.render_track_pcm(
                resource, track["id"], native_preview=fixture_preview(), sample_rate=8_000
            )
        hold = next(item for item in trace["events"] if item["channel"] == "pulse1" and item["step"] == step)
        self.assertEqual(hold["command"], "hold")
        self.assertFalse(hold["timer_write"])
        self.assertFalse(hold["pulse_phase_reset"])

        note_resource = fixture_resource()
        note_pool = bytearray(note_resource["source_pool"])
        note_pool[source_offset] = 0x14
        note_resource["source_pool"] = list(note_pool)
        note_hash = hashlib.sha256(bytes(note_pool)).hexdigest()
        note_resource["tracks"][0]["channels"][0]["values"][step] = 0x14
        with patch.object(audio_preview, "SOURCE_POOL_SHA256", note_hash):
            note_pcm, note_trace = audio_preview.render_track_pcm(
                note_resource, track["id"], native_preview=fixture_preview(), sample_rate=8_000
            )
        pitch = next(item for item in note_trace["events"] if item["channel"] == "pulse1" and item["step"] == step)
        self.assertTrue(pitch["timer_write"])
        self.assertTrue(pitch["pulse_phase_reset"])
        self.assertNotEqual(note_pcm, hold_pcm)

    def test_nes_mixer_is_nonlinear_and_triangle_dac_holds_zero_turnaround(self) -> None:
        one_pulse = audio_preview._apu_mix(15.0, 0.0, 0.0)
        two_pulses = audio_preview._apu_mix(15.0, 15.0, 0.0)
        self.assertGreater(two_pulses, one_pulse)
        self.assertLess(two_pulses, one_pulse * 2.0)
        self.assertEqual(audio_preview.TRIANGLE_SEQUENCE[15:17], (0, 0))
        self.assertEqual(audio_preview.TRIANGLE_SEQUENCE[-1], 15)


if __name__ == "__main__":
    unittest.main()
