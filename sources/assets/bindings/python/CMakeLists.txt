cmake_minimum_required(VERSION 3.12)

project(hakoniwa_python_project
    LANGUAGES C CXX
)

# モダンCMakeのみサポート
if(${CMAKE_VERSION} VERSION_LESS 3.12)
    message(FATAL_ERROR "CMake 3.12 or higher is required.")
endif()

set(
    HAKO_PYTHON_EXECUTABLE
    ""
    CACHE FILEPATH
    "Explicit Python interpreter used to build hakopy"
)
set(_HAKO_PYTHON_BINDING_MODE_WAS_SET FALSE)
if(DEFINED HAKO_PYTHON_BINDING_MODE)
    set(_HAKO_PYTHON_BINDING_MODE_WAS_SET TRUE)
endif()

if(_HAKO_PYTHON_BINDING_MODE_WAS_SET AND DEFINED HAKO_PYTHON_WITH_SOABI)
    message(FATAL_ERROR
        "HAKO_PYTHON_BINDING_MODE and deprecated HAKO_PYTHON_WITH_SOABI "
        "cannot be specified together"
    )
endif()

if(NOT _HAKO_PYTHON_BINDING_MODE_WAS_SET AND DEFINED HAKO_PYTHON_WITH_SOABI)
    string(TOUPPER "${HAKO_PYTHON_WITH_SOABI}" _HAKO_PYTHON_WITH_SOABI)
    if(_HAKO_PYTHON_WITH_SOABI STREQUAL "ON")
        set(_HAKO_PYTHON_BINDING_MODE_DEFAULT "soabi")
    elseif(_HAKO_PYTHON_WITH_SOABI STREQUAL "OFF")
        set(_HAKO_PYTHON_BINDING_MODE_DEFAULT "legacy")
    else()
        message(FATAL_ERROR
            "HAKO_PYTHON_WITH_SOABI accepts only ON or OFF; got: "
            "${HAKO_PYTHON_WITH_SOABI}"
        )
    endif()
    message(DEPRECATION
        "HAKO_PYTHON_WITH_SOABI is deprecated; use "
        "HAKO_PYTHON_BINDING_MODE=${_HAKO_PYTHON_BINDING_MODE_DEFAULT}"
    )
    # Do not retain both cache keys: a later reconfigure must not look like a
    # caller supplied the old and new options together.
    unset(HAKO_PYTHON_WITH_SOABI CACHE)
    unset(HAKO_PYTHON_WITH_SOABI)
else()
    set(_HAKO_PYTHON_BINDING_MODE_DEFAULT "abi3")
endif()

set(
    HAKO_PYTHON_BINDING_MODE
    "${_HAKO_PYTHON_BINDING_MODE_DEFAULT}"
    CACHE STRING
    "hakopy binding mode: abi3, soabi, or legacy"
)
set_property(CACHE HAKO_PYTHON_BINDING_MODE PROPERTY STRINGS abi3 soabi legacy)
set(_HAKO_PYTHON_BINDING_MODES abi3 soabi legacy)
if(NOT HAKO_PYTHON_BINDING_MODE IN_LIST _HAKO_PYTHON_BINDING_MODES)
    message(FATAL_ERROR
        "HAKO_PYTHON_BINDING_MODE must be abi3, soabi, or legacy; got: "
        "${HAKO_PYTHON_BINDING_MODE}"
    )
endif()

if(HAKO_PYTHON_EXECUTABLE)
    message(STATUS "Using explicitly selected Python: ${HAKO_PYTHON_EXECUTABLE}")
    set(Python_EXECUTABLE "${HAKO_PYTHON_EXECUTABLE}" CACHE FILEPATH "" FORCE)
elseif(UNIX)
    execute_process(
        COMMAND pyenv which python
        RESULT_VARIABLE PYENV_FOUND
        OUTPUT_VARIABLE PYENV_PYTHON_PATH
        OUTPUT_STRIP_TRAILING_WHITESPACE
    )

    message(STATUS "PYENV_FOUND:${PYENV_FOUND}")

    if(PYENV_FOUND EQUAL 0)
        message(STATUS "pyenv detected, using pyenv Python.")
        set(Python_EXECUTABLE "${PYENV_PYTHON_PATH}" CACHE FILEPATH "" FORCE)
    else()
        message(WARNING "pyenv was not found. Falling back to system Python.")
    endif()
endif()

if(HAKO_PYTHON_BINDING_MODE STREQUAL "abi3")
    find_package(Python 3.12 COMPONENTS Interpreter Development.SABIModule REQUIRED)
    Python_add_library(
        hako_asset_python MODULE USE_SABI 3.12 WITH_SOABI
        src/hako_asset_python.cpp
    )
    set(HAKO_PYTHON_LIBS Python::SABIModule)
elseif(HAKO_PYTHON_BINDING_MODE STREQUAL "soabi")
    find_package(Python COMPONENTS Interpreter Development.Module REQUIRED)
    Python_add_library(
        hako_asset_python MODULE WITH_SOABI
        src/hako_asset_python.cpp
    )
    set(HAKO_PYTHON_LIBS Python::Module)
else()
    find_package(Python COMPONENTS Interpreter Development REQUIRED)
    add_library(
        hako_asset_python SHARED
        src/hako_asset_python.cpp
    )
    set(HAKO_PYTHON_LIBS ${Python_LIBRARIES})
endif()

# OSごとに分岐
if(WIN32)
    message(STATUS "Configuring for Windows")
    if(MSVC)
        target_compile_options(
            hako_asset_python PRIVATE
            /wd4514 /wd4100 # Windows特有の警告無効化
        )
    endif()
