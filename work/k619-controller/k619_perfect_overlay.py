"""K619 Perfect Overlay: dim always-on RGB plus reactive rainbow waves.

The app uses the same volatile 382-byte direct-RGB channel as the official
Redragon music visualizer. It never reads, writes, or flashes keyboard firmware.
"""

from __future__ import annotations

import argparse
import colorsys
import ctypes
import json
import logging
import math
import os
import re
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import pystray
from PIL import Image, ImageDraw

from k619_protocol import (
    LED_SLOTS,
    direct_profile_report,
    make_frame,
    open_collection,
    profile_set_report,
    read_profile,
    send_feature,
)
from codex_turn_watcher import CodexTurnWatcher
from raw_keyboard import RawKeyboardListener
from audio_visualizer import AudioSpectrumCapture


APP_NAME = "K619 Perfect Overlay"
APP_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "K619PerfectOverlay"
CONFIG_PATH = APP_DIR / "config.json"
RESTORE_PATH = APP_DIR / "restore-profile.bin"
LOG_PATH = APP_DIR / "controller.log"
CODEX_SIGNAL_PATH = APP_DIR / "codex-turn-complete.signal"
CODEX_START_SIGNAL_PATH = APP_DIR / "codex-turn-start.signal"
DRIVER_CFG = Path(r"C:\Program Files (x86)\Redragon K619-RGB\Cfg.ini")
CREATE_NO_WINDOW = 0x08000000

DEFAULT_CONFIG = {
    "visual_mode": "rain",
    "base_intensity": 18,
    "reaction_intensity": 255,
    "idle_wave_enabled": True,
    "idle_wave_speed": 0.28,
    "idle_wave_length_columns": 8.0,
    "idle_wave_contrast": 0.45,
    "idle_rain_enabled": True,
    "idle_rain_delay_ms": 1100,
    "idle_rain_speed_rows_per_second": 3.8,
    "idle_rain_drop_count": 14,
    "idle_rain_trail_rows": 2.2,
    "idle_rain_width_columns": 0.72,
    "idle_rain_intensity": 150,
    "idle_rain_gap_rows": 3.5,
    "idle_rain_hue_speed": 0.018,
    "audio_visualizer_band_count": 20,
    "audio_visualizer_intensity": 235,
    "audio_visualizer_sensitivity": 1.15,
    "audio_visualizer_floor_db": -58.0,
    "audio_visualizer_ceiling_db": -16.0,
    "audio_visualizer_noise_gate_db": -60.0,
    "audio_visualizer_bass_equalization_db": -10.0,
    "audio_visualizer_treble_equalization_db": 14.0,
    "audio_visualizer_min_frequency": 45.0,
    "audio_visualizer_max_frequency": 16000.0,
    "audio_visualizer_attack": 0.72,
    "audio_visualizer_release": 0.22,
    "audio_visualizer_sample_rate": 48000,
    "audio_visualizer_block_size": 2048,
    "directional_audio_intensity": 255,
    "directional_audio_left_color": [0, 100, 255],
    "directional_audio_right_color": [255, 35, 0],
    "directional_audio_side_reach": 0.64,
    "directional_audio_floor_db": -55.0,
    "directional_audio_ceiling_db": -12.0,
    "directional_audio_sensitivity": 1.25,
    "directional_audio_attack": 0.86,
    "directional_audio_release": 0.14,
    "standby_led_off_enabled": True,
    "standby_led_off_minutes": 3.0,
    "standby_audio_threshold": 0.04,
    "effect_duration_ms": 1700,
    "wave_speed_columns_per_second": 12.0,
    "wave_width_columns": 1.6,
    "recent_key_enabled": True,
    "recent_key_duration_ms": 5000,
    "recent_key_transition_ms": 1800,
    "recent_key_intensity": 160,
    "recent_key_color": [255, 255, 255],
    "key_hold_repeat_enabled": True,
    "key_hold_repeat_delay_ms": 350,
    "key_hold_repeat_interval_ms": 350,
    "codex_notification_enabled": True,
    "codex_notification_flashes": 3,
    "codex_notification_on_ms": 180,
    "codex_notification_off_ms": 160,
    "codex_notification_color": [255, 255, 255],
    "codex_thinking_enabled": True,
    "codex_thinking_step_ms": 120,
    "codex_thinking_fill_color": [90, 0, 0],
    "codex_thinking_head_color": [255, 0, 0],
    "fps": 30,
    "rainbow_offset": 0.64,
}


def message_box(text: str, title: str = APP_NAME, flags: int = 0x40) -> None:
    ctypes.windll.user32.MessageBoxW(None, text, title, flags)


