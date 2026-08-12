"""Capture HID configuration reports sent by the official K619 driver.

This attaches to KeyboardDrv.exe and observes calls into hid.dll. It does not
send any reports or write to the keyboard.
"""

from __future__ import annotations

import argparse
import json
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import frida


AGENT = r"""
const hooks = [
  { name: "HidD_SetFeature", phase: "enter" },
  { name: "HidD_SetOutputReport", phase: "enter" },
  { name: "HidD_GetFeature", phase: "leave" },
  { name: "HidD_GetInputReport", phase: "leave" }
];

for (const hook of hooks) {
  const address = Module.findGlobalExportByName(hook.name);
  if (address === null) {
    send({ kind: "missing", api: hook.name });
    continue;
  }

  Interceptor.attach(address, {
    onEnter(args) {
      this.buffer = args[1];
      this.length = args[2].toInt32();
      if (hook.phase === "enter" && this.length > 0 && this.length <= 8192) {
        const data = this.buffer.readByteArray(this.length);
        send({ kind: "report", api: hook.name, length: this.length }, data);
      }
    },
    onLeave(result) {
      if (hook.phase === "leave" && result.toInt32() !== 0 && this.length > 0 && this.length <= 8192) {
        const data = this.buffer.readByteArray(this.length);
        send({ kind: "report", api: hook.name, length: this.length }, data);
      }
    }
  });
}

send({ kind: "ready" });
"""


def find_driver_pid(device: frida.core.Device) -> int:
    matches = [p for p in device.enumerate_processes() if p.name.lower() == "keyboarddrv.exe"]
    if len(matches) != 1:
        raise RuntimeError(f"Expected one KeyboardDrv.exe process, found {len(matches)}")
    return matches[0].pid


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--duration", type=float, default=120.0)
    args = parser.parse_args()

    args.output.parent.mkdir(parents=True, exist_ok=True)
    device = frida.get_local_device()
    pid = find_driver_pid(device)
    session = device.attach(pid)
    script = session.create_script(AGENT)

    stopped = False

    def stop_handler(_signum, _frame):
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGINT, stop_handler)
    signal.signal(signal.SIGTERM, stop_handler)

    with args.output.open("a", encoding="utf-8", buffering=1) as stream:
        def on_message(message, data):
            record = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "message": message,
            }
            if data is not None:
                record["data_hex"] = bytes(data).hex()
            stream.write(json.dumps(record, separators=(",", ":")) + "\n")

        script.on("message", on_message)
        script.load()
        deadline = time.monotonic() + args.duration
        while not stopped and time.monotonic() < deadline:
            time.sleep(0.1)

    script.unload()
    session.detach()
    return 0


if __name__ == "__main__":
    sys.exit(main())
