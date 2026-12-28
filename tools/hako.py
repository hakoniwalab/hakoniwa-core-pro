#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, Mapping


DEFAULT_MANIFEST = "hakoniwa-build.yaml"
# Optional build features. Every feature defaults to false so an omitted
# ``features:`` section keeps the historical artifacts.
FEATURE_KEYS_ORDERED = ("callback_assets_shared", "core_shared")
FEATURE_KEYS = frozenset(FEATURE_KEYS_ORDERED)
MANIFEST_TO_NATIVE_KEY = {
    "asset_num": "HAKO_DATA_MAX_ASSET_NUM",
    "pdu_channel_max": "HAKO_PDU_CHANNEL_MAX",
    "recv_event_max": "HAKO_RECV_EVENT_MAX",
    "service_client_max": "HAKO_SERVICE_CLIENT_MAX",
    "service_max": "HAKO_SERVICE_MAX",
    "client_name_len_max": "HAKO_CLIENT_NAMELEN_MAX",
    "service_name_len_max": "HAKO_SERVICE_NAMELEN_MAX",
}
# Core's own files in <prefix>/bin, which other components share.
CORE_BIN_FILES = frozenset(
    {"hako-cmd", "hako-cmd.exe", "hako.dll", "assets.dll", "shakoc.dll"}
)
PYTHON_BINDING_MODES = frozenset({"abi3", "soabi", "legacy"})
PYTHON_ABI_FLOOR = "3.12"
# auto: the host's compiler, and Visual Studio on Windows. zig: Windows without it.
TOOLCHAINS = ("auto", "zig")


class HakoError(RuntimeError):
    pass


class ConfigError(HakoError):
    pass


def repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _strip_comment(text: str) -> str:
    quote: str | None = None
    escaped = False
    out: list[str] = []
    for ch in text:
        if escaped:
            out.append(ch)
            escaped = False
            continue
        if ch == "\\" and quote:
            out.append(ch)
            escaped = True
            continue
        if ch in {"'", '"'}:
            if quote is None:
                quote = ch
            elif quote == ch:
                quote = None
            out.append(ch)
            continue
        if ch == "#" and quote is None:
            break
        out.append(ch)
    return "".join(out).rstrip()


def _parse_scalar(text: str) -> Any:
    value = text.strip()
    if value == "":
        return {}
    lowered = value.lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    if lowered in {"null", "~"}:
        return None
    if value.startswith(('"', "'")):
        if len(value) < 2 or value[-1] != value[0]:
            raise ConfigError(f"unterminated quoted scalar: {value}")
        if value[0] == '"':
            try:
                return json.loads(value)
            except json.JSONDecodeError as exc:
                raise ConfigError(f"invalid quoted scalar: {value}") from exc
        return value[1:-1].replace("''", "'")
    try:
        return int(value)
    except ValueError:
        return value


def load_simple_yaml(path: Path) -> Dict[str, Any]:
    """Load the dependency-free mapping/scalar subset used by build manifest v1."""
    root: Dict[str, Any] = {}
    stack: list[tuple[int, Dict[str, Any]]] = [(-1, root)]
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if "\t" in raw:
            raise ConfigError(f"{path}:{lineno}: tabs are not allowed")
        line = _strip_comment(raw)
        if not line.strip():
            continue
        stripped = line.lstrip(" ")
        indent = len(line) - len(stripped)
        if stripped.startswith("-"):
            raise ConfigError(
                f"{path}:{lineno}: sequences are not supported in build manifest v1"
            )
        if ":" not in stripped:
            raise ConfigError(f"{path}:{lineno}: expected 'key: value'")
        key, raw_value = stripped.split(":", 1)
        key = key.strip()
        if not key:
            raise ConfigError(f"{path}:{lineno}: empty key")
        while stack and indent <= stack[-1][0]:
            stack.pop()
        if not stack:
            raise ConfigError(f"{path}:{lineno}: invalid indentation")
        parent = stack[-1][1]
        if key in parent:
            raise ConfigError(f"{path}:{lineno}: duplicate key: {key}")
        parsed = _parse_scalar(raw_value)
        parent[key] = parsed
        if isinstance(parsed, dict):
            stack.append((indent, parsed))
    return root