elseif(UNIX)
    message(STATUS "Configuring for Unix-like system (Ubuntu/Mac)")
    include_directories(${Python_INCLUDE_DIRS})
    target_compile_options(
        hako_asset_python PRIVATE
        -Wall -Wextra # Unix系の警告設定
    )
else()
    message(FATAL_ERROR "Unknown platform!")
endif()

message(STATUS "CMAKE_VERSION:${CMAKE_VERSION}" )
message(STATUS "HAKO_PYTHON_BINDING_MODE:${HAKO_PYTHON_BINDING_MODE}" )
message(STATUS "Python_EXECUTABLE:${Python_EXECUTABLE}" )
message(STATUS "Python_VERSION:${Python_VERSION}" )
message(STATUS "Python_SOABI:${Python_SOABI}" )
message(STATUS "PYTHON_INCLUDE_DIRS:${PYTHON_INCLUDE_DIRS}" )
message(STATUS "Python_INCLUDE_DIRS:${Python_INCLUDE_DIRS}" )
message(STATUS "PYTHON_LIBRARIES:${PYTHON_LIBRARIES}" )
message(STATUS "Python_LIBRARIES:${Python_LIBRARIES}" )
message(STATUS "Python_LIBRARY_DIRS:${Python_LIBRARY_DIRS}" )

# Keep the interpreter paired with this extension available to CTest.  Using
# the independently discovered Python3 interpreter can cross Python ABIs.
set(
    HAKO_PYTHON_RUNTIME_EXECUTABLE
    "${Python_EXECUTABLE}"
    CACHE INTERNAL
    "Python interpreter used to execute build-tree hakopy tests"
)

# インクルードディレクトリの設定
target_include_directories(
    hako_asset_python PRIVATE
    ${Python_INCLUDE_DIRS}
    ${HAKO_INC_DIR}
    ${nlohmann_json_SOURCE_DIR}/single_include
    ${HAKO_CORE_SOURCE_DIR}/src/hako
    ${HAKO_CORE_SOURCE_DIR}/src/include
    ${HAKO_CORE_PRO_SOURCE_DIR}/core/include
)

# リンクライブラリの設定
target_link_libraries(
    hako_asset_python PRIVATE
    assets
    ${HAKO_PYTHON_LIBS}
)

# 出力されるファイル名をlibhako_asset_python.soからhakopy.soに変更
set_target_properties(hako_asset_python PROPERTIES
    PREFIX ""  # lib 前置きを消す
    OUTPUT_NAME "hakopy"
)

# Legacy mode keeps the historical untagged extension filename. SOABI mode
# leaves the suffix selected by Python_add_library(... WITH_SOABI).
# - Windows: .pyd
# - macOS: .so
# - Linux: .so (デフォルト)
if(HAKO_PYTHON_BINDING_MODE STREQUAL "legacy")
    if(WIN32)
        set_target_properties(hako_asset_python PROPERTIES SUFFIX ".pyd")
    elseif(APPLE)
        set_target_properties(hako_asset_python PROPERTIES SUFFIX ".so")
    endif()
elseif(HAKO_PYTHON_BINDING_MODE STREQUAL "abi3" AND NOT WIN32)
    # FindPython takes the first ".abi*" suffix of the building interpreter.
    # Up to Python 3.14 that is ".abi3.so"; 3.15 lists a platform-tagged one
    # first (".abi3-darwin.so"), which 3.12-3.14 cannot import. One extension
    # serves 3.12 and later, so keep the name all of them accept (and that
    # tools/hako.py records).
    set_target_properties(hako_asset_python PROPERTIES SUFFIX ".abi3.so")
endif()

# ライブラリをインストールする設定
set(
    HAKO_PYTHON_INSTALL_DIR
    "${Python_SITELIB}"
    CACHE PATH
    "Install destination for hakopy (absolute or relative to CMAKE_INSTALL_PREFIX)"
)
# hakopy finds <prefix>/lib relative to its own install directory (no absolute
# path baked in, so a moved Foundation workspace keeps working).
if(IS_ABSOLUTE "${HAKO_PYTHON_INSTALL_DIR}")
    set(_HAKO_PYTHON_INSTALL_ABS "${HAKO_PYTHON_INSTALL_DIR}")
else()
    set(_HAKO_PYTHON_INSTALL_ABS "${CMAKE_INSTALL_PREFIX}/${HAKO_PYTHON_INSTALL_DIR}")
endif()
file(RELATIVE_PATH _HAKO_PYTHON_TO_LIB
    "${_HAKO_PYTHON_INSTALL_ABS}" "${CMAKE_INSTALL_PREFIX}/lib")
if(APPLE)
    set_target_properties(hako_asset_python PROPERTIES
        INSTALL_RPATH "@loader_path/${_HAKO_PYTHON_TO_LIB}"
    )
elseif(UNIX)
    set_target_properties(hako_asset_python PROPERTIES
        INSTALL_RPATH "$ORIGIN/${_HAKO_PYTHON_TO_LIB}"
    )
endif()

install(TARGETS hako_asset_python
    LIBRARY DESTINATION "${HAKO_PYTHON_INSTALL_DIR}"
    RUNTIME DESTINATION "${HAKO_PYTHON_INSTALL_DIR}"
)
install(
    DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/hakoniwa_measurement"
    DESTINATION "${HAKO_PYTHON_INSTALL_DIR}"
    FILES_MATCHING PATTERN "*.py"
)
