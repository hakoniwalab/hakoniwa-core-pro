#!/usr/bin/env python3
"""Run hako-cmd against a master whose core_mmap_path is not ASCII."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--hako-cmd", required=True)
    parser.add_argument("--holder", required=True)
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="hako-cmd-path-") as temp_dir:
        name = "箱庭テスト"
        runtime = Path(temp_dir) / name
        runtime.mkdir()
        # Only core_mmap_path is non-ASCII; the configuration file path is not.
        config_path = Path(temp_dir) / "cpp_core_config.json"
        config_path.write_text(
            json.dumps(
                {"shm_type": "mmap", "core_mmap_path": str(runtime)},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        env = dict(os.environ)
        env["HAKO_CONFIG_PATH"] = str(config_path)

        def run(*command: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [args.hako_cmd, *command], capture_output=True,
                encoding="utf-8", errors="replace", env=env, timeout=5,
                check=False,
            )

        master = subprocess.Popen(
            [args.holder, "--master-idle"], stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
            env=env,
        )
        try:
            assert master.stdout is not None
            if not any(line.strip() == "READY" for line in master.stdout):
                raise AssertionError(f"master did not start: rc={master.wait()}")
            if not (runtime / "mmap-0xff.bin").is_file():
                raise AssertionError("master memory is not in core_mmap_path")
            for command in ("check", "ls", "status", "jmeta"):
                result = run(command)
                if result.returncode != 0:
                    raise AssertionError(f"{command} failed: {result!r}")
        finally:
            master.kill()
            master.wait(timeout=5)

        (runtime / f"{name}.txt").write_text("keep", encoding="utf-8")
        result = run("recover")
        if result.returncode != 0:
            raise AssertionError(f"recover failed: {result!r}")
        recovered = json.loads(result.stdout)
        if (recovered["status"] != "RECOVERED" or not recovered["removed"] or
                not all(name in path for path in recovered["removed"])):
            raise AssertionError(f"unexpected recovery: {recovered!r}")
        if [path.name for path in runtime.iterdir()] != [f"{name}.txt"]:
            raise AssertionError("recovery left or removed the wrong files")
    print("hako-cmd non-ASCII path integration: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
