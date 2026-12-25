#!/usr/bin/env python3
"""Follow hakopy.simulation_state() through start, stop and reset."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

STATES = {
    "STOPPED": 0,
    "RUNNABLE": 1,
    "RUNNING": 2,
    "STOPPING": 3,
    "RESETTING": 4,
    "ERROR": 5,
    "TERMINATED": 6,
}
TIMEOUT_SEC = 10.0


def expect_state(actual: int, name: str, where: str) -> None:
    if actual != STATES[name]:
        raise AssertionError(f"{where}: expected {name}, got {actual}")


def run_asset(hakopy, pdudef: str) -> None:
    for name, value in STATES.items():
        constant = getattr(hakopy, f"HAKO_ASSET_SIM_STATE_{name}")
        if constant != value:
            raise AssertionError(f"HAKO_ASSET_SIM_STATE_{name} is {constant}")
    if hakopy.simulation_state() != -1:
        raise AssertionError("simulation_state() must be -1 before registration")

    # hakopy prints an exception raised in a callback and goes on, so record
    # the states here and check them afterwards.
    seen = {}

    def on_initialize(_context):
        seen["on_initialize"] = hakopy.simulation_state()
        return 0

    def on_manual_timing_control(_context):
        seen["running"] = hakopy.simulation_state()
        print("RUNNING", flush=True)
        while hakopy.usleep(1000):
            pass
        return 0

    def on_reset(_context):
        seen["on_reset"] = hakopy.simulation_state()
        return 0

    if not hakopy.conductor_start(1000, 100000):
        raise AssertionError("conductor_start failed")
    try:
        if not hakopy.asset_register(
            "StateAsset",
            pdudef,
            {
                "on_initialize": on_initialize,
                "on_simulation_step": None,
                "on_manual_timing_control": on_manual_timing_control,
                "on_reset": on_reset,
            },
            1000,
            hakopy.HAKO_ASSET_MODEL_CONTROLLER,
        ):
            raise AssertionError("asset_register failed")
        expect_state(hakopy.simulation_state(), "STOPPED", "after registration")

        # Returns after the parent has started, stopped and reset the run.
        hakopy.start()
        for where, name in (
            ("on_initialize", "RUNNABLE"),
            ("running", "RUNNING"),
            ("on_reset", "RESETTING"),
        ):
            if where not in seen:
                raise AssertionError(f"{where} was not reached: {seen!r}")
            expect_state(seen[where], name, where)

        # The conductor completes the reset after the asset's feedback.
        deadline = time.monotonic() + TIMEOUT_SEC
        while hakopy.simulation_state() == STATES["RESETTING"]:
            if time.monotonic() > deadline:
                raise AssertionError("reset did not complete")
            time.sleep(0.01)
        expect_state(hakopy.simulation_state(), "STOPPED", "after reset")
    finally:
        hakopy.conductor_stop()
    print("STATE_OK", flush=True)


def asset_main(args: argparse.Namespace) -> int:
    dll_directory = None
    if sys.platform == "win32":
        dll_directory = os.add_dll_directory(str(Path(args.native_library_dir)))
    sys.path.insert(0, str(Path(args.hakopy_dir)))
    try:
        import hakopy

        run_asset(hakopy, args.pdudef)
    finally:
        sys.path.pop(0)
        if dll_directory is not None:
            dll_directory.close()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--hakopy-dir", required=True)
    parser.add_argument("--native-library-dir", required=True)
    parser.add_argument("--hako-cmd")
    parser.add_argument("--pdudef", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.pdudef is not None:
        return asset_main(args)

    with tempfile.TemporaryDirectory(prefix="hakopy-state-") as temp_dir:
        root = Path(temp_dir)
        config_path = root / "cpp_core_config.json"
        config_path.write_text(
            json.dumps({"shm_type": "mmap", "core_mmap_path": str(root)}),
            encoding="utf-8",
        )
        (root / "pdutypes.json").write_text(
            json.dumps([{
                "channel_id": 0, "pdu_size": 8, "name": "test",
                "type": "test/Test",
            }]),
            encoding="utf-8",
        )
        pdudef = root / "pdudef.json"
        pdudef.write_text(
            json.dumps({
                "paths": [{"id": "default", "path": "pdutypes.json"}],
                "robots": [{"name": "Robot1", "pdutypes_id": "default"}],
            }),
            encoding="utf-8",
        )
        env = dict(os.environ)
        env["HAKO_CONFIG_PATH"] = str(config_path)

        def command(name: str) -> str:
            result = subprocess.run(
                [args.hako_cmd, name], capture_output=True, text=True,
                env=env, timeout=5, check=False,
            )
            if result.returncode != 0:
                raise AssertionError(f"hako-cmd {name} failed: {result!r}")
            return result.stdout

        with open(root / "asset.log", "w+", encoding="utf-8") as errors:
            asset = subprocess.Popen(
                [
                    sys.executable, str(Path(__file__)),
                    "--hakopy-dir", args.hakopy_dir,
                    "--native-library-dir", args.native_library_dir,
                    "--pdudef", str(pdudef),
                ],
                stdout=subprocess.PIPE, stderr=errors, text=True, env=env,
            )

            def wait_line(expected: str) -> None:
                assert asset.stdout is not None
                output = []
                for line in asset.stdout:
                    output.append(line)
                    if line.strip() == expected:
                        return
                asset.wait(timeout=5)
                errors.seek(0)
                raise AssertionError(
                    f"asset ended before {expected}: rc={asset.returncode}, "
                    f"stdout={''.join(output)!r}, stderr={errors.read()!r}"
                )

            try:
                # Printed by hakopy.start() once it waits for the start event.
                wait_line("WAIT START")
                command("start")
                wait_line("RUNNING")
                command("stop")
                # Printed after the asset has handled the stop event.
                wait_line("WAIT RESET")
                deadline = time.monotonic() + TIMEOUT_SEC
                while "stopped" not in command("status").lower():
                    if time.monotonic() > deadline:
                        raise AssertionError("simulation did not stop")
                    time.sleep(0.01)
                command("reset")
                wait_line("STATE_OK")
                if asset.wait(timeout=5) != 0:
                    raise AssertionError(f"asset failed: rc={asset.returncode}")
            finally:
                if asset.poll() is None:
                    asset.kill()
                    asset.wait(timeout=5)
    print("hakopy simulation state: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
