# Included by zig-windows.cmake at the end of every project().
# The DLL names of the Visual Studio build: hako.dll, not libhako.dll.
set(CMAKE_SHARED_LIBRARY_PREFIX "")
set(CMAKE_SHARED_MODULE_PREFIX "")

# "#pragma comment(lib, ...)" of Boost.Asio and others is for Visual Studio only.
foreach(_lang C CXX)
  if(NOT CMAKE_${_lang}_STANDARD_LIBRARIES MATCHES "mswsock")
    string(APPEND CMAKE_${_lang}_STANDARD_LIBRARIES " -lws2_32 -lmswsock")
  endif()
endforeach()

# Zig ignores -Wl,--export-all-symbols, without a warning, and CMake has no
# WINDOWS_EXPORT_ALL_SYMBOLS for this kind of compiler.  Every DLL is linked
# with a module definition file made from its own objects.
foreach(_lang C CXX)
  if(CMAKE_${_lang}_CREATE_SHARED_LIBRARY
      AND NOT CMAKE_${_lang}_CREATE_SHARED_LIBRARY MATCHES "make_def")
    string(REPLACE "<OBJECTS>" "<OBJECTS> <TARGET>.def" _zig_rule
      "${CMAKE_${_lang}_CREATE_SHARED_LIBRARY}")
    set(CMAKE_${_lang}_CREATE_SHARED_LIBRARY
      "\"${ZIG_DEF_PYTHON}\" -I \"${CMAKE_CURRENT_LIST_DIR}/make_def.py\" <TARGET>.def <OBJECTS>"
      "${_zig_rule}")
  endif()
endforeach()