def process_is_running(image_name: str) -> bool:
    completed = subprocess.run(
        ["tasklist", "/FI", f"IMAGENAME eq {image_name}", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        creationflags=CREATE_NO_WINDOW,
        check=False,
    )
    return any(line.lower().startswith(f'"{image_name.lower()}"') for line in completed.stdout.splitlines())


def acquire_single_instance():
    kernel32 = ctypes.windll.kernel32
    kernel32.SetLastError(0)
    handle = kernel32.CreateMutexW(None, False, "Local\\K619PerfectOverlay")
    if not handle:
        raise ctypes.WinError()
    if kernel32.GetLastError() == 183:
        kernel32.CloseHandle(handle)
        return None
    return handle


def find_computer_use_notifier() -> Path | None:
    runtime_root = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "OpenAI" / "Codex" / "runtimes" / "cua_node"
    candidates = list(
        runtime_root.glob(
            "*/bin/node_modules/@oai/sky/bin/windows/codex-computer-use.exe"
        )
    )
    if not candidates:
        return None
    return max(candidates, key=lambda path: path.stat().st_mtime_ns)


def handle_codex_notification(payload: str | None) -> int:
    """Signal the RGB controller and preserve Codex's existing notifier."""
    should_flash = True
    if payload:
        try:
            event = json.loads(payload)
            should_flash = event.get("type") == "agent-turn-complete"
        except (json.JSONDecodeError, AttributeError):
            # The only currently supported notify event is turn completion.
            # Still flash if a Windows argument parser altered the JSON text.
            should_flash = True

    if should_flash:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        CODEX_SIGNAL_PATH.write_text(str(time.time_ns()), encoding="ascii")

    notifier = find_computer_use_notifier()
    if notifier is not None:
        command = [str(notifier), "turn-ended"]
        if payload:
            command.append(payload)
        try:
            subprocess.Popen(command, creationflags=CREATE_NO_WINDOW)
        except OSError:
            logging.exception("Could not forward Codex's computer-use notification")
    return 0


def handle_codex_start() -> int:
    """Signal that a root Codex turn has started processing a user prompt."""
    APP_DIR.mkdir(parents=True, exist_ok=True)
    CODEX_START_SIGNAL_PATH.write_text(str(time.time_ns()), encoding="ascii")
    return 0


def load_config() -> dict:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    if not CONFIG_PATH.exists():
        CONFIG_PATH.write_text(json.dumps(DEFAULT_CONFIG, indent=2), encoding="utf-8")
        return DEFAULT_CONFIG.copy()
    saved_config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    config_changed = False
    # Migrate the original, slower default while preserving any other custom
    # value the user may already have chosen.
    if saved_config.get("idle_wave_speed") == 0.18:
        saved_config["idle_wave_speed"] = DEFAULT_CONFIG["idle_wave_speed"]
        config_changed = True
    if (
        saved_config.get("audio_visualizer_bass_equalization_db") == -6.0
        and saved_config.get("audio_visualizer_treble_equalization_db") == 10.0
    ):
        saved_config["audio_visualizer_bass_equalization_db"] = -10.0
        saved_config["audio_visualizer_treble_equalization_db"] = 14.0
        config_changed = True
    config = DEFAULT_CONFIG.copy()
    config.update(saved_config)
    if config.get("visual_mode") not in ("rain", "audio", "directional"):
        config["visual_mode"] = "rain"
        config_changed = True
    if config_changed or config != saved_config:
        CONFIG_PATH.write_text(json.dumps(config, indent=2), encoding="utf-8")
    return config


def save_config(config: dict) -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(config, indent=2), encoding="utf-8")


def load_keymap(
    path: Path = DRIVER_CFG,
) -> tuple[dict[int, int], set[int], dict[int, tuple[float, float]]]:
    if not path.exists():
        raise FileNotFoundError(f"Redragon driver configuration was not found: {path}")
    vk_to_slot: dict[int, int] = {}
    active_slots: set[int] = set()
    pixel_positions: dict[int, tuple[float, float]] = {}
    pattern = re.compile(r"^K\d+=(.+)$", re.IGNORECASE)
    for raw_line in path.read_text(encoding="latin-1").splitlines():
        match = pattern.match(raw_line.strip())
        if not match:
            continue
        fields = [item.strip() for item in match.group(1).split(",")]
        if len(fields) < 9:
            continue
        virtual_key = int(fields[5], 0)
        light_slot = int(fields[7], 0)
        if 0 <= light_slot < LED_SLOTS:
            active_slots.add(light_slot)
            left, top, right, bottom = (int(fields[index], 0) for index in range(4))
            pixel_positions[light_slot] = ((left + right) / 2.0, (top + bottom) / 2.0)
            if virtual_key not in (0xFA, 0xFD):  # Fn and vendor numpad Enter code.
                vk_to_slot.setdefault(virtual_key, light_slot)
    if len(active_slots) < 100:
        raise RuntimeError(f"Only {len(active_slots)} K619 LED slots were discovered")
    if active_slots != pixel_positions.keys():
        raise RuntimeError("Some K619 LED slots do not have physical coordinates")

    # The driver's drawing uses roughly 26 pixels per key. Normalizing to that
    # pitch keeps the existing speed/width configuration expressed in keys,
    # while correctly locating every ABNT2 key and every non-standard keycap.
    pitch = 25.75
    min_x = min(position[0] for position in pixel_positions.values())
    min_y = min(position[1] for position in pixel_positions.values())
    slot_positions = {
        slot: ((x - min_x) / pitch, (y - min_y) / pitch)
        for slot, (x, y) in pixel_positions.items()
    }
    return vk_to_slot, active_slots, slot_positions


@dataclass(slots=True)
class Pulse:
    slot: int
    started: float
    hue: float


@dataclass(frozen=True, slots=True)
class RainDrop:
    column: float
    phase: float
    speed_factor: float
    hue: float


