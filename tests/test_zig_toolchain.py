from __future__ import annotations

import importlib.util
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


REPO_ROOT = Path(__file__).resolve().parents[1]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


HAKO = load_module("hako_tool_zig", REPO_ROOT / "tools" / "hako.py")
MAKE_DEF = load_module("make_def", REPO_ROOT / "cmake" / "zig" / "make_def.py")


def coff_object(symbols: list[tuple[str, int, int, int]], machine: int = 0x8664) -> bytes:
    """A COFF object with a code section (1) and a data section (2)."""
    table, strings = b"", b""
    for name, value, section, kind in symbols:
        raw = name.encode()
        if len(raw) > 8:
            field = struct.pack("<II", 0, 4 + len(strings))
            strings += raw + b"\0"
        else:
            field = raw.ljust(8, b"\0")
        table += field + struct.pack("<IhHBB", value, section, 0, kind, 0)
    sections = b"".join(
        b"\0" * 36 + struct.pack("<I", flags) for flags in (0x20, 0x40)
    )
    header = struct.pack(
        "<HHIIIHH", machine, 2, 0, 20 + len(sections), len(symbols), 0, 0
    )
    return header + sections + table + struct.pack("<I", 4 + len(strings)) + strings


class MakeDefTests(unittest.TestCase):
    def definition(self, *objects: bytes, response: bool = False) -> str:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            paths = []
            for index, data in enumerate(objects):
                path = root / f"part {index}.obj"
                path.write_bytes(data)
                paths.append(str(path))
            if response:
                listing = root / "objects.rsp"
                listing.write_text("\n".join(f'"{p}"' for p in paths), encoding="utf-8")
                paths = [f"@{listing}"]
            output = root / "out.def"
            self.assertEqual(MAKE_DEF.main([str(output), *paths]), 0)
            return output.read_text(encoding="utf-8")

    def test_lists_functions_and_data_defined_in_the_objects(self) -> None:
        data = coff_object(
            [
                ("hako_run", 0, 1, 2),
                ("hako_a_long_function_name", 0, 1, 2),
                ("table", 0, 2, 2),
                ("common", 8, 0, 2),
                ("used", 0, 0, 2),  # defined elsewhere
                ("local", 0, 1, 3),
            ]
        )
        expected = (
            'EXPORTS\n  "common" DATA\n  "hako_a_long_function_name"\n'
            '  "hako_run"\n  "table" DATA\n'
        )
        self.assertEqual(self.definition(data), expected)
        self.assertEqual(self.definition(data, response=True), expected)

    def test_leaves_out_the_standard_library(self) -> None:
        data = coff_object(
            [
                ("_ZNSt3__16vectorIiE4sizeEv", 0, 1, 2),
                ("_ZTISt9exception", 0, 2, 2),
                ("_Znwy", 0, 1, 2),
                ("_ZN4hako4data7ProData4initESt10shared_ptrIiE", 0, 1, 2),
            ]
        )
        self.assertEqual(
            self.definition(data),
            'EXPORTS\n  "_ZN4hako4data7ProData4initESt10shared_ptrIiE"\n',
        )

    def test_refuses_an_object_of_another_machine(self) -> None:
        with self.assertRaisesRegex(SystemExit, "not an x64 object"):
            self.definition(coff_object([("f", 0, 1, 2)], machine=0x14C))


class ZigBuildTests(unittest.TestCase):
    def config(self, build: str = "") -> dict:
        text = (REPO_ROOT / "tests" / "fixtures" / "alternate-build.yaml").read_text(
            encoding="utf-8"
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "manifest.yaml"
            path.write_text(text + build, encoding="utf-8")
            return HAKO.resolve_config(HAKO.load_simple_yaml(path))

    def test_the_host_compiler_is_the_default(self) -> None:
        self.assertEqual(self.config()["build"], {"toolchain": "auto"})
        for system in ("win32", "darwin"):
            with patch.object(HAKO.sys, "platform", system):
                self.assertFalse(HAKO.uses_zig(self.config()))

    def test_unknown_toolchain_and_keys_are_rejected(self) -> None:
        with self.assertRaisesRegex(HAKO.ConfigError, "must be auto or zig"):
            self.config("build:\n  toolchain: gcc\n")
        with self.assertRaisesRegex(HAKO.ConfigError, "unknown key"):
            self.config("build:\n  compiler: zig\n")

    def test_zig_is_only_for_windows(self) -> None:
        config = self.config("build:\n  toolchain: zig\n")
        with patch.object(HAKO.sys, "platform", "linux"):
            with self.assertRaisesRegex(HAKO.ConfigError, "for Windows"):
                HAKO.uses_zig(config)
        with patch.object(HAKO.sys, "platform", "win32"):
            self.assertTrue(HAKO.uses_zig(config))

    def test_configures_with_the_limits_and_paths_of_the_build(self) -> None:
        config = self.config("build:\n  toolchain: zig\n")
        with patch.dict(
            os.environ,
            {"HAKO_INSTALL_PREFIX": "C:\\work\\inst", "HAKO_CORE_SHARED": "ON"},
        ):
            command = HAKO.zig_configure_command(
                Path("b"), Path("d.conf"), "C:\\zig\\zig.exe", config, ["-DX=1"]
            )
        self.assertEqual(command[:3], ["cmake", "-G", "Ninja"])
        for argument in (
            "-DHAKO_PDU_CHANNEL_MAX=4096",
            "-DHAKO_CORE_SHARED=ON",
            "-DCMAKE_INSTALL_PREFIX=C:/work/inst",
            "-DZIG_EXECUTABLE=C:/zig/zig.exe",
            "-DHAKO_BUILD_DEFAULTS_FILE=d.conf",
            "-DCMAKE_BUILD_TYPE=Release",
        ):
            self.assertIn(argument, command)
        self.assertEqual(command[-1], "-DX=1")


if __name__ == "__main__":
    unittest.main()
