"""Verify direct RGB using a live-read profile and automatic restoration."""

from __future__ import annotations

import time

from k619_protocol import (
    direct_profile_report,
    make_frame,
    open_collection,
    profile_set_report,
    read_profile,
    send_feature,
    solid,
)


def main() -> int:
    query_device = open_collection(5)
    profile_device = open_collection(6)
    frame_device = open_collection(8)
    original = read_profile(query_device, profile_device)
    print(f"Saved current profile: effect={original[21]}, brightness={chr(original[39])}")

    try:
        send_feature(profile_device, direct_profile_report(original, brightness=9))
        base = solid(8, 8, 8)
        send_feature(frame_device, make_frame(base))
        time.sleep(0.7)
        test = base.copy()
        test[0] = (255, 0, 0)
        send_feature(frame_device, make_frame(test))
        time.sleep(0.7)
        send_feature(frame_device, make_frame(base))
        time.sleep(0.7)
    finally:
        send_feature(profile_device, bytes(profile_set_report(original)))
        frame_device.close()
        profile_device.close()
        query_device.close()

    print("Dynamic profile restore test completed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