class K619Controller:
    def __init__(self, config: dict):
        self.config = config
        self.vk_to_slot, self.active_slots, self.slot_positions = load_keymap()
        self.query_device = None
        self.profile_device = None
        self.frame_device = None
        self.original_profile: bytes | None = None
        self.stop_event = threading.Event()
        self.paused = threading.Event()
        self.lock = threading.Lock()
        self.pulses: deque[Pulse] = deque()
        self.recent_key_times: dict[int, float] = {}
        self.down_keys: set[int] = set()
        self.held_next_repeat: dict[int, float] = {}
        self.listener: RawKeyboardListener | None = None
        self.codex_turn_watcher: CodexTurnWatcher | None = None
        self.audio_capture: AudioSpectrumCapture | None = None
        self.render_thread: threading.Thread | None = None
        self.last_error: Exception | None = None
        self.hue_counter = 0
        self.last_keyboard_activity = time.monotonic()
        self.last_visual_activity = self.last_keyboard_activity
        self.standby_leds_off = False
        self.min_column = min(column for column, _row in self.slot_positions.values())
        self.max_column = max(column for column, _row in self.slot_positions.values())
        self.min_row = min(row for _column, row in self.slot_positions.values())
        self.max_row = max(row for _column, row in self.slot_positions.values())
        drop_count = max(3, min(32, int(self.config["idle_rain_drop_count"])))
        column_step = (self.max_column - self.min_column) / drop_count
        self.rain_drops = [
            RainDrop(
                column=self.min_column
                + (index + 0.5) * column_step
                + ((((index * 37) % 17) / 16.0) - 0.5) * min(0.55, column_step * 0.6),
                phase=(index * 0.61803398875) % 1.0,
                speed_factor=0.82 + 0.36 * ((index * 0.41421356237) % 1.0),
                hue=(float(self.config["rainbow_offset"]) + index * 0.137) % 1.0,
            )
            for index in range(drop_count)
        ]
        self.codex_notification_started: float | None = None
        self.codex_thinking_started: float | None = None
        # Follow the complete physical top row: Esc, F1 ... F12, then the
        # three navigation keys at the right edge of the K619.
        loading_virtual_keys = [
            0x1B,
            *range(0x70, 0x7C),
            0x2C,  # Print Screen
            0x91,  # Scroll Lock
            0x13,  # Pause
        ]
        self.codex_loading_slots = [
            self.vk_to_slot[virtual_key]
            for virtual_key in loading_virtual_keys
            if virtual_key in self.vk_to_slot
        ]
        if len(self.codex_loading_slots) != len(loading_virtual_keys):
            raise RuntimeError("The Codex loading top row is incomplete")
        self.next_codex_signal_check = 0.0
        try:
            self.codex_signal_mtime_ns = CODEX_SIGNAL_PATH.stat().st_mtime_ns
        except FileNotFoundError:
            self.codex_signal_mtime_ns = 0
        try:
            self.codex_start_signal_mtime_ns = CODEX_START_SIGNAL_PATH.stat().st_mtime_ns
        except FileNotFoundError:
            self.codex_start_signal_mtime_ns = 0

    def open(self) -> None:
        self.query_device = open_collection(5)
        self.profile_device = open_collection(6)
        self.frame_device = open_collection(8)

        if RESTORE_PATH.exists():
            cached = RESTORE_PATH.read_bytes()
            if cached[:3] == bytes.fromhex("0683c6"):
                logging.warning("Restoring profile left by an interrupted previous session")
                send_feature(self.profile_device, bytes(profile_set_report(cached)))
                time.sleep(0.05)
            RESTORE_PATH.unlink(missing_ok=True)

        self.original_profile = read_profile(self.query_device, self.profile_device)
        RESTORE_PATH.write_bytes(self.original_profile)
        send_feature(self.profile_device, direct_profile_report(self.original_profile, brightness=9))
        self.send_frame(self.base_frame(time.monotonic()))

    def close(self) -> None:
        self.stop_event.set()
        with self.lock:
            audio_capture = self.audio_capture
            self.audio_capture = None
        if audio_capture is not None:
            audio_capture.stop()
        if self.codex_turn_watcher is not None:
            self.codex_turn_watcher.stop()
            self.codex_turn_watcher.join(timeout=2.0)
        if self.listener is not None:
            self.listener.stop()
            self.listener.join(timeout=2.0)
        if self.render_thread is not None and self.render_thread.is_alive():
            self.render_thread.join(timeout=2.0)

        try:
            if self.profile_device is not None and self.original_profile is not None:
                send_feature(self.profile_device, bytes(profile_set_report(self.original_profile)))
                time.sleep(0.03)
                RESTORE_PATH.unlink(missing_ok=True)
        finally:
            self.close_hid_devices()

    def close_hid_devices(self) -> None:
        for attribute in ("frame_device", "profile_device", "query_device"):
            device = getattr(self, attribute)
            if device is not None:
                try:
                    device.close()
                except Exception:
                    logging.exception("Error while closing HID device")
                finally:
                    setattr(self, attribute, None)

    def reconnect_hid_devices(self, failed_frame: list[tuple[int, int, int]]) -> bool:
        """Recover from USB reset/suspend without leaving a dead tray process."""
        self.close_hid_devices()
        retry_delay = 0.5
        attempt = 0
        while not self.stop_event.is_set():
            attempt += 1
            new_query = None
            new_profile = None
            new_frame = None
            try:
                new_frame = open_collection(8)
                # Probe the smaller frame channel first. On a suspended K619,
                # a 382-byte failure returns promptly, while the 1032-byte
                # profile call can block inside Windows for several minutes.
                send_feature(new_frame, make_frame(failed_frame))
                new_query = open_collection(5)
                new_profile = open_collection(6)
                if self.original_profile is None:
                    raise RuntimeError("The original K619 profile is unavailable for reconnect")
                send_feature(
                    new_profile,
                    direct_profile_report(self.original_profile, brightness=9),
                )
                # Reapply the desired frame because setting direct mode can
                # briefly replace the probe frame with the onboard profile.
                send_feature(new_frame, make_frame(failed_frame))
                self.query_device = new_query
                self.profile_device = new_profile
                self.frame_device = new_frame
                logging.info("K619 USB lighting connection recovered after %d attempt(s)", attempt)
                return True
            except Exception as error:
                for device in (new_frame, new_profile, new_query):
                    if device is not None:
                        try:
                            device.close()
                        except Exception:
                            pass
                if attempt == 1 or attempt % 12 == 0:
                    logging.warning(
                        "K619 USB reconnect attempt %d failed: %s",
                        attempt,
                        error,
                    )
                self.stop_event.wait(retry_delay)
                retry_delay = min(5.0, retry_delay * 1.5)
        return False

    def base_color(self, slot: int, now: float) -> tuple[int, int, int]:
        column, row = self.slot_positions[slot]
        base_intensity = max(1, min(255, int(self.config["base_intensity"])))
        if bool(self.config["idle_wave_enabled"]):
            speed = float(self.config["idle_wave_speed"])
            wavelength = max(2.0, float(self.config["idle_wave_length_columns"]))
            contrast = max(0.0, min(0.9, float(self.config["idle_wave_contrast"])))
            travel = now * speed
            phase = math.tau * (column / wavelength - travel)
            # Keep every key lit: the trough never reaches zero, while the
            # crest remains within the deliberately dim base intensity.
            level = 1.0 - contrast * (0.5 - 0.5 * math.sin(phase))
            hue = (
                float(self.config["rainbow_offset"])
                + column / 25.0
                + row / 95.0
                - travel * 0.72
            ) % 1.0
            value = base_intensity * level / 255.0
        else:
            hue = (float(self.config["rainbow_offset"]) + column / 25.0 + row / 95.0) % 1.0
            value = base_intensity / 255.0
        red, green, blue = colorsys.hsv_to_rgb(hue, 0.92, value)
        return round(red * 255), round(green * 255), round(blue * 255)

    def base_frame(self, now: float) -> list[tuple[int, int, int]]:
        frame = [(0, 0, 0)] * LED_SLOTS
        for slot in self.active_slots:
            frame[slot] = self.base_color(slot, now)
        return frame

    def idle_rain_active(self, now: float) -> bool:
        if not bool(self.config["idle_rain_enabled"]):
            return False
        delay = max(0.0, float(self.config["idle_rain_delay_ms"]) / 1000.0)
        with self.lock:
            return not self.down_keys and now - self.last_keyboard_activity >= delay

    def apply_idle_rain(self, frame: list[tuple[int, int, int]], now: float) -> None:
        if not self.idle_rain_active(now):
            return

        speed = max(0.2, float(self.config["idle_rain_speed_rows_per_second"]))
        trail_length = max(0.4, float(self.config["idle_rain_trail_rows"]))
        width = max(0.2, float(self.config["idle_rain_width_columns"]))
        peak = max(1, min(255, int(self.config["idle_rain_intensity"])))
        gap = max(0.5, float(self.config["idle_rain_gap_rows"]))
        hue_speed = float(self.config["idle_rain_hue_speed"])
        cycle_height = (self.max_row - self.min_row) + trail_length + gap + 1.0

        for drop in self.rain_drops:
            travel = now * speed * drop.speed_factor + drop.phase * cycle_height
            cycle_index = math.floor(travel / cycle_height)
            head_row = self.min_row - 0.6 + travel % cycle_height
            hue = (drop.hue + now * hue_speed + cycle_index * 0.113) % 1.0

            for slot in self.active_slots:
                column, row = self.slot_positions[slot]
                horizontal_distance = abs(column - drop.column)
                if horizontal_distance > width * 1.8:
                    continue

                distance_behind_head = head_row - row
                if distance_behind_head < -0.65 or distance_behind_head > trail_length * 2.6:
                    continue

                head = math.exp(-((distance_behind_head / 0.42) ** 2))
                trail = math.exp(-max(0.0, distance_behind_head) * 1.55 / trail_length)
                horizontal = math.exp(-2.0 * (horizontal_distance / width) ** 2)
                intensity = max(head, trail * 0.78) * horizontal
                if intensity < 0.025:
                    continue

                value = min(1.0, intensity * peak / 255.0)
                red, green, blue = colorsys.hsv_to_rgb(hue, 0.96, value)
                overlay = (round(red * 255), round(green * 255), round(blue * 255))
                base = frame[slot]
                frame[slot] = tuple(max(base[channel], overlay[channel]) for channel in range(3))

    def current_visual_mode(self) -> str:
        with self.lock:
            return str(self.config.get("visual_mode", "rain"))

    def create_audio_capture(self) -> AudioSpectrumCapture:
        return AudioSpectrumCapture(
            band_count=max(4, min(32, int(self.config["audio_visualizer_band_count"]))),
            sample_rate=int(self.config["audio_visualizer_sample_rate"]),
            block_size=int(self.config["audio_visualizer_block_size"]),
            minimum_frequency=float(self.config["audio_visualizer_min_frequency"]),
            maximum_frequency=float(self.config["audio_visualizer_max_frequency"]),
            floor_db=float(self.config["audio_visualizer_floor_db"]),
            ceiling_db=float(self.config["audio_visualizer_ceiling_db"]),
            noise_gate_db=float(self.config["audio_visualizer_noise_gate_db"]),
            bass_equalization_db=float(self.config["audio_visualizer_bass_equalization_db"]),
            treble_equalization_db=float(self.config["audio_visualizer_treble_equalization_db"]),
            sensitivity=float(self.config["audio_visualizer_sensitivity"]),
            attack=float(self.config["audio_visualizer_attack"]),
            release=float(self.config["audio_visualizer_release"]),
            directional_floor_db=float(self.config["directional_audio_floor_db"]),
            directional_ceiling_db=float(self.config["directional_audio_ceiling_db"]),
            directional_sensitivity=float(self.config["directional_audio_sensitivity"]),
            directional_attack=float(self.config["directional_audio_attack"]),
            directional_release=float(self.config["directional_audio_release"]),
        )

    def set_visual_mode(self, mode: str, *, persist: bool = True) -> None:
        if mode not in ("rain", "audio", "directional"):
            raise ValueError(f"Unknown visual mode: {mode}")

        capture_to_stop: AudioSpectrumCapture | None = None
        if mode in ("audio", "directional"):
            with self.lock:
                existing_capture = self.audio_capture
            if existing_capture is None:
                new_capture = self.create_audio_capture()
                # Resolve the Windows output and open the capture thread before
                # committing the menu selection, so a device error leaves the
                # previous effect selected and working.
                new_capture.start()
                logging.info("Audio visualizer capturing: %s", new_capture.device_name)
                with self.lock:
                    self.audio_capture = new_capture
        else:
            with self.lock:
                capture_to_stop = self.audio_capture
                self.audio_capture = None

        with self.lock:
            self.config["visual_mode"] = mode
            self.last_visual_activity = time.monotonic()
            config_snapshot = self.config.copy()
        if capture_to_stop is not None:
            capture_to_stop.stop()
        if persist:
            save_config(config_snapshot)

    def apply_audio_visualizer(self, frame: list[tuple[int, int, int]], now: float) -> None:
        with self.lock:
            capture = self.audio_capture
        if capture is None:
            return
        levels = capture.levels()
        if not levels:
            return

        band_count = len(levels)
        column_span = max(1.0, self.max_column - self.min_column)
        row_span = max(1.0, self.max_row - self.min_row + 0.7)
        peak = max(1, min(255, int(self.config["audio_visualizer_intensity"])))

        for slot in self.active_slots:
            column, row = self.slot_positions[slot]
            horizontal = max(0.0, min(0.9999, (column - self.min_column) / column_span))
            band = min(band_count - 1, int(horizontal * band_count))
            level = levels[band]
            if level < 0.015:
                continue

            height = level * row_span
            distance_from_bottom = self.max_row - row
            edge = max(0.0, min(1.0, (height - distance_from_bottom + 0.55) / 0.7))
            if edge <= 0.0:
                continue

            intensity = edge * (0.32 + 0.68 * level)
            hue = (0.01 + horizontal * 0.79 + now * 0.018) % 1.0
            value = min(1.0, intensity * peak / 255.0)
            red, green, blue = colorsys.hsv_to_rgb(hue, 0.96, value)
            overlay = (round(red * 255), round(green * 255), round(blue * 255))
            base = frame[slot]
            frame[slot] = tuple(max(base[channel], overlay[channel]) for channel in range(3))

    def apply_directional_audio(self, frame: list[tuple[int, int, int]]) -> None:
        with self.lock:
            capture = self.audio_capture
        if capture is None:
            return
        left_level, right_level = capture.directional_levels()
        if max(left_level, right_level) < 0.01:
            return

        peak = max(1, min(255, int(self.config["directional_audio_intensity"])))
        left_color = self.configured_rgb(self.config["directional_audio_left_color"])
        right_color = self.configured_rgb(self.config["directional_audio_right_color"])
        reach = max(0.51, min(1.0, float(self.config["directional_audio_side_reach"])))
        column_span = max(1.0, self.max_column - self.min_column)

        for slot in self.active_slots:
            column, _row = self.slot_positions[slot]
            horizontal = max(0.0, min(1.0, (column - self.min_column) / column_span))
            left_weight = max(0.0, (reach - horizontal) / reach) ** 0.55
            right_weight = max(0.0, (horizontal - (1.0 - reach)) / reach) ** 0.55
            left_energy = left_level * left_weight
            right_energy = right_level * right_weight
            intensity = max(left_energy, right_energy)
            if intensity < 0.015:
                continue

            total_energy = left_energy + right_energy
            mixed_color = tuple(
                round(
                    (left_color[channel] * left_energy + right_color[channel] * right_energy)
                    / total_energy
                )
                for channel in range(3)
            )
            scale = min(1.0, intensity * peak / 255.0)
            overlay = tuple(round(channel * scale) for channel in mixed_color)
            base = frame[slot]
            frame[slot] = tuple(max(base[channel], overlay[channel]) for channel in range(3))

    def append_pulse_locked(self, slot: int, started: float) -> None:
        hue = (self.hue_counter * 0.091 + slot / LED_SLOTS) % 1.0
        self.hue_counter += 1
        self.pulses.append(Pulse(slot=slot, started=started, hue=hue))
        self.recent_key_times[slot] = started

    def apply_recent_key_indicators(
        self, frame: list[tuple[int, int, int]], now: float
    ) -> None:
        """Mark recently typed keys, then blend them back into the live base effect."""
        if not bool(self.config["recent_key_enabled"]):
            with self.lock:
                self.recent_key_times.clear()
            return

        duration = max(0.1, float(self.config["recent_key_duration_ms"]) / 1000.0)
        transition = max(
            0.05,
            min(duration, float(self.config["recent_key_transition_ms"]) / 1000.0),
        )
        intensity = max(1, min(255, int(self.config["recent_key_intensity"])))
        configured_color = self.configured_rgb(self.config["recent_key_color"])
        indicator = tuple(round(channel * intensity / 255.0) for channel in configured_color)

        with self.lock:
            expired = [
                slot
                for slot, started in self.recent_key_times.items()
                if now - started >= duration
            ]
            for slot in expired:
                self.recent_key_times.pop(slot, None)
            recent_keys = list(self.recent_key_times.items())

        for slot, started in recent_keys:
            remaining = duration - (now - started)
            if remaining <= 0:
                continue
            if remaining >= transition:
                strength = 1.0
            else:
                # Smoothstep avoids a visible jump at either end of the fade.
                linear = max(0.0, min(1.0, remaining / transition))
                strength = linear * linear * (3.0 - 2.0 * linear)
            base = frame[slot]
            frame[slot] = tuple(
                round(base[channel] * (1.0 - strength) + indicator[channel] * strength)
                for channel in range(3)
            )

    def trigger_slot(self, slot: int, now: float | None = None) -> None:
        started = time.monotonic() if now is None else now
        with self.lock:
            self.append_pulse_locked(slot, started)

    def on_press(self, virtual_key: int) -> None:
        now = time.monotonic()
        slot = self.vk_to_slot.get(virtual_key)
        with self.lock:
            self.last_keyboard_activity = now
            self.last_visual_activity = now
            if virtual_key in self.down_keys:
                # Ignore the operating system's typematic key-down messages;
                # the controller schedules a stable visual repeat itself.
                return
            self.down_keys.add(virtual_key)
            if slot is not None:
                delay = max(0.05, float(self.config["key_hold_repeat_delay_ms"]) / 1000.0)
                self.held_next_repeat[virtual_key] = now + delay
        if slot is not None and not self.paused.is_set():
            self.trigger_slot(slot, now)

    def on_release(self, virtual_key: int) -> None:
        now = time.monotonic()
        with self.lock:
            self.last_keyboard_activity = now
            self.last_visual_activity = now
            self.down_keys.discard(virtual_key)
            self.held_next_repeat.pop(virtual_key, None)

    def queue_held_key_repeats(self, now: float) -> None:
        if not bool(self.config["key_hold_repeat_enabled"]) or self.paused.is_set():
            return
        interval = max(0.08, float(self.config["key_hold_repeat_interval_ms"]) / 1000.0)
        with self.lock:
            for virtual_key, next_repeat in list(self.held_next_repeat.items()):
                if virtual_key not in self.down_keys:
                    self.held_next_repeat.pop(virtual_key, None)
                    continue
                if now < next_repeat:
                    continue
                slot = self.vk_to_slot.get(virtual_key)
                if slot is not None:
                    self.append_pulse_locked(slot, now)
                    self.last_keyboard_activity = now
                    self.last_visual_activity = now
                # Reschedule from the current frame so a temporary rendering
                # delay cannot release a burst of many animations at once.
                self.held_next_repeat[virtual_key] = now + interval

    def trigger_codex_notification(self, now: float | None = None) -> None:
        started = time.monotonic() if now is None else now
        self.codex_thinking_started = None
        self.codex_notification_started = started
        with self.lock:
            self.last_visual_activity = started

    def trigger_codex_thinking(self, now: float | None = None) -> None:
        if bool(self.config["codex_thinking_enabled"]):
            started = time.monotonic() if now is None else now
            self.codex_thinking_started = started
            with self.lock:
                self.last_visual_activity = started

    def poll_codex_signals(self, now: float) -> None:
        if now < self.next_codex_signal_check:
            return
        self.next_codex_signal_check = now + 0.05

        try:
            start_modified = CODEX_START_SIGNAL_PATH.stat().st_mtime_ns
        except FileNotFoundError:
            start_modified = 0
        if start_modified != self.codex_start_signal_mtime_ns:
            self.codex_start_signal_mtime_ns = start_modified
            if start_modified:
                self.trigger_codex_thinking(now)

        try:
            modified = CODEX_SIGNAL_PATH.stat().st_mtime_ns
        except FileNotFoundError:
            modified = 0
        if modified != self.codex_signal_mtime_ns:
            self.codex_signal_mtime_ns = modified
            if modified:
                self.codex_thinking_started = None
                if bool(self.config["codex_notification_enabled"]):
                    self.trigger_codex_notification(now)

    @staticmethod
    def configured_rgb(value) -> tuple[int, int, int]:
        channels = list(value)
        while len(channels) < 3:
            channels.append(0)
        return tuple(max(0, min(255, int(channel))) for channel in channels[:3])

    def apply_codex_thinking(self, frame: list[tuple[int, int, int]], now: float) -> None:
        self.poll_codex_signals(now)
        if self.codex_thinking_started is None:
            return
        elapsed = max(0.0, now - self.codex_thinking_started)
        step_time = max(0.05, float(self.config["codex_thinking_step_ms"]) / 1000.0)
        phase = int(elapsed / step_time) % (len(self.codex_loading_slots) + 2)
        fill = self.configured_rgb(self.config["codex_thinking_fill_color"])
        head = self.configured_rgb(self.config["codex_thinking_head_color"])

        if phase < len(self.codex_loading_slots):
            for index, slot in enumerate(self.codex_loading_slots[: phase + 1]):
                frame[slot] = head if index == phase else fill
        elif phase == len(self.codex_loading_slots):
            for slot in self.codex_loading_slots:
                frame[slot] = fill

    def codex_notification_is_on(self, now: float) -> bool:
        self.poll_codex_signals(now)
        if self.codex_notification_started is None:
            return False

        flashes = max(1, int(self.config["codex_notification_flashes"]))
        on_time = max(0.04, float(self.config["codex_notification_on_ms"]) / 1000.0)
        off_time = max(0.04, float(self.config["codex_notification_off_ms"]) / 1000.0)
        elapsed = now - self.codex_notification_started
        total = flashes * on_time + (flashes - 1) * off_time
        if elapsed < 0:
            return False
        if elapsed >= total:
            self.codex_notification_started = None
            return False
        return elapsed % (on_time + off_time) < on_time

    def update_standby_state(self, now: float) -> bool:
        """Return whether all LEDs should be off after genuine inactivity."""
        self.poll_codex_signals(now)
        mode = self.current_visual_mode()
        with self.lock:
            capture = self.audio_capture
            keyboard_active = bool(self.down_keys)
            codex_active = (
                self.codex_thinking_started is not None
                or self.codex_notification_started is not None
            )

        audio_active = False
        if mode in ("audio", "directional") and capture is not None:
            threshold = max(0.0, min(1.0, float(self.config["standby_audio_threshold"])))
            audio_active = max(capture.directional_levels()) >= threshold

        if keyboard_active or codex_active or audio_active:
            with self.lock:
                self.last_visual_activity = now

        enabled = bool(self.config["standby_led_off_enabled"])
        timeout = max(1.0, float(self.config["standby_led_off_minutes"]) * 60.0)
        with self.lock:
            should_turn_off = enabled and now - self.last_visual_activity >= timeout
            state_changed = should_turn_off != self.standby_leds_off
            self.standby_leds_off = should_turn_off
        if state_changed:
            if should_turn_off:
                logging.info("Keyboard LEDs entered standby after %.1f minutes", timeout / 60.0)
            else:
                logging.info("Keyboard LEDs woke from standby")
        return should_turn_off

    def render(self, now: float) -> list[tuple[int, int, int]]:
        if self.update_standby_state(now):
            return [(0, 0, 0)] * LED_SLOTS
        frame = self.base_frame(now)
        visual_mode = self.current_visual_mode()
        if visual_mode == "audio":
            self.apply_audio_visualizer(frame, now)
        elif visual_mode == "directional":
            self.apply_directional_audio(frame)
        else:
            self.apply_idle_rain(frame, now)
        self.queue_held_key_repeats(now)
        duration = float(self.config["effect_duration_ms"]) / 1000.0
        speed = float(self.config["wave_speed_columns_per_second"])
        width = max(0.2, float(self.config["wave_width_columns"]))
        peak = max(1, min(255, int(self.config["reaction_intensity"])))

        with self.lock:
            while self.pulses and now - self.pulses[0].started > duration:
                self.pulses.popleft()
            pulses = list(self.pulses)

        for pulse in pulses:
            elapsed = now - pulse.started
            if elapsed < 0 or elapsed > duration:
                continue
            progress = elapsed / duration
            origin_column, origin_row = self.slot_positions[pulse.slot]
            radius = elapsed * speed
            fade = (1.0 - progress) ** 0.55

            for slot in self.active_slots:
                column, row = self.slot_positions[slot]
                # Physical radial distance makes the pulse expand from the
                # pressed key in every direction, including diagonals.
                distance = math.hypot(column - origin_column, row - origin_row)
                wave = math.exp(-((distance - radius) / width) ** 2) * fade
                key_flash = 0.0
                if slot == pulse.slot:
                    key_flash = math.exp(-elapsed * 9.0)
                intensity = max(wave, key_flash)
                if intensity < 0.025:
                    continue

                hue = (pulse.hue + distance * 0.047 + row * 0.018 + elapsed * 0.32) % 1.0
                value = min(1.0, intensity * peak / 255.0)
                red, green, blue = colorsys.hsv_to_rgb(hue, 0.96, value)
                overlay = (round(red * 255), round(green * 255), round(blue * 255))
                base = frame[slot]
                frame[slot] = tuple(max(base[i], overlay[i]) for i in range(3))

        self.apply_recent_key_indicators(frame, now)
        self.apply_codex_thinking(frame, now)
        if self.codex_notification_is_on(now):
            notification_color = self.configured_rgb(self.config["codex_notification_color"])
            for slot in self.active_slots:
                frame[slot] = notification_color
        return frame

    def send_frame(self, frame: list[tuple[int, int, int]]) -> None:
        if self.frame_device is None:
            raise RuntimeError("Frame device is not open")
        send_feature(self.frame_device, make_frame(frame))

    def render_loop(self) -> None:
        frame_period = 1.0 / max(10, min(60, int(self.config["fps"])))
        deadline = time.monotonic()
        last_sent_frame: list[tuple[int, int, int]] | None = None
        try:
            while not self.stop_event.is_set():
                frame = self.render(time.monotonic())
                # Entering standby sends one black frame. Identical black
                # frames are then suppressed until an actual wake source is
                # detected, preventing hundreds of thousands of unnecessary
                # feature reports from eventually wedging the USB interface.
                if self.standby_leds_off and frame == last_sent_frame:
                    self.stop_event.wait(0.1)
                    deadline = time.monotonic()
                    continue
                try:
                    self.send_frame(frame)
                    last_sent_frame = frame
                except OSError as error:
                    logging.warning(
                        "K619 RGB frame failed; starting automatic USB recovery: %s",
                        error,
                    )
                    if not self.reconnect_hid_devices(frame):
                        break
                    last_sent_frame = frame
                    deadline = time.monotonic()
                deadline += frame_period
                delay = deadline - time.monotonic()
                if delay > 0:
                    self.stop_event.wait(delay)
                else:
                    deadline = time.monotonic()
        except Exception as error:
            self.last_error = error
            logging.exception("RGB render loop failed")
            self.stop_event.set()

    def start(self) -> None:
        visual_mode = self.current_visual_mode()
        if visual_mode in ("audio", "directional"):
            try:
                self.set_visual_mode(visual_mode, persist=False)
            except Exception:
                logging.exception("Could not restore the audio visualizer; falling back to RGB rain")
                self.set_visual_mode("rain")
        self.listener = RawKeyboardListener(on_press=self.on_press, on_release=self.on_release)
        self.listener.start()
        self.codex_turn_watcher = CodexTurnWatcher(
            on_turn_start=lambda _turn_id: self.trigger_codex_thinking()
        )
        self.codex_turn_watcher.start()
        self.render_thread = threading.Thread(target=self.render_loop, name="K619RGB", daemon=True)
        self.render_thread.start()

    def set_paused(self, paused: bool) -> None:
        now = time.monotonic()
        if paused:
            self.paused.set()
            with self.lock:
                self.pulses.clear()
                self.recent_key_times.clear()
                self.last_visual_activity = now
        else:
            self.paused.clear()
            with self.lock:
                self.last_visual_activity = now


