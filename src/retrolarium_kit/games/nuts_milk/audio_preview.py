"""Bounded host-side APU preview for native Nuts & Milk scores and sound effects.

Score timing and timer writes follow the game's driver. PCM uses a host-side
2A03 pulse/triangle model, nonlinear channel mixer and standard output filters;
it does not run the 6502 driver. Conditional noise effects have separate auditions.
"""

from __future__ import annotations

import hashlib
import io
import math
import os
import struct
import tempfile
import wave
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from retrolarium_kit.core.authoring import AuthoringError
from retrolarium_kit.games.nuts_milk.music import (
    ALL_TRACKS,
    CODEC,
    SOURCE_POOL_SHA256,
    _note_byte,
    layout,
)
from retrolarium_kit.games.nuts_milk.preview_data import audio_parameters
from retrolarium_kit.platform.nes.sound_effects import LENGTHS as _LENGTHS
from retrolarium_kit.platform.nes.sound_effects import NOISE_PERIODS as _NOISE_PERIODS

NTSC_CPU_HZ = 1_789_773.0
NTSC_FRAME_HZ = 60.0988
SCORE_FRAMES_PER_STEP = 9
PULSE_DUTY_RATIOS = (0.125, 0.25, 0.5, 0.75)
PULSE_LENGTH = 40  # $4003/$4007 receive bit 5, selecting length-table entry 4.
TRIANGLE_LENGTH = 20  # $400B receives bit 4, selecting length-table entry 2.
TRIANGLE_SEQUENCE = tuple(range(15, -1, -1)) + tuple(range(16))
TRACK_BY_ID = {item[0]: item for item in ALL_TRACKS}
CHANNELS = {"pulse1": 0, "pulse2": 1, "triangle": 2}


class NutsMilkAudioPreviewError(AuthoringError):
    """The selected score is outside the reviewed fixed driver contract."""


