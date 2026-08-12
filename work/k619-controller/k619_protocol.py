"""Minimal, firmware-safe HID protocol helpers for the Redragon Horus K619.

Only volatile RGB streaming and profile reports captured from the official
driver are used. No bootloader or firmware commands are implemented here.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Iterable

import hid


VID = 0x258A
PID = 0x0049
DIRECT_HEADER = bytes.fromhex("080a7a01")
LED_SLOTS = 126
FRAME_SIZE = len(DIRECT_HEADER) + LED_SLOTS * 3
PROFILE_REPORT_SIZE = 1032
PROFILE_QUERY = bytes.fromhex("0583c600000000")


def _device_collections() -> list[dict]:
    # The K619 normally exposes the profile and frame reports on vendor pages,
    # but after a Windows USB reset report ID 5 can be enumerated on usage page
    # 0x02 instead. The report descriptor is the authoritative identifier.
    return list(hid.enumerate(VID, PID))


def open_collection(report_id: int) -> hid.device:
    for info in _device_collections():
        device = hid.device()
        device.open_path(info["path"])
        descriptor = bytes(device.get_report_descriptor())
        if bytes((0x85, report_id)) in descriptor:
            return device
        device.close()
    raise RuntimeError(f"K619 HID collection for report ID {report_id} was not found")


def send_feature(device: hid.device, report: bytes) -> None:
    sent = device.send_feature_report(report)
    if sent != len(report):
        raise OSError(f"Incomplete HID feature report: sent {sent} of {len(report)} bytes")


def read_profile(query_device: hid.device, profile_device: hid.device) -> bytes:
    """Read the current onboard profile without changing it."""
    send_feature(query_device, PROFILE_QUERY)
    time.sleep(0.02)
    response = bytes(profile_device.get_feature_report(6, PROFILE_REPORT_SIZE))
    if len(response) < 64 or response[:3] != bytes.fromhex("0683c6"):
        raise OSError(f"Unexpected K619 profile response ({len(response)} bytes)")
    return response


def profile_set_report(response: bytes) -> bytearray:
    """Convert a read-profile response into the driver's 1032-byte set form."""
    report = bytearray(PROFILE_REPORT_SIZE)
    report[: len(response)] = response
    report[1] = 0x03
    return report


def direct_profile_report(response: bytes, brightness: int = 9) -> bytes:
    if not 0 <= brightness <= 9:
        raise ValueError("Brightness must be in the range 0..9")
    report = profile_set_report(response)
    report[21] = 0  # PC-driven/direct mode used by the official music visualizer.
    report[39] = ord(str(brightness))
    return bytes(report)


def load_reports(capture: Path, prefix: str) -> list[bytes]:
    reports: list[bytes] = []
    with capture.open("r", encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            data_hex = row.get("data_hex", "")
            payload = row.get("message", {}).get("payload", {})
            if payload.get("api") == "HidD_SetFeature" and data_hex.startswith(prefix):
                reports.append(bytes.fromhex(data_hex))
    return reports


def make_frame(colors: Iterable[tuple[int, int, int]]) -> bytes:
    """Build a direct RGB frame from RGB tuples; the K619 wire format is RGB."""
    values = list(colors)
    if len(values) != LED_SLOTS:
        raise ValueError(f"Expected {LED_SLOTS} RGB colors, received {len(values)}")
    payload = bytearray(DIRECT_HEADER)
    for red, green, blue in values:
        payload.extend((red & 0xFF, green & 0xFF, blue & 0xFF))
    if len(payload) != FRAME_SIZE:
        raise AssertionError("Unexpected direct frame size")
    return bytes(payload)


def solid(red: int, green: int, blue: int) -> list[tuple[int, int, int]]:
    return [(red, green, blue)] * LED_SLOTS