def tray_image() -> Image.Image:
    image = Image.new("RGBA", (64, 64), (18, 18, 18, 255))
    draw = ImageDraw.Draw(image)
    for radius, color in ((27, (100, 20, 255, 255)), (20, (0, 210, 255, 255)), (13, (255, 40, 90, 255))):
        box = (32 - radius, 32 - radius, 32 + radius, 32 + radius)
        draw.arc(box, 205, 335, fill=color, width=5)
    draw.ellipse((27, 27, 37, 37), fill=(255, 255, 255, 255))
    return image


def run_demo(controller: K619Controller) -> None:
    controller.start()
    for slot in (0, 21, 44, 65, 89, 121):
        controller.trigger_slot(slot)
        time.sleep(0.35)
    time.sleep(1.2)


def run_tray(controller: K619Controller) -> None:
    controller.start()

    def toggle(icon, _item):
        controller.set_paused(not controller.paused.is_set())
        icon.update_menu()

    def exit_app(icon, _item):
        controller.stop_event.set()
        icon.stop()

    def select_rain(icon, _item):
        controller.set_visual_mode("rain")
        icon.update_menu()

    def select_audio(icon, _item):
        try:
            controller.set_visual_mode("audio")
        except Exception as error:
            logging.exception("Could not select the audio visualizer")
            message_box(
                "Não foi possível capturar o áudio de saída do Windows.\n\n"
                f"Detalhes: {error}",
                flags=0x10,
            )
        icon.update_menu()

    def select_directional(icon, _item):
        try:
            controller.set_visual_mode("directional")
        except Exception as error:
            logging.exception("Could not select directional game audio")
            message_box(
                "Não foi possível capturar os canais direcionais do Windows.\n\n"
                f"Detalhes: {error}",
                flags=0x10,
            )
        icon.update_menu()

    menu = pystray.Menu(
        pystray.MenuItem(
            "Chuva RGB",
            select_rain,
            checked=lambda _item: controller.current_visual_mode() == "rain",
            radio=True,
        ),
        pystray.MenuItem(
            "Visualizador de áudio",
            select_audio,
            checked=lambda _item: controller.current_visual_mode() == "audio",
            radio=True,
        ),
        pystray.MenuItem(
            "Áudio direcional (jogos)",
            select_directional,
            checked=lambda _item: controller.current_visual_mode() == "directional",
            radio=True,
        ),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(
            "Pausar reações",
            toggle,
            checked=lambda _item: controller.paused.is_set(),
        ),
        pystray.MenuItem("Sair e restaurar Perfeito", exit_app),
    )
    icon = pystray.Icon("K619PerfectOverlay", tray_image(), APP_NAME, menu)
    icon.run()


