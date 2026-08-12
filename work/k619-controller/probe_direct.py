"""Short reversible test of K619 volatile per-key RGB streaming."""

from __future__ import annotations

import argparse
import time
from pathlib import Path

from k619_protocol import load_reports, make_frame, open_collection, send_feature, solid


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--music-capture", type=Path, required=True)
    parser.add_argument("--perfect-capture", type=Path, required=True)
    parser.add_argument("--apply", action="store_true", help="Actually send the reversible LED test")
    args = parser.parse_args()

    music_colors = load_reports(args.music_capture, "0608c8")[-1]
    direct_profile = bytearray(load_reports(args.music_capture, "0603c6")[-1])
    perfect_colors = load_reports(args.perfect_capture, "0608c8")[-1]
    perfect_profile = load_reports(args.perfect_capture, "0603c6")[-1]

    # Direct streaming runs at the maximum hardware brightness. The base uses
    # small RGB values, while reactions can use the full 0..255 range.
    direct_profile[39] = ord("9")

    print("Prepared reports:")
    print(f"  music colors:   {len(music_colors)} bytes")
    print(f"  direct profile: {len(direct_profile)} bytes")
    print(f"  direct frame:   {len(make_frame(solid(8, 8, 8)))} bytes")
    print(f"  restore colors: {len(perfect_colors)} bytes")
    print(f"  restore profile:{len(perfect_profile)} bytes")

    if not args.apply:
        print("Dry run only; pass --apply to test the keyboard LEDs.")
        return 0

    profile_device = open_collection(6)
    frame_device = open_collection(8)
    try:
        send_feature(profile_device, music_colors)
        send_feature(profile_device, bytes(direct_profile))

        base = solid(8, 8, 8)
        send_feature(frame_device, make_frame(base))
        time.sleep(1.0)

        test = base.copy()
        test[0] = (255, 0, 0)  # Esc
        send_feature(frame_device, make_frame(test))
        time.sleep(1.0)
        send_feature(frame_device, make_frame(base))
        time.sleep(1.0)
    finally:
        # Restore the original Perfect effect even if the test is interrupted.
        send_feature(profile_device, perfect_colors)
        send_feature(profile_device, perfect_profile)
        frame_device.close()
        profile_device.close()
    print("Volatile RGB test completed and the Perfect profile was restored.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