def resolve_config(raw: Mapping[str, Any]) -> Dict[str, Any]:
    root_keys = {"version", "limits", "build", "python", "features", "validation"}
    unknown_root = sorted(set(raw) - root_keys)
    if unknown_root:
        raise ConfigError(f"unknown key(s) under root: {', '.join(unknown_root)}")
    missing_root = sorted({"version", "limits"} - set(raw))
    if missing_root:
        raise ConfigError(f"missing required key(s) under root: {', '.join(missing_root)}")
    if raw["version"] != 1:
        raise ConfigError("version must be 1")
    limits = raw["limits"]
    if not isinstance(limits, Mapping):
        raise ConfigError("limits must be a mapping")

    required_limits = set(MANIFEST_TO_NATIVE_KEY)
    unknown_limits = sorted(set(limits) - required_limits)
    if unknown_limits:
        raise ConfigError(
            f"unknown key(s) under limits: {', '.join(unknown_limits)}"
        )
    missing_limits = sorted(required_limits - set(limits))
    if missing_limits:
        raise ConfigError(
            f"missing required key(s) under limits: {', '.join(missing_limits)}"
        )

    resolved_limits: Dict[str, int] = {}
    for key in MANIFEST_TO_NATIVE_KEY:
        value = limits[key]
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise ConfigError(f"limits.{key} must be a positive integer")
        resolved_limits[key] = value
    build_config = raw.get("build", {})
    if not isinstance(build_config, Mapping):
        raise ConfigError("build must be a mapping")
    unknown_build = sorted(set(build_config) - {"toolchain"})
    if unknown_build:
        raise ConfigError(f"unknown key(s) under build: {', '.join(unknown_build)}")
    toolchain = build_config.get("toolchain", "auto")
    if toolchain not in TOOLCHAINS:
        raise ConfigError("build.toolchain must be auto or zig")
    python_config = raw.get("python", {})
    if not isinstance(python_config, Mapping):
        raise ConfigError("python must be a mapping")
    unknown_python = sorted(set(python_config) - {"binding_mode", "soabi"})
    if unknown_python:
        raise ConfigError(
            f"unknown key(s) under python: {', '.join(unknown_python)}"
        )
    if "binding_mode" in python_config and "soabi" in python_config:
        raise ConfigError(
            "python.binding_mode and deprecated python.soabi cannot be used together"
        )
    if "binding_mode" in python_config:
        binding_mode = python_config["binding_mode"]
        if not isinstance(binding_mode, str) or binding_mode not in PYTHON_BINDING_MODES:
            raise ConfigError("python.binding_mode must be abi3, soabi, or legacy")
    elif "soabi" in python_config:
        soabi = python_config["soabi"]
        if not isinstance(soabi, bool):
            raise ConfigError("python.soabi must be a boolean")
        binding_mode = "soabi" if soabi else "legacy"
        print(
            "DEPRECATION: python.soabi is deprecated; use "
            f"python.binding_mode: {binding_mode}",
            file=sys.stderr,
        )
    else:
        binding_mode = "abi3"
    features_config = raw.get("features", {})
    if not isinstance(features_config, Mapping):
        raise ConfigError("features must be a mapping")
    unknown_features = sorted(set(features_config) - FEATURE_KEYS)
    if unknown_features:
        raise ConfigError(
            "unknown key(s) under features: " + ", ".join(unknown_features)
        )
    features: Dict[str, bool] = {}
    for feature in FEATURE_KEYS_ORDERED:
        selected = features_config.get(feature, False)
        if not isinstance(selected, bool):
            raise ConfigError(f"features.{feature} must be a boolean")
        features[feature] = selected
    validation_config = raw.get("validation", {})
    if not isinstance(validation_config, Mapping):
        raise ConfigError("validation must be a mapping")
    unknown_validation = sorted(set(validation_config) - {"tests"})
    if unknown_validation:
        raise ConfigError(
            "unknown key(s) under validation: " + ", ".join(unknown_validation)
        )
    tests = validation_config.get("tests", True)
    if not isinstance(tests, bool):
        raise ConfigError("validation.tests must be a boolean")
    return {
        "version": 1,
        "limits": resolved_limits,
        "build": {"toolchain": toolchain},
        "python": {"binding_mode": binding_mode},
        "features": features,
        "validation": {"tests": tests},
    }


def _manifest_path(value: str | None) -> Path:
    if value is None:
        path = repo_root() / DEFAULT_MANIFEST
        if not path.is_file():
            raise ConfigError(f"default build manifest not found: {path}")
        return path

    path = Path(value)
    if not path.is_absolute():
        path = (Path.cwd() / path).resolve()
    if not path.is_file():
        raise ConfigError(f"build manifest not found: {path}")
    return path


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.parent / f".{path.name}.{os.getpid()}.tmp"
    try:
        temporary.write_text(content, encoding="utf-8")
        temporary.replace(path)
    finally:
        if temporary.exists():
            temporary.unlink()


def render_native_defaults(cfg: Mapping[str, Any]) -> str:
    lines = [
        "# Generated by tools/hako.py from the selected user-facing build manifest.",
    ]
    limits = cfg["limits"]
    for manifest_key, native_key in MANIFEST_TO_NATIVE_KEY.items():
        lines.append(f"{native_key}={limits[manifest_key]}")
    return "\n".join(lines) + "\n"


def _yaml_scalar(value: Any) -> str:
    if isinstance(value, int):
        return str(value)
    return json.dumps(str(value), ensure_ascii=False)


def render_resolved_manifest(
    manifest_path: Path,
    native_defaults_path: Path,
    cfg: Mapping[str, Any],
    python_build: Mapping[str, Any] | None = None,
) -> str:
    lines = [
        "version: 1",
        f"manifest: {_yaml_scalar(manifest_path)}",
        f"native_defaults: {_yaml_scalar(native_defaults_path)}",
        "limits:",
    ]
    for key, value in cfg["limits"].items():
        lines.append(f"  {key}: {value}")
    lines.extend(["build:", f"  toolchain: {cfg['build']['toolchain']}"])
    lines.extend(
        [
            "features:",
            "  callback_assets_shared: "
            + ("true" if cfg["features"]["callback_assets_shared"] else "false"),
            "  core_shared: "
            + ("true" if cfg["features"]["core_shared"] else "false"),
            "python:",
            f"  binding_mode: {cfg['python']['binding_mode']}",
        ]
    )
    if python_build is not None:
        lines.append("  resolved:")
        for key in (
            "implementation",
            "executable",
            "version",
            "major",
            "minor",
            "abi",
            "abi_floor",
            "extension_suffix",
            "artifact_name",
        ):
            if key == "abi_floor" and key not in python_build:
                continue
            value = python_build.get(key, "unknown")
            lines.append(f"    {key}: {_yaml_scalar(value)}")
    lines.extend(
        [
            "validation:",
            f"  tests: {'true' if cfg['validation']['tests'] else 'false'}",
        ]
    )
    return "\n".join(lines) + "\n"