def _integer(value: object, label: str, minimum: int, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise NutsMilkAudioPreviewError(f"{label} must be an integer in {minimum}..{maximum}")
    return value


def _validated_track(resource: Mapping[str, Any], track_id: str) -> dict[str, Any]:
    if (resource.get("id"), resource.get("kind"), resource.get("codec")) != (
        "music",
        "sound",
        CODEC,
    ):
        raise NutsMilkAudioPreviewError("resource identity differs from the fixed music resource")
    source_values = resource.get("source_pool")
    if not isinstance(source_values, list) or len(source_values) != 617:
        raise NutsMilkAudioPreviewError("music resource must retain its fixed 617-byte owner")
    if any(type(value) is not int or not 0 <= value <= 255 for value in source_values):
        raise NutsMilkAudioPreviewError("music resource source_pool contains an invalid byte")
    source_pool = bytes(source_values)
    if hashlib.sha256(source_pool).hexdigest() != SOURCE_POOL_SHA256:
        raise NutsMilkAudioPreviewError("music resource source_pool differs from the reviewed original")
    definition = TRACK_BY_ID.get(track_id)
    if definition is None:
        raise NutsMilkAudioPreviewError(f"unknown Nuts & Milk score {track_id!r}")
    track = next(
        (item for item in resource.get("tracks", []) if isinstance(item, dict) and item.get("id") == track_id),
        None,
    )
    if track is None:
        raise NutsMilkAudioPreviewError(f"score {track_id!r} is missing from the music resource")
    _track_name, entry, address, steps, label = definition
    legacy_bonus = track_id == "sequence-f37b" and track.get("step_count") == 191 and track.get("stride") == 1
    if legacy_bonus:
        steps = 191
    if (
        track.get("label"),
        track.get("entry_point"),
        track.get("cpu_address"),
        track.get("step_count"),
    ) != (label, entry, address, steps):
        raise NutsMilkAudioPreviewError(f"score {track_id!r} differs from its fixed driver entry")
    channels = track.get("channels")
    stride, native_lanes = layout(track_id, legacy_bonus=legacy_bonus)
    if not isinstance(channels, list) or len(channels) != len(native_lanes):
        raise NutsMilkAudioPreviewError(f"score {track_id!r} must contain all three fixed channels")
    for channel, (expected_id, lane, lane_steps, _frames, _counter) in zip(channels, native_lanes):
        if not isinstance(channel, dict) or channel.get("id") != expected_id:
            raise NutsMilkAudioPreviewError(f"score {track_id!r} channel order differs from the driver")
        if channel.get("cpu_address") != address + lane:
            raise NutsMilkAudioPreviewError(f"score {track_id!r}.{expected_id} address is fixed")
        values = channel.get("values")
        if not isinstance(values, list) or len(values) != lane_steps:
            raise NutsMilkAudioPreviewError(f"score {track_id!r}.{expected_id} must retain {steps} steps")
        for index, value in enumerate(values):
            _note_byte(value, f"{track_id}.{expected_id}[{index}]")
            source_address = address - 0xF37A + index * stride + lane
            original_value = source_pool[source_address]
            if (original_value == 0x81) != (value == 0x81):
                raise NutsMilkAudioPreviewError(
                    f"{track_id}.{expected_id}[{index}] must retain its fixed $81 hold-command type"
                )
    if legacy_bonus:
        # Validate all old editable bytes above, then audition the native lane.
        track = {
            **track,
            "step_count": 64,
            "stride": 3,
            "channels": [{**channels[0], "values": channels[0]["values"][::3]}],
        }
    return track


def _period(value: int, periods: list[int]) -> int:
    return periods[value & 0x0F] >> (value >> 4)


def _poly_blep(phase: float, phase_step: float) -> float:
    """Smooth a sampled pulse edge to reduce host-renderer aliasing."""

    if phase_step <= 0.0:
        return 0.0
    if phase < phase_step:
        position = phase / phase_step
        return position + position - position * position - 1.0
    if phase > 1.0 - phase_step:
        position = (phase - 1.0) / phase_step
        return position * position + position + position + 1.0
    return 0.0


def _pulse_dac(phase: float, phase_step: float, duty: float) -> float:
    """Return the pulse channel's unipolar 0/1 DAC level with anti-aliasing."""

    value = 1.0 if phase < duty else 0.0
    value += 0.5 * _poly_blep(phase, phase_step)
    value -= 0.5 * _poly_blep((phase - duty) % 1.0, phase_step)
    return max(0.0, min(1.0, value))


def _apu_mix(pulse1: float, pulse2: float, triangle: float, noise: float = 0.0) -> float:
    """Approximate the nonlinear NES pulse/TND DAC mixer (noise is absent)."""

    pulse_sum = pulse1 + pulse2
    pulse = 0.0 if pulse_sum == 0.0 else 95.88 / (8128.0 / pulse_sum + 100.0)
    tnd_input = triangle / 8227.0 + noise / 12241.0
    tnd = 0.0 if tnd_input == 0.0 else 159.79 / (1.0 / tnd_input + 100.0)
    return pulse + tnd


class _ApuOutputFilter:
    """Small-signal NES output high/low-pass filter approximation."""

    def __init__(self, sample_rate: int) -> None:
        self.hp90 = self._high_pass_coefficient(90.0, sample_rate)
        self.hp440 = self._high_pass_coefficient(440.0, sample_rate)
        self.lp14k = self._low_pass_coefficient(14_000.0, sample_rate)
        self.input90 = self.output90 = 0.0
        self.input440 = self.output440 = 0.0
        self.output = 0.0

    @staticmethod
    def _high_pass_coefficient(cutoff_hz: float, sample_rate: int) -> float:
        rc = 1.0 / (2.0 * math.pi * cutoff_hz)
        return rc / (rc + 1.0 / sample_rate)

    @staticmethod
    def _low_pass_coefficient(cutoff_hz: float, sample_rate: int) -> float:
        rc = 1.0 / (2.0 * math.pi * cutoff_hz)
        return (1.0 / sample_rate) / (rc + 1.0 / sample_rate)

    def process(self, sample: float) -> float:
        output90 = self.hp90 * (self.output90 + sample - self.input90)
        self.input90, self.output90 = sample, output90
        output440 = self.hp440 * (self.output440 + output90 - self.input440)
        self.input440, self.output440 = output90, output440
        self.output += self.lp14k * (output440 - self.output)
        return self.output


def _score_events(track: Mapping[str, Any], periods: list[int]) -> tuple[list[dict[str, Any]], int]:
    steps = int(track["step_count"])
    events: list[dict[str, Any]] = []
    _, native_lanes = layout(str(track["id"]))
    timings = {name: (frames, counter) for name, _offset, _steps, frames, counter in native_lanes}
    for channel in track["channels"]:
        name = str(channel["id"])
        step_frames, counter = timings[name]
        for index, value in enumerate(channel["values"]):
            if value == 0x81:
                events.append(
                    {
                        "channel": name,
                        "step": index,
                        "command": "hold",
                        "timer_write": False,
                        "pulse_phase_reset": False,
                        "game_frame": (index + 1) * step_frames - counter,
                    }
                )
                continue
            period = _period(value, periods)
            divider = 32 if name == "triangle" else 16
            events.append(
                {
                    "channel": name,
                    "step": index,
                    "game_frame": (index + 1) * step_frames - counter,
                    "command": "pitch",
                    "score_byte": value,
                    "period": period,
                    "timer_hz": NTSC_CPU_HZ / (divider * (period + 1)),
                    "register_low": period & 0xFF,
                    "register_high": ((period >> 8) | (0x10 if name == "triangle" else 0x20)) & 0xFF,
                    "timer_write": True,
                    "pulse_phase_reset": name in ("pulse1", "pulse2"),
                    "length_reload": TRIANGLE_LENGTH if name == "triangle" else PULSE_LENGTH,
                }
            )
    events.sort(
        key=lambda item: (
            item.get("game_frame", (item["step"] + 1) * SCORE_FRAMES_PER_STEP),
            item["channel"],
        )
    )
    return events, steps


def render_track_pcm(
    resource: Mapping[str, Any], track_id: str, *, native_preview: Mapping[str, Any], sample_rate: int = 44_100
) -> tuple[bytes, dict[str, Any]]:
    """Return mono signed-16 PCM and an exact score-to-register-write trace."""

    rate = _integer(sample_rate, "sample_rate", 8_000, 96_000)
    if track_id.startswith("noise-"):
        return _render_noise_pcm(track_id, native_preview, rate)
    track = _validated_track(resource, track_id)
    audio = audio_parameters(native_preview)
    periods = audio["base_periods"]
    controls = audio["pulse_controls"]
    events, steps = _score_events(track, periods)
    _, native_lanes = layout(track_id)
    timings = {name: (step_frames, counter) for name, _offset, _steps, step_frames, counter in native_lanes}
    frames = max((count + 1) * step_frames - counter for _name, _offset, count, step_frames, counter in native_lanes)
    sample_count = round(frames * rate / NTSC_FRAME_HZ)
    if sample_count > round(40.0 * rate):
        raise NutsMilkAudioPreviewError("fixed score exceeds the 40-second preview limit")

    lane_events: dict[str, dict[int, int]] = {name: {} for name in CHANNELS}
    for channel in track["channels"]:
        name = str(channel["id"])
        for index, value in enumerate(channel["values"]):
            if value != 0x81:
                lane_events[name][round(((index + 1) * timings[name][0] - timings[name][1]) * rate / NTSC_FRAME_HZ)] = (
                    value
                )

    period = {name: 0 for name in CHANNELS}
    phase = {name: 0.0 for name in CHANNELS}
    length = {name: 0 for name in CHANNELS}
    envelope = {"pulse1": 0, "pulse2": 0}
    envelope_divider = {"pulse1": 0, "pulse2": 0}
    envelope_start = {"pulse1": False, "pulse2": False}
    triangle_linear = 0
    triangle_reload = False
    samples = bytearray()
    quarter_accumulator = 0.0
    half_accumulator = 0.0
    envelope_period = {name: control & 0x0F for name, control in controls.items()}
    triangle_dac = TRIANGLE_SEQUENCE[0] if any(lane["id"] == "triangle" for lane in track["channels"]) else 0
    output_filter = _ApuOutputFilter(rate)
    sweep = 0
    if track_id in ("effect-f591", "effect-f594", "effect-f599", "effect-f5da"):
        sweep = audio["effect_sweeps"]["pulse2"]
    elif track_id == "effect-f597":
        sweep = audio["effect_sweeps"]["pulse2-alt"]
    sweep_divider = 0

    for sample_index in range(sample_count):
        for name, lane in lane_events.items():
            value = lane.get(sample_index)
            if value is not None:
                period[name] = _period(value, periods)
                length[name] = TRIANGLE_LENGTH if name == "triangle" else PULSE_LENGTH
                if name == "triangle":
                    triangle_reload = True
                else:
                    # The driver's $4003/$4007 high-timer write restarts the pulse sequencer.
                    phase[name] = 0.0
                    envelope_start[name] = True

        quarter_accumulator += 240.0 / rate
        while quarter_accumulator >= 1.0:
            quarter_accumulator -= 1.0
            for name in ("pulse1", "pulse2"):
                if envelope_start[name]:
                    envelope_start[name] = False
                    envelope[name] = 15
                    envelope_divider[name] = envelope_period[name]
                elif envelope_divider[name] == 0:
                    envelope_divider[name] = envelope_period[name]
                    if envelope[name] > 0:
                        envelope[name] -= 1
                    elif controls[name] & 0x20:
                        envelope[name] = 15
                else:
                    envelope_divider[name] -= 1
            if triangle_reload:
                triangle_linear = audio["triangle_linear_reload"]
                triangle_reload = False
            elif triangle_linear > 0:
                triangle_linear -= 1

        half_accumulator += 120.0 / rate
        while half_accumulator >= 1.0:
            half_accumulator -= 1.0
            for name in CHANNELS:
                halt = controls.get(name, 0) & 0x20 if name != "triangle" else 0
                if length[name] > 0 and not halt:
                    length[name] -= 1
            if sweep & 0x80 and sweep & 7:
                if sweep_divider == 0:
                    sweep_divider = (sweep >> 4) & 7
                    delta = period["pulse2"] >> (sweep & 7)
                    target = period["pulse2"] + (-delta if sweep & 8 else delta)
                    if 8 <= target <= 0x7FF:
                        period["pulse2"] = target
                    else:
                        length["pulse2"] = 0
                else:
                    sweep_divider -= 1

        pulse_levels = {"pulse1": 0.0, "pulse2": 0.0}
        for name in ("pulse1", "pulse2"):
            current_period = period[name]
            if current_period:
                frequency = NTSC_CPU_HZ / (16.0 * (current_period + 1))
                phase_step = frequency / rate
                control = controls[name]
                duty = PULSE_DUTY_RATIOS[(control >> 6) & 0x03]
                if length[name] > 0 and 8 <= current_period <= 0x7FF:
                    volume = control & 15 if control & 0x10 else envelope[name]
                    pulse_levels[name] = _pulse_dac(phase[name], phase_step, duty) * volume
                phase[name] = math.fmod(phase[name] + phase_step, 1.0)

        current_period = period["triangle"]
        if current_period:
            frequency = NTSC_CPU_HZ / (32.0 * (current_period + 1))
            if length["triangle"] > 0 and triangle_linear > 0:
                phase["triangle"] = math.fmod(phase["triangle"] + frequency / rate, 1.0)
                step = int(phase["triangle"] * len(TRIANGLE_SEQUENCE)) & 31
                triangle_dac = TRIANGLE_SEQUENCE[step]

        mixed = _apu_mix(pulse_levels["pulse1"], pulse_levels["pulse2"], float(triangle_dac))
        # Map the nonlinear DAC range to a useful normalized preview level.
        filtered = output_filter.process(mixed * 1.35)
        samples.extend(struct.pack("<h", round(max(-1.0, min(1.0, filtered)) * 32767)))

    trace = {
        "track": track_id,
        "driver_entry": track["entry_point"],
        "stream_cpu_address": track["cpu_address"],
        "steps": steps,
        "game_frames": frames,
        "frame_rate_hz": NTSC_FRAME_HZ,
        "initial_silence_frames": min(
            step_frames - counter for _name, _offset, _count, step_frames, counter in native_lanes
        ),
        "apu_register_init": {
            "$4015": "0F",
            "$4000": f"{controls['pulse1']:02X}",
            "$4001": "00",
            "$4004": f"{controls['pulse2']:02X}",
            "$4005": f"{sweep:02X}",
            "$4008": f"{audio['triangle_linear_reload']:02X}",
        },
        "events": events,
        "audio_model": "host-side 2A03 pulse/triangle DAC model with nonlinear NES mixer, anti-aliased pulse edges and HP90/HP440/LP14k output filters",
        "omitted_runtime_audio": "conditional noise effects from Func_B00_F2A4; device-specific analog tolerances and exact frame-sequencer start phase",
    }
    return bytes(samples), trace


def _render_noise_pcm(track_id: str, native_preview: Mapping[str, Any], rate: int) -> tuple[bytes, dict[str, Any]]:
    audio = audio_parameters(native_preview)
    try:
        index = int(track_id.removeprefix("noise-"))
        if not 0 <= index < 3:
            raise ValueError()
        register = audio["noise_periods"][index]
        control, length_register = audio["noise_control"], audio["noise_length"]
    except (ValueError, KeyError, TypeError) as error:
        raise NutsMilkAudioPreviewError("noise effect is absent from the extracted native metadata") from error
    envelope, divider, length = 15, control & 15, _LENGTHS[length_register >> 3]
    shift, clocks, quarter, half = 1, 0.0, 0.0, 0.0
    samples = bytearray()
    output_filter = _ApuOutputFilter(rate)
    active_samples = 0
    for _ in range(round(1.6 * rate)):
        clocks += NTSC_CPU_HZ / (_NOISE_PERIODS[register & 15] * rate)
        while clocks >= 1:
            clocks -= 1
            feedback = (shift ^ (shift >> (6 if register & 0x80 else 1))) & 1
            shift = (shift >> 1) | (feedback << 14)
        quarter += 240.0 / rate
        if quarter >= 1:
            quarter -= 1
            if divider:
                divider -= 1
            else:
                divider = control & 15
                if envelope:
                    envelope -= 1
                elif control & 0x20:
                    envelope = 15
        half += 120.0 / rate
        if half >= 1:
            half -= 1
            if length and not control & 0x20:
                length -= 1
        level = (control & 15 if control & 0x10 else envelope) if length and not shift & 1 else 0
        active_samples += level > 0
        value = output_filter.process(_apu_mix(0, 0, 0, level) * 1.35)
        samples.extend(struct.pack("<h", round(max(-1.0, min(1.0, value)) * 32767)))
    return bytes(samples), {
        "track": track_id,
        "driver_entry": "$F2A4",
        "game_frames": 96,
        "audio_model": "host-side 2A03 noise LFSR, envelope, length counter and nonlinear NES mixer",
        "active_samples": active_samples,
        "events": [
            {
                "channel": "noise",
                "register_period": register,
                "register_control": control,
                "register_length": length_register,
            }
        ],
        "omitted_runtime_audio": "Game-event triggering is auditioned separately from score streams",
    }


def render_nuts_milk_track_wav(
    resource: Mapping[str, Any],
    track_id: str,
    output: Path,
    *,
    native_preview: Mapping[str, Any],
    sample_rate: int = 44_100,
) -> dict[str, Any]:
    """Render the current in-memory music resource to a deterministic PCM WAV."""

    if resource.get("codec") != CODEC:
        raise NutsMilkAudioPreviewError(f"music resource must use {CODEC}")
    pcm, trace = render_track_pcm(resource, track_id, native_preview=native_preview, sample_rate=sample_rate)
    container = io.BytesIO()
    with wave.open(container, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(sample_rate)
        target.writeframes(pcm)
    payload = container.getvalue()
    destination = Path(output).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(dir=destination.parent, prefix=f".{destination.name}.", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, destination)
    finally:
        Path(temporary_name).unlink(missing_ok=True)
    return {
        "schema": "retrolarium.audio-preview",
        "schema_version": 1,
        "engine": CODEC,
        "resource": resource.get("id"),
        "track": track_id,
        "sample_rate": sample_rate,
        "channels": 1,
        "sample_format": "PCM signed 16-bit little-endian",
        "frames": len(pcm) // 2,
        "duration_seconds": len(pcm) / 2 / sample_rate,
        "output": str(destination),
        "size": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "trace": trace,
    }
