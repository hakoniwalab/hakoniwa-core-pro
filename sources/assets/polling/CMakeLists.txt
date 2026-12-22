set(HAKO_CMAKE_VERSION ${HAKO_CMAKE_VERSION})

project(hako-client
    LANGUAGES C CXX
)

message(STATUS "CMAKE_VERSION:${CMAKE_VERSION}" )

set(OS_TYPE "posix")
if(WIN32)
    set(OS_TYPE "win")
endif(WIN32)
MESSAGE(STATUS "OS_TYPE=" ${OS_TYPE})

include(FetchContent)
if(DEFINED HAKO_LOCAL_NLOHMANN_JSON_ROOT AND EXISTS "${HAKO_LOCAL_NLOHMANN_JSON_ROOT}/single_include/nlohmann/json.hpp")
    set(nlohmann_json_SOURCE_DIR "${HAKO_LOCAL_NLOHMANN_JSON_ROOT}")
else()
    FetchContent_Declare(json URL https://github.com/nlohmann/json/releases/download/v3.11.3/json.tar.xz DOWNLOAD_EXTRACT_TIMESTAMP true)
    FetchContent_MakeAvailable(json)
endif()

# ベースとなるソースファイルリスト
set(SHARED_SRC
    src/hako_capi.cpp
    src/hakoniwa_asset_polling.cpp
    src/hako_asset_service_guard.cpp
    ${HAKO_CORE_SOURCE_DIR}/src/hako/hako_asset_impl.cpp
    ${HAKO_CORE_SOURCE_DIR}/src/hako/hako_simevent_impl.cpp
    ${HAKO_CORE_SOURCE_DIR}/src/hako/hako_master_impl.cpp
    ${HAKO_CORE_SOURCE_DIR}/src/hako/core/simulation/time/hako_time.cpp
    ${HAKO_CORE_SOURCE_DIR}/src/hako/core/rpc/hako_internal_rpc.cpp
    ${HAKO_CORE_SOURCE_DIR}/src/hako/utils/hako_share/impl/hako_flock_wait.cpp
    ${HAKO_CORE_SOURCE_DIR}/src/hako/utils/hako_share/impl/hako_process_identity.cpp
    ${HAKO_CORE_SOURCE_DIR}/src/hako/utils/hako_share/impl/hako_sem_flock.cpp
    ${HAKO_CORE_SOURCE_DIR}/src/hako/utils/hako_share/impl/hako_shared_memory_mmap.cpp
    ${HAKO_CORE_SOURCE_DIR}/src/hako/utils/hako_share/impl/hako_utf8_path.cpp
    ${HAKO_CORE_SOURCE_DIR}/src/hako/utils/hako_share/impl/${OS_TYPE}/hako_mmap.cpp
    ${HAKO_CORE_SOURCE_DIR}/src/hako/utils/hako_share/impl/${OS_TYPE}/hako_flock.cpp
    ${HAKO_CORE_SOURCE_DIR}/src/hako/utils/hako_share/impl/hako_shared_memory_factory.cpp
    ${HAKO_CORE_SOURCE_DIR}/src/hako/utils/hako_share/impl/${OS_TYPE}/os_file_io.cpp
    ${HAKO_CORE_SOURCE_DIR}/src/hako/utils/hako_string.cpp
    ${HAKO_CORE_SOURCE_DIR}/src/hako/utils/hako_logger.cpp
    ${HAKO_CORE_PRO_SOURCE_DIR}/core/src/hako_pro_data.cpp
    ${HAKO_CORE_PRO_SOURCE_DIR}/core/src/hako_runtime_error.cpp
    ${HAKO_CORE_PRO_SOURCE_DIR}/core/src/hako_pro_data_recv_event.cpp
    ${HAKO_CORE_PRO_SOURCE_DIR}/core/src/service/hako_pro_data_service.cpp
    ${HAKO_CORE_PRO_SOURCE_DIR}/core/src/service/hako_service_impl_client.cpp
    ${HAKO_CORE_PRO_SOURCE_DIR}/core/src/service/hako_service_impl_server.cpp
    ${HAKO_CORE_PRO_SOURCE_DIR}/core/src/service/hako_service_impl.cpp
    ${HAKO_CORE_PRO_SOURCE_DIR}/core/src/service/hako_service_protocol_client.cpp
    ${HAKO_CORE_PRO_SOURCE_DIR}/core/src/service/hako_service_protocol_server.cpp
    ${HAKO_CORE_PRO_SOURCE_DIR}/assets/polling/src/hako_asset_service.cpp
    ${HAKO_CORE_PRO_SOURCE_DIR}/assets/polling/src/hako_asset_service_server.cpp
    ${HAKO_CORE_PRO_SOURCE_DIR}/assets/polling/src/hako_asset_service_client.cpp
    ${HAKO_CORE_PRO_SOURCE_DIR}/core/src/hako_pro.cpp
)

if(HAKO_CORE_SHARED_EFFECTIVE)
    # Windows + HAKO_CORE_SHARED: the Core state lives only in hako.dll, so
    # shakoc compiles just the polling C API and links the shared Core
    # library instead of embedding its own copy of the Core sources.
    set(SHARED_SRC
        src/hako_capi.cpp
        src/hakoniwa_asset_polling.cpp
        src/hako_asset_service_guard.cpp
        ${HAKO_CORE_PRO_SOURCE_DIR}/assets/polling/src/hako_asset_service.cpp
        ${HAKO_CORE_PRO_SOURCE_DIR}/assets/polling/src/hako_asset_service_server.cpp
        ${HAKO_CORE_PRO_SOURCE_DIR}/assets/polling/src/hako_asset_service_client.cpp
    )
endif()

option(HAKO_SHAKOC_STATIC "Build shakoc as a static library" OFF)

set(HAKO_SHAKOC_LIBRARY_TYPE SHARED)
if((WIN32 AND NOT HAKO_WIN32_SHARED_LIBS) OR HAKO_SHAKOC_STATIC)
    set(HAKO_SHAKOC_LIBRARY_TYPE STATIC)
endif()

add_library(
    shakoc ${HAKO_SHAKOC_LIBRARY_TYPE}
    ${SHARED_SRC}
)
# POSIX特有のファイルをWIN32ではない場合にのみ追加
if(NOT WIN32)
    target_sources(shakoc PRIVATE
        ${HAKO_CORE_SOURCE_DIR}/src/hako/utils/hako_share/impl/posix/hako_shared_memory_shm.cpp
        ${HAKO_CORE_SOURCE_DIR}/src/hako/utils/hako_share/impl/posix/hako_sem.cpp
    )
endif()
if(MSVC)
elseif(WIN32)
    target_link_libraries(shakoc stdc++)
endif()

if (NOT WIN32)
    set(PTHREAD_LIB -pthread)
else()
    set(PTHREAD_LIB "")
endif()

target_link_libraries(
    shakoc 
    ${PTHREAD_LIB}
    ${HAKO_PYTHON_LIBS}
)
if(HAKO_CORE_SHARED_EFFECTIVE)
    target_link_libraries(shakoc hako)
endif()


target_include_directories(
    shakoc
    PUBLIC
        $<BUILD_INTERFACE:${HAKO_INC_DIR}>
        $<BUILD_INTERFACE:${HAKO_PDU_SOURCE_DIR}>
        $<INSTALL_INTERFACE:${CMAKE_INSTALL_INCLUDEDIR}/hakoniwa>
        $<INSTALL_INTERFACE:${CMAKE_INSTALL_INCLUDEDIR}/hakoniwa/pdu>
    PRIVATE
        /usr/local/include
        ${HAKO_CORE_SOURCE_DIR}/src/include
        ${HAKO_CORE_SOURCE_DIR}/src/hako
        ${nlohmann_json_SOURCE_DIR}/single_include
        ${HAKO_CORE_PRO_SOURCE_DIR}/core/include
        ${HAKO_CORE_PRO_SOURCE_DIR}/core/src/service
)

set_target_properties(shakoc PROPERTIES VERSION 1.0.0 SOVERSION 1)

install(TARGETS shakoc
    EXPORT hakoniwa-core-targets
    RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR}
    LIBRARY DESTINATION ${CMAKE_INSTALL_LIBDIR}
    ARCHIVE DESTINATION ${CMAKE_INSTALL_LIBDIR}
    INCLUDES DESTINATION ${CMAKE_INSTALL_INCLUDEDIR}
)