def hako_state_dir(state_dir: str | Path | None = None) -> Path:
    return Path(state_dir).expanduser().resolve() if state_dir else repo_root() / ".hako"


def prepare_build_config(
    config_path: str | None, state_dir: str | Path | None = None
) -> tuple[Path, Path, Dict[str, Any]]:
    manifest = _manifest_path(config_path)
    cfg = resolve_config(load_simple_yaml(manifest))
    output_dir = hako_state_dir(state_dir)
    native_defaults = output_dir / "hako_build_defaults.conf"
    resolved_manifest = output_dir / "resolved-build.yaml"
    _atomic_write(native_defaults, render_native_defaults(cfg))
    _atomic_write(
        resolved_manifest,
        render_resolved_manifest(manifest, native_defaults, cfg),
    )
    return manifest, native_defaults, cfg


def uses_zig(cfg: Mapping[str, Any]) -> bool:
    if cfg["build"]["toolchain"] != "zig":
        return False
    if sys.platform != "win32":
        raise ConfigError("build.toolchain=zig is for Windows")
    return True


def zig_configure_command(
    build_dir: Path,
    native_defaults: Path,
    zig: str,
    cfg: Mapping[str, Any],
    native_args: list[str],
) -> list[str]:
    """Return the CMake command that win-build.ps1 would run, with Zig and Ninja."""
    root = repo_root()
    values = {
        "CMAKE_BUILD_TYPE": "Release",
        "CMAKE_TOOLCHAIN_FILE": root / "cmake" / "zig" / "zig-windows.cmake",
        "ZIG_EXECUTABLE": zig,
        "ZIG_DEF_PYTHON": sys.executable,
        "HAKO_BUILD_DEFAULTS_FILE": native_defaults,
        "HAKO_WIN32_SHARED_LIBS": "ON",
        "CMAKE_INSTALL_PREFIX": os.environ.get("HAKO_INSTALL_PREFIX"),
    }
    for key, native_key in MANIFEST_TO_NATIVE_KEY.items():
        values[native_key] = cfg["limits"][key]
    # The values that main() hands to every native build driver.
    for key in (
        "HAKO_CORE_CONFIG_INSTALL_DIR",
        "HAKO_PYTHON_INSTALL_DIR",
        "HAKO_PYTHON_EXECUTABLE",
        "HAKO_PYTHON_BINDING_MODE",
        "HAKO_CALLBACK_ASSETS_SHARED",
        "HAKO_CORE_SHARED",
        "HAKO_ENABLE_GTEST",
        "HAKO_CORE_MMAP_PATH",
    ):
        values[key] = os.environ.get(key)
    command = ["cmake", "-G", "Ninja", "-S", str(root), "-B", str(build_dir)]
    for key, value in values.items():
        if value is not None:
            command.append(f"-D{key}={str(value).replace(chr(92), '/')}")
    return command + native_args


def build_with_zig(
    native_defaults: Path, native_args: list[str], cfg: Mapping[str, Any]
) -> int:
    zig = shutil.which("zig")
    if zig is None:
        raise HakoError("zig was not found on PATH")
    build_dir = Path(os.environ["HAKO_BUILD_DIR"])
    for command in (
        zig_configure_command(build_dir, native_defaults, zig, cfg, native_args),
        ["cmake", "--build", str(build_dir)],
    ):
        print(">", subprocess.list2cmdline(command))
        result = subprocess.run(command, cwd=repo_root(), check=False).returncode
        if result != 0:
            return result
    return 0


def powershell() -> str:
    for name in ("pwsh", "powershell.exe", "powershell"):
        found = shutil.which(name)
        if found:
            return found
    raise HakoError("PowerShell was not found on PATH")


def _first_command(names: tuple[str, ...]) -> str | None:
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