def restore_only() -> int:
    if not RESTORE_PATH.exists():
        print("No interrupted-session profile was found.")
        return 0
    profile = RESTORE_PATH.read_bytes()
    device = open_collection(6)
    try:
        send_feature(device, bytes(profile_set_report(profile)))
        RESTORE_PATH.unlink(missing_ok=True)
    finally:
        device.close()
    print("Stored K619 profile restored.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--demo", action="store_true", help="Run a short automatic wave demo")
    parser.add_argument("--restore-only", action="store_true", help="Restore a profile left by an interrupted run")
    parser.add_argument("--codex-notify", action="store_true", help="Handle a Codex turn-complete event")
    parser.add_argument("--codex-start", action="store_true", help="Handle a Codex user-prompt event")
    parser.add_argument("notification_payload", nargs="?")
    args = parser.parse_args()

    APP_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=LOG_PATH,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    if args.restore_only:
        return restore_only()
    if args.codex_notify:
        return handle_codex_notification(args.notification_payload)
    if args.codex_start:
        return handle_codex_start()

    mutex = acquire_single_instance()
    if mutex is None:
        if not args.demo:
            message_box("O K619 Perfect Overlay já está em execução.", flags=0x30)
        return 2

    if process_is_running("KeyboardDrv.exe"):
        if not args.demo:
            message_box(
                "Feche completamente o software oficial Redragon K619-RGB antes de iniciar "
                "o Perfect Overlay. Os dois programas não podem controlar a iluminação ao mesmo tempo.",
                flags=0x30,
            )
        ctypes.windll.kernel32.CloseHandle(mutex)
        return 2

    config = load_config()
    controller = K619Controller(config)
    try:
        controller.open()
        if args.demo:
            run_demo(controller)
        else:
            run_tray(controller)
    except Exception as error:
        logging.exception("K619 Perfect Overlay failed")
        if not args.demo:
            message_box(
                "Não foi possível iniciar o controlador. Feche o software oficial da Redragon "
                f"e tente novamente.\n\nDetalhes: {error}",
                flags=0x10,
            )
        else:
            raise
    finally:
        controller.close()
        ctypes.windll.kernel32.CloseHandle(mutex)

    if controller.last_error is not None:
        if not args.demo:
            message_box(f"O controle RGB foi interrompido:\n\n{controller.last_error}", flags=0x10)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
