# CMake toolchain: Windows x64 programs and DLLs with Zig (https://ziglang.org)
# as the C and C++ compiler, without Visual Studio.
#
#   cmake -G Ninja -DCMAKE_TOOLCHAIN_FILE=<this file>
#         [-DZIG_EXECUTABLE=<zig>] [-DZIG_DEF_PYTHON=<python>] ...
#
# Core PRO installs this directory to share/hakoniwa/cmake/zig, so that the
# components built on Core use the same compiler settings.  C++ libraries built
# with Zig (libc++) cannot be linked with those of Visual Studio or GCC.
set(CMAKE_SYSTEM_NAME Windows)
set(CMAKE_SYSTEM_PROCESSOR AMD64)
# Checks of the compiler configure small projects of their own with this file.
list(APPEND CMAKE_TRY_COMPILE_PLATFORM_VARIABLES ZIG_EXECUTABLE ZIG_DEF_PYTHON)
find_program(ZIG_EXECUTABLE zig DOC "Zig, the C and C++ compiler")
if(NOT ZIG_EXECUTABLE)
  message(FATAL_ERROR "zig was not found: put it on PATH or set ZIG_EXECUTABLE")
endif()
find_program(ZIG_DEF_PYTHON NAMES python python3 DOC "Python that runs make_def.py")
if(NOT ZIG_DEF_PYTHON)
  message(FATAL_ERROR "python was not found: put it on PATH or set ZIG_DEF_PYTHON")
endif()
# A part of the command, because projects may overwrite CMAKE_<LANG>_FLAGS.
# -ffp-contract=off: the same floating-point results as the other compilers.
set(_zig_arguments -target x86_64-windows-gnu -ffp-contract=off)
set(CMAKE_C_COMPILER "${ZIG_EXECUTABLE}" cc ${_zig_arguments})
set(CMAKE_CXX_COMPILER "${ZIG_EXECUTABLE}" c++ ${_zig_arguments})

# CMake takes one program without arguments for these.
set(_zig_tools "${CMAKE_BINARY_DIR}/zig-tools")
foreach(_tool ar ranlib rc)
  if(CMAKE_HOST_WIN32)
    set(_zig_tool "${_zig_tools}/zig-${_tool}.cmd")
    file(TO_NATIVE_PATH "${ZIG_EXECUTABLE}" _zig_native)
    set(_zig_text "@\"${_zig_native}\" ${_tool} %*\n")
  else()
    set(_zig_tool "${_zig_tools}/zig-${_tool}")
    set(_zig_text "#!/bin/sh\nexec \"${ZIG_EXECUTABLE}\" ${_tool} \"$@\"\n")
  endif()
  file(WRITE "${_zig_tool}" "${_zig_text}")
  if(NOT CMAKE_HOST_WIN32)
    execute_process(COMMAND chmod +x "${_zig_tool}")
  endif()
  string(TOUPPER ${_tool} _zig_name)
  set(ZIG_TOOL_${_zig_name} "${_zig_tool}")
endforeach()
set(CMAKE_AR "${ZIG_TOOL_AR}" CACHE FILEPATH "zig ar")
set(CMAKE_RANLIB "${ZIG_TOOL_RANLIB}" CACHE FILEPATH "zig ranlib")
set(CMAKE_RC_COMPILER "${ZIG_TOOL_RC}" CACHE FILEPATH "zig rc")

# Read at the end of every project(): DLL names and exports.
list(APPEND CMAKE_PROJECT_INCLUDE "${CMAKE_CURRENT_LIST_DIR}/zig-project.cmake")
list(REMOVE_DUPLICATES CMAKE_PROJECT_INCLUDE)