def _cmake_gtest_available(cmake: str, compiler: str) -> bool:
    """Use CMake's own package discovery without configuring the real project."""
    with tempfile.TemporaryDirectory(prefix="hako-gtest-doctor-") as temp_dir:
        root = Path(temp_dir)
        source = root / "source"
        build_dir = root / "build"
        source.mkdir()
        (source / "CMakeLists.txt").write_text(
            "\n".join(
                [
                    "cmake_minimum_required(VERSION 3.16)",
                    "project(hako_gtest_doctor LANGUAGES CXX)",
                    "find_package(GTest QUIET)",
                    "if(NOT GTest_FOUND)",
                    '  message(FATAL_ERROR "GTest was not discovered")',
                    "endif()",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        env = dict(os.environ)
        env["CXX"] = compiler
        result = subprocess.run(
            [cmake, "-S", str(source), "-B", str(build_dir)],
            check=False,
            capture_output=True,
            text=True,
            env=env,
        )
        return result.returncode == 0


def doctor(
    manifest: Path,
    native_defaults: Path,
    cfg: Mapping[str, Any],
) -> int:
    root = repo_root()
    checks: list[tuple[str, bool, str]] = []

    checks.append(("Python 3.12+", sys.version_info >= (3, 12), sys.version.split()[0]))
    cmake = shutil.which("cmake")
    checks.append(("CMake", cmake is not None, cmake or "not found"))
    checks.append(("Git", shutil.which("git") is not None, shutil.which("git") or "not found"))

    cpp = root / "hakoniwa-core-cpp"
    checks.append(("hakoniwa-core-cpp", cpp.is_dir(), str(cpp)))
    checks.append(("build manifest", manifest.is_file(), str(manifest)))
    checks.append(
        ("resolved build defaults", native_defaults.is_file(), str(native_defaults))
    )
    checks.append(
        (
            "native default compatibility file",
            (root / "cmake" / "hako_build_defaults.conf").is_file(),
            "cmake/hako_build_defaults.conf",
        )
    )
    checks.append(("CMakeLists.txt", (root / "CMakeLists.txt").is_file(), "CMakeLists.txt"))

    print(f"Requested hakopy binding mode: {cfg['python']['binding_mode']}")
    visible_hakopy = _visible_hakopy_artifacts()
    if len(visible_hakopy) > 1:
        print(
            "WARNING: multiple hakopy extension files are visible to the selected "
            "interpreter: " + ", ".join(str(path) for path in visible_hakopy),
            file=sys.stderr,
        )
    print(
        "Windows callback assets: "
        + ("shared (experimental)" if cfg["features"]["callback_assets_shared"] else "static (default)")
    )
    print(
        "Windows Core library: "
        + ("shared hako.dll (experimental)" if cfg["features"]["core_shared"] else "static (default)")
    )

    if uses_zig(cfg):
        for name in ("zig", "ninja"):
            found = shutil.which(name)
            checks.append((name, found is not None, found or "not found"))
        if cfg["validation"]["tests"]:
            print("validation.tests=true needs a GTest built with Zig (CMAKE_PREFIX_PATH)")
    elif sys.platform == "win32":
        win_build = root / "win-build.ps1"
        checks.append(("Windows build driver", win_build.is_file(), "win-build.ps1"))
        ps = next(
            (
                shutil.which(name)
                for name in ("pwsh", "powershell.exe", "powershell")
                if shutil.which(name)
            ),
            None,
        )
        checks.append(("PowerShell", ps is not None, ps or "not found"))
    else:
        build_script = root / "build.bash"
        checks.append(("POSIX build driver", build_script.is_file(), "build.bash"))
        checks.append(("Bash", shutil.which("bash") is not None, shutil.which("bash") or "not found"))
        compiler = _first_command(("c++", "g++", "clang++"))
        checks.append(("C++ compiler", compiler is not None, compiler or "not found"))
        make = shutil.which("make")
        checks.append(("Make", make is not None, make or "not found"))
        if cfg["validation"]["tests"] and cmake and compiler:
            gtest_available = _cmake_gtest_available(cmake, compiler)
            checks.append(
                (
                    "GTest (validation.tests=true)",
                    gtest_available,
                    (
                        "discoverable by CMake"
                        if gtest_available
                        else "not discoverable by CMake; GTest is required only because validation.tests=true"
                    ),
                )
            )

    print(f"Platform: {platform.system()} {platform.machine()}")
    failed = False
    for name, ok, detail in checks:
        print(f"[{'OK' if ok else 'NG'}] {name}: {detail}")
        failed = failed or not ok

    if failed:
        print("Doctor found missing build prerequisites.", file=sys.stderr)
        return 1

    print("Doctor passed.")
    return 0


def build(native_defaults: Path, native_args: list[str]) -> int:
    root = repo_root()
    child_env = dict(os.environ)
    child_env["HAKO_BUILD_DEFAULTS_FILE"] = str(native_defaults)
    if sys.platform == "win32":
        script = root / "win-build.ps1"
        if not script.is_file():
            raise HakoError(f"Windows build script not found: {script}")
        cmd = [
            powershell(),
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            *native_args,
        ]
    else:
        script = root / "build.bash"
        if not script.is_file():
            raise HakoError(f"build script not found: {script}")
        cmd = ["bash", str(script), *native_args]

    print(">", subprocess.list2cmdline(cmd))
    return subprocess.run(cmd, cwd=root, env=child_env, check=False).returncode


def _explicit_path(value: str | None, default: Path) -> Path:
    if value is None:
        return default
    path = Path(value)
    if not path.is_absolute():
        path = Path.cwd() / path
    return path.resolve()


def _command_output(command: list[str], cwd: Path) -> str:
    result = subprocess.run(
        command,
        cwd=cwd,
        check=False,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip() if result.returncode == 0 else "unknown"


def _cmake_cache_value(build_dir: Path, key: str) -> str:
    cache = build_dir / "CMakeCache.txt"
    if not cache.is_file():
        return "unknown"
    prefix = f"{key}:"
    for line in cache.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith(prefix) and "=" in line:
            return line.split("=", 1)[1] or "unknown"
    return "unknown"


def _effective_callback_assets_shared(build_dir: Path) -> bool:
    """Return the linkage of the callback assets artifact that was built."""
    if platform.system() != "Windows":
        return True

    value = _cmake_cache_value(
        build_dir, "HAKO_CALLBACK_ASSETS_SHARED"
    ).strip().upper()
    if value in {"1", "ON", "TRUE", "YES", "Y"}:
        return True
    if value in {"0", "OFF", "FALSE", "NO", "N"}:
        return False
    raise HakoError(
        "configured callback assets linkage was not found in "
        f"{build_dir / 'CMakeCache.txt'}: HAKO_CALLBACK_ASSETS_SHARED={value}"
    )


def _effective_core_shared(build_dir: Path) -> bool:
    """Return whether one Core state is shared by every Core module in a process.

    On Windows this is true only when ``hako`` itself was built as hako.dll
    (HAKO_CORE_SHARED=ON). On POSIX the CMake graph is unchanged and the
    option is ignored; the dynamic linker resolves the Core entry points of
    hakopy, assets and shakoc to a single definition, so the capability is
    reported as provided (the same contract as callback_assets_shared).
    """
    if platform.system() != "Windows":
        return True

    value = _cmake_cache_value(build_dir, "HAKO_CORE_SHARED").strip().upper()
    if value in {"1", "ON", "TRUE", "YES", "Y"}:
        return True
    # A build tree configured before HAKO_CORE_SHARED existed has no cache
    # entry; it can only have produced the historical static Core library.
    if value in {"0", "OFF", "FALSE", "NO", "N", "UNKNOWN"}:
        return False
    raise HakoError(
        "configured Core library linkage was not recognised in "
        f"{build_dir / 'CMakeCache.txt'}: HAKO_CORE_SHARED={value}"
    )


def _normalized_python_abi(soabi: str, extension_suffix: str) -> str:
    """Return the ABI tag reported directly or encoded in a tagged suffix."""
    if soabi:
        return soabi
    suffix = extension_suffix.strip()
    for extension in (".pyd", ".so"):
        if suffix.endswith(extension):
            tag = suffix[1 : -len(extension)] if suffix.startswith(".") else ""
            return tag if tag and tag not in {"pyd", "so"} else ""
    return ""


def _visible_hakopy_artifacts(
    search_paths: list[str] | None = None,
) -> list[Path]:
    """Return hakopy extensions visible on the selected interpreter's paths."""
    roots = list(sys.path if search_paths is None else search_paths)
    configured_prefix = os.environ.get("HAKO_INSTALL_PREFIX")
    configured_install_dir = os.environ.get("HAKO_PYTHON_INSTALL_DIR")
    if configured_install_dir:
        python_install_dir = Path(configured_install_dir)
        if not python_install_dir.is_absolute() and configured_prefix:
            python_install_dir = Path(configured_prefix) / python_install_dir
        roots.append(str(python_install_dir))
    elif configured_prefix:
        roots.append(str(Path(configured_prefix) / "share" / "hakoniwa" / "python"))
    found: set[Path] = set()
    for entry in roots:
        if not entry:
            entry = str(Path.cwd())
        root = Path(entry)
        if not root.is_dir():
            continue
        for candidate in root.glob("hakopy*"):
            if candidate.is_file() and candidate.suffix.lower() in {".so", ".pyd"}:
                found.add(candidate.resolve())
    return sorted(found)


def _python_build_metadata(
    build_dir: Path,
    binding_mode: str,
) -> Dict[str, Any]:
    executable = _cmake_cache_value(build_dir, "Python_EXECUTABLE")
    if executable == "unknown":
        # FindPython may keep an automatically discovered interpreter out of
        # the public cache. Use the interpreter recorded by our binding build.
        executable = _cmake_cache_value(build_dir, "HAKO_PYTHON_RUNTIME_EXECUTABLE")
    if executable == "unknown" or not Path(executable).is_file():
        raise HakoError(
            f"configured Python executable was not found in {build_dir / 'CMakeCache.txt'}"
        )
    probe = (
        "import json, platform, sys, sysconfig; "
        "print(json.dumps({"
        "'implementation': platform.python_implementation(), "
        "'executable': sys.executable, "
        "'version': platform.python_version(), "
        "'major': sys.version_info.major, "
        "'minor': sys.version_info.minor, "
        "'abi': sysconfig.get_config_var('SOABI') or '', "
        "'extension_suffix': sysconfig.get_config_var('EXT_SUFFIX') or ''}))"
    )
    result = subprocess.run(
        [executable, "-c", probe],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise HakoError(
            f"failed to inspect configured Python {executable}: {result.stderr.strip()}"
        )
    try:
        metadata = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise HakoError(
            f"configured Python returned invalid metadata: {result.stdout.strip()}"
        ) from exc
    metadata["abi"] = _normalized_python_abi(
        metadata["abi"], metadata["extension_suffix"]
    )
    if binding_mode == "soabi" and (
        not metadata["abi"] or not metadata["extension_suffix"]
    ):
        raise HakoError(
            "ABI-tagged extension metadata is unavailable from configured Python: "
            f"{executable}"
        )
    if binding_mode == "abi3":
        metadata["abi"] = "abi3"
        metadata["abi_floor"] = PYTHON_ABI_FLOOR
        metadata["extension_suffix"] = (
            ".pyd" if sys.platform == "win32" else ".abi3.so"
        )
        metadata["artifact_name"] = f"hakopy{metadata['extension_suffix']}"
    elif binding_mode == "soabi":
        metadata["artifact_name"] = f"hakopy{metadata['extension_suffix']}"
    else:
        metadata["artifact_name"] = "hakopy.pyd" if sys.platform == "win32" else "hakopy.so"
    return metadata


def _write_resolved_build_metadata(
    manifest: Path,
    native_defaults: Path,
    cfg: Mapping[str, Any],
    build_dir: Path,
) -> Dict[str, Any]:
    python_build = _python_build_metadata(build_dir, cfg["python"]["binding_mode"])
    _atomic_write(
        native_defaults.parent / "resolved-build.yaml",
        render_resolved_manifest(manifest, native_defaults, cfg, python_build),
    )
    return python_build


def _normalized_architecture(machine: str | None = None) -> str:
    value = (machine or platform.machine()).lower()
    return {
        "amd64": "x64",
        "x86_64": "x64",
        "aarch64": "arm64",
    }.get(value, value)


def _artifact_kind(path: Path, installed: Path) -> str:
    if installed.is_dir():
        return "directory"
    if path.parts and path.parts[0] == "bin" and path.suffix != ".dll":
        return "executable"
    if path.suffix in {".a", ".so", ".dylib", ".dll", ".lib", ".pyd"}:
        return "library"
    if "cmake" in path.parts:
        return "cmake-package"
    if path.suffix in {".h", ".hpp"}:
        return "header"
    return "data"


def _core_artifacts(install_dir: Path) -> list[tuple[Path, str]]:
    """Return stable Core install surfaces instead of every generated PDU file."""
    artifacts: list[Path] = []
    directory_roots = (
        Path("include/hakoniwa"),
        Path("lib/cmake/hakoniwa-core"),
        Path("lib/pkgconfig"),
        Path("share/hakoniwa/offset"),
        Path("share/hakoniwa/python/hakoniwa_measurement"),
    )
    for relative in directory_roots:
        if (install_dir / relative).is_dir():
            artifacts.append(relative)

    binary_dir = install_dir / "bin"
    if binary_dir.is_dir():
        artifacts.extend(
            path.relative_to(install_dir)
            for path in binary_dir.iterdir()
            if path.is_file() and path.name in CORE_BIN_FILES
        )

    library_suffixes = {".a", ".so", ".dylib", ".dll", ".lib"}
    library_dir = install_dir / "lib"
    if library_dir.is_dir():
        artifacts.extend(
            path.relative_to(install_dir)
            for path in library_dir.iterdir()
            if path.is_file() and path.suffix.lower() in library_suffixes
        )

    python_dir = install_dir / "share" / "hakoniwa" / "python"
    if python_dir.is_dir():
        artifacts.extend(
            path.relative_to(install_dir)
            for path in python_dir.iterdir()
            if path.is_file() and path.suffix.lower() in {".so", ".pyd"}
        )

    unique = sorted(set(artifacts), key=lambda item: item.as_posix())
    return [
        (relative, _artifact_kind(relative, install_dir / relative))
        for relative in unique
    ]


def write_receipt(
    build_dir: Path,
    install_dir: Path,
    cfg: Mapping[str, Any],
    python_build: Mapping[str, Any],
    state_dir: Path | None = None,
) -> Path:
    root = repo_root()
    receipt_root = install_dir / "share" / "hakoniwa" / "receipts"
    resolved_root = receipt_root / "resolved"
    resolved_root.mkdir(parents=True, exist_ok=True)
    resolved_source = hako_state_dir(state_dir) / "resolved-build.yaml"
    resolved_relative = (
        Path("share")
        / "hakoniwa"
        / "receipts"
        / "resolved"
        / "hakoniwa-core-pro.yaml"
    )
    shutil.copyfile(resolved_source, install_dir / resolved_relative)

    artifacts = _core_artifacts(install_dir)
    if not any(path.as_posix() in {"bin/hako-cmd", "bin/hako-cmd.exe"} for path, _ in artifacts):
        raise HakoError(f"installed hako-cmd not found under: {install_dir}")

    os_name = {
        "Darwin": "macos",
        "Linux": "linux",
        "Windows": "windows",
    }.get(platform.system(), platform.system().lower())
    compiler = (
        "zig" if uses_zig(cfg) else _cmake_cache_value(build_dir, "CMAKE_CXX_COMPILER")
    )
    revision = _command_output(["git", "rev-parse", "HEAD"], root)
    limits = cfg["limits"]
    callback_assets_shared = _effective_callback_assets_shared(build_dir)
    core_shared = _effective_core_shared(build_dir)
    lines = [
        "schema_version: 1",
        "component:",
        "  id: hakoniwa-core-pro",
        "  version: 1.4.2",
        f"  source_revision: {_yaml_scalar(revision)}",
        "platform:",
        f"  os: {_yaml_scalar(os_name)}",
        f"  architecture: {_yaml_scalar(_normalized_architecture())}",
        f"  toolchain: {_yaml_scalar(compiler)}",
        "install:",
        f"  prefix: {_yaml_scalar(install_dir)}",
        "capabilities:",
        "  shared_memory: true",
        "  hako_cmd: true",
        "  python_binding: true",
        "  callback_assets_shared: "
        + ("true" if callback_assets_shared else "false"),
        "  core_shared: " + ("true" if core_shared else "false"),
        "  measurement_library: true",
        "  cmake_package: true",
        "build_limits:",
    ]
    for key, value in limits.items():
        lines.append(f"  {key}: {value}")
    lines.extend(["dependencies: {}", "artifacts:"])
    for artifact, kind in artifacts:
        lines.extend(
            [
                f"  - path: {_yaml_scalar(artifact.as_posix())}",
                f"    kind: {kind}",
            ]
        )
    python_artifacts = [
        path.as_posix()
        for path, _ in artifacts
        if path.name.startswith("hakopy") and path.suffix.lower() in {".so", ".pyd"}
    ]
    if len(python_artifacts) != 1:
        raise HakoError(
            "expected exactly one installed hakopy artifact, found: "
            + (", ".join(python_artifacts) if python_artifacts else "none")
        )
    lines.extend(
        [
            "python:",
            f"  binding_mode: {cfg['python']['binding_mode']}",
            f"  implementation: {_yaml_scalar(python_build['implementation'])}",
            f"  executable: {_yaml_scalar(python_build['executable'])}",
            f"  version: {_yaml_scalar(python_build['version'])}",
            f"  major: {python_build['major']}",
            f"  minor: {python_build['minor']}",
        ]
    )
    if cfg["python"]["binding_mode"] == "abi3":
        lines.extend(
            [
                f"  abi: {_yaml_scalar(python_build['abi'])}",
                f"  abi_floor: {_yaml_scalar(python_build['abi_floor'])}",
            ]
        )
    else:
        lines.append(f"  soabi: {_yaml_scalar(python_build['abi'])}")
    lines.extend(
        [
            f"  extension_suffix: {_yaml_scalar(python_build['extension_suffix'])}",
            f"  artifact: {_yaml_scalar(python_artifacts[0])}",
        ]
    )
    lines.append(f"resolved_manifest: {_yaml_scalar(resolved_relative.as_posix())}")
    receipt_path = receipt_root / "hakoniwa-core-pro.yaml"
    _atomic_write(receipt_path, "\n".join(lines) + "\n")
    return receipt_path


def remove_stale_python_artifacts(
    install_dir: Path, python_build: Mapping[str, Any]
) -> list[Path]:
    python_dir = install_dir / "share" / "hakoniwa" / "python"
    expected = python_dir / str(python_build["artifact_name"])
    if not expected.is_file():
        raise HakoError(f"installed hakopy artifact not found: {expected}")

    removed: list[Path] = []
    for candidate in python_dir.glob("hakopy*"):
        if candidate == expected or not candidate.is_file():
            continue
        if candidate.suffix.lower() not in {".so", ".pyd"}:
            continue
        candidate.unlink()
        removed.append(candidate)
        print(f"Removed stale hakopy artifact: {candidate}")
    return removed


def _resolved_cache_dir(build_dir: Path, key: str, install_dir: Path) -> Path | None:
    value = _cmake_cache_value(build_dir, key)
    if value == "unknown" or not value.strip():
        return None
    path = Path(value)
    if not path.is_absolute():
        path = install_dir / path
    return path.resolve()


def check_install_destinations(build_dir: Path, install_dir: Path) -> None:
    """Refuse an install whose hakopy would land outside the Receipt contract.

    The Receipt lists hakopy under <prefix>/share/hakoniwa/python, so a build
    configured for another Python destination (for example the interpreter's
    site-packages, the CMake default when no prefix was given at build time)
    must not be installed with this prefix: it would write outside the prefix.
    """
    prefix = install_dir.resolve()
    expected = prefix / "share" / "hakoniwa" / "python"
    python_dir = _resolved_cache_dir(build_dir, "HAKO_PYTHON_INSTALL_DIR", prefix)
    if python_dir is not None and python_dir != expected:
        raise HakoError(
            "this build installs hakopy to "
            f"{python_dir}, but `hako.py install --install-dir {install_dir}` "
            f"expects {expected}; rebuild with `hako.py build --install-dir "
            f"{install_dir}` (or --python-install-dir {expected})"
        )
    config_dir = _resolved_cache_dir(build_dir, "HAKO_CORE_CONFIG_INSTALL_DIR", prefix)
    if config_dir is not None and prefix not in (config_dir, *config_dir.parents):
        print(
            "WARNING: the Core config file is installed outside the prefix: "
            f"{config_dir} (set --core-config-dir at build time to keep it "
            "inside the prefix)",
            file=sys.stderr,
        )


def install(
    build_dir: Path,
    install_dir: Path,
    configuration: str,
    cfg: Mapping[str, Any],
    python_build: Mapping[str, Any],
    state_dir: Path | None = None,
) -> int:
    root = repo_root()
    if not (build_dir / "CMakeCache.txt").is_file():
        raise HakoError(
            f"configured build tree not found: {build_dir}; run hako.py build first"
        )
    check_install_destinations(build_dir, install_dir)
    install_dir.mkdir(parents=True, exist_ok=True)
    cmd = ["cmake", "--install", str(build_dir), "--prefix", str(install_dir)]
    if sys.platform == "win32":
        cmd.extend(["--config", configuration])
    print(">", subprocess.list2cmdline(cmd))
    result = subprocess.run(cmd, cwd=root, check=False).returncode
    if result == 0:
        remove_stale_python_artifacts(install_dir, python_build)
        receipt = write_receipt(build_dir, install_dir, cfg, python_build, state_dir)
        print(f"Component Receipt: {receipt}")
    return result


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Standard entry point for hakoniwa-core-pro")
    sub = parser.add_subparsers(dest="command", required=True)

    doctor_parser = sub.add_parser("doctor", help="check build prerequisites")
    doctor_parser.add_argument(
        "--config",
        default=None,
        help=f"user-facing build manifest (default: repository root/{DEFAULT_MANIFEST})",
    )

    build_parser = sub.add_parser("build", help="delegate to the existing platform build")
    build_parser.add_argument(
        "--config",
        default=None,
        help=f"user-facing build manifest (default: repository root/{DEFAULT_MANIFEST})",
    )
    build_parser.add_argument("--build-dir", default=None)
    build_parser.add_argument("--install-dir", default=None)
    build_parser.add_argument("--core-config-dir", default=None)
    build_parser.add_argument("--python-install-dir", default=None)
    build_parser.add_argument("--python-executable", default=None)
    build_parser.add_argument("--core-mmap-dir", default=None)
    build_parser.add_argument("native_args", nargs=argparse.REMAINDER)

    install_parser = sub.add_parser(
        "install", help="install the existing build tree to an explicit local prefix"
    )
    install_parser.add_argument(
        "--config",
        default=None,
        help=f"user-facing build manifest (default: repository root/{DEFAULT_MANIFEST})",
    )
    install_parser.add_argument("--build-dir", default=None)
    install_parser.add_argument("--install-dir", required=True)
    install_parser.add_argument("--configuration", default="Release")
    for command_parser in (doctor_parser, build_parser, install_parser):
        command_parser.add_argument(
            "--state-dir", default=None,
            help="generated state directory (default: repository root/.hako; relative to cwd)",
        )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = create_parser().parse_args(argv)
    manifest, native_defaults, cfg = prepare_build_config(args.config, args.state_dir)
    print(f"Build manifest          : {manifest}")
    print(f"Resolved native defaults: {native_defaults}")

    if args.command == "doctor":
        return doctor(manifest, native_defaults, cfg)
    if args.command == "build":
        root = repo_root()
        build_dir = _explicit_path(
            args.build_dir,
            root / ("build-win" if sys.platform == "win32" else "cmake-build"),
        )
        child_values = {
            "HAKO_BUILD_DIR": str(build_dir),
            "HAKO_INSTALL_PREFIX": (
                str(_explicit_path(args.install_dir, root)) if args.install_dir else None
            ),
            "HAKO_CORE_CONFIG_INSTALL_DIR": (
                str(_explicit_path(args.core_config_dir, root))
                if args.core_config_dir
                else None
            ),
            "HAKO_PYTHON_INSTALL_DIR": (
                str(_explicit_path(args.python_install_dir, root))
                if args.python_install_dir
                else (
                    # Keep hakopy inside the explicit prefix: the Receipt and
                    # `hako.py install` expect <prefix>/share/hakoniwa/python.
                    str(
                        _explicit_path(args.install_dir, root)
                        / "share"
                        / "hakoniwa"
                        / "python"
                    )
                    if args.install_dir
                    else None
                )
            ),
            "HAKO_PYTHON_EXECUTABLE": (
                str(_explicit_path(args.python_executable, root))
                if args.python_executable
                else None
            ),
            "HAKO_PYTHON_BINDING_MODE": cfg["python"]["binding_mode"],
            "HAKO_CALLBACK_ASSETS_SHARED": (
                "ON" if cfg["features"]["callback_assets_shared"] else "OFF"
            ),
            "HAKO_CORE_SHARED": (
                "ON" if cfg["features"]["core_shared"] else "OFF"
            ),
            "HAKO_ENABLE_GTEST": (
                "ON" if cfg["validation"]["tests"] else "OFF"
            ),
            "HAKO_CORE_MMAP_PATH": (
                str(_explicit_path(args.core_mmap_dir, root))
                if args.core_mmap_dir
                else None
            ),
        }
        previous = {key: os.environ.get(key) for key in child_values}
        for key, value in child_values.items():
            if value is not None:
                os.environ[key] = value
        native_args = args.native_args
        if native_args and native_args[0] == "--":
            native_args = native_args[1:]
        try:
            if uses_zig(cfg):
                result = build_with_zig(native_defaults, native_args, cfg)
            else:
                result = build(native_defaults, native_args)
            if result == 0:
                _write_resolved_build_metadata(
                    manifest, native_defaults, cfg, build_dir
                )
            return result
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
    if args.command == "install":
        root = repo_root()
        build_dir = _explicit_path(
            args.build_dir,
            root / ("build-win" if sys.platform == "win32" else "cmake-build"),
        )
        install_dir = _explicit_path(args.install_dir, root)
        python_build = _write_resolved_build_metadata(
            manifest, native_defaults, cfg, build_dir
        )
        return install(
            build_dir,
            install_dir,
            args.configuration,
            cfg,
            python_build,
            native_defaults.parent,
        )
    raise HakoError(f"unsupported command: {args.command}")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except HakoError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(2)
