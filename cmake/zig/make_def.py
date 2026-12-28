"""make_def.py <out.def> <objects... | @response file>

Write a module definition file with every global name of the objects.  It stands
in for GNU ld's --export-all-symbols, which Zig's linker ignores.  Names of the
C++ standard library itself are left out.
"""
from __future__ import annotations

import re
import shlex
import struct
import sys
from pathlib import Path
from typing import Iterator

X64 = 0x8664
EXTERNAL = 2
CONTAINS_CODE = 0x20
STANDARD_LIBRARY = re.compile(
    r"(\.|__imp_|_GLOBAL_|__clang_|__cxx_|_ZGR"
    r"|_ZT[VIST]N?K?S[tabsiod]|_ZT[IS][PK]*S[tabsiod]"
    r"|_ZN[VKRO]*S[tabsiod]|_ZS[tabsiod]|_ZGVN?[VK]*S[tabsiod]"
    r"|_Zn[wa]|_Zd[la])"
)


def global_names(path: Path) -> Iterator[tuple[str, bool]]:
    """Yield (name, is a function) for every global name defined in a COFF object."""
    data = path.read_bytes()
    machine, sections = struct.unpack_from("<HH", data, 0)
    if machine == 0 and sections == 0xFFFF:  # the format of /bigobj
        machine = struct.unpack_from("<H", data, 6)[0]
        sections, symbols, count = struct.unpack_from("<III", data, 44)
        first_section, size, layout = 56, 20, "<IiHBB"
    else:
        symbols, count, optional = struct.unpack_from("<IIH", data, 8)
        first_section, size, layout = 20 + optional, 18, "<IhHBB"
    if machine != X64:
        raise SystemExit(f"{path}: not an x64 object ({machine:#x})")
    is_code = [
        bool(struct.unpack_from("<I", data, first_section + 40 * i + 36)[0] & CONTAINS_CODE)
        for i in range(sections)
    ]
    strings = symbols + count * size
    index = 0
    while index < count:
        at = symbols + index * size
        value, section, _, kind, extra = struct.unpack_from(layout, data, at + 8)
        index += 1 + extra
        defined = section > 0 or (section == 0 and value)  # the latter is common data
        if kind != EXTERNAL or not defined:
            continue
        if data[at : at + 4] == b"\0\0\0\0":
            start = strings + struct.unpack_from("<I", data, at + 4)[0]
            name = data[start : data.index(b"\0", start)]
        else:
            name = data[at : at + 8].rstrip(b"\0")
        yield name.decode(), section > 0 and is_code[section - 1]


def main(arguments: list[str]) -> int:
    output, *objects = arguments
    if len(objects) == 1 and objects[0].startswith("@"):
        text = Path(objects[0][1:]).read_text(encoding="utf-8")
        objects = shlex.split(text.replace("\\", "/"))
    found = {
        name: is_function
        for item in objects
        if item.lower().endswith((".obj", ".o"))
        for name, is_function in global_names(Path(item))
        if not STANDARD_LIBRARY.match(name)
    }
    lines = ["EXPORTS\n"]
    for name, is_function in sorted(found.items()):
        lines.append(f'  "{name}"' + ("\n" if is_function else " DATA\n"))
    Path(output).write_text("".join(lines), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
