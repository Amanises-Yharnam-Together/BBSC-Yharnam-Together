# SPDX-License-Identifier: GPL-2.0-or-later
# BBSC's co-op for the Mac runtime (bloodborne-native/bloodborne-mac): libbbcoop.dylib, the network
# and PSN libraries with the shadNet client and the seamless co-op code, as upstream builds them into
# libbbgpu (bbport/gpu/CMakeLists.txt; the source lists below are read from there), behind the
# runtime's plugin interface (gpu/bb_plugin.h) and exporting its online module interface
# (gpu/bbnet/bbnet.h) and bbport/gpu/bbcoop.h.
#
#   cmake -S mac -B build -G Ninja -DBB_DEPS=<deps> -DBB_RUNTIME=<runtime checkout>
#   cmake --build build
#
# BB_DEPS: the static libraries the runtime is built with (its ci/ or build.sh makes them).
cmake_minimum_required(VERSION 3.24)
if (NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE RelWithDebInfo CACHE STRING "" FORCE)
endif()
set(CMAKE_OSX_ARCHITECTURES arm64 CACHE STRING "")
set(CMAKE_OSX_DEPLOYMENT_TARGET 15.0 CACHE STRING "")
set(BB_DEPS "" CACHE PATH "The runtime's static dependencies (macos-arm64)")
set(BB_RUNTIME "" CACHE PATH "A checkout of the runtime (its submodules bbcpu and gpu/third_party/imgui filled)")
if (NOT EXISTS "${BB_DEPS}/lib/libprotobuf.a" OR NOT EXISTS "${BB_RUNTIME}/gpu/bb_plugin.h")
    message(FATAL_ERROR "Set BB_DEPS and BB_RUNTIME (see the top of this file)")
endif()
list(PREPEND CMAKE_PREFIX_PATH "${BB_DEPS}")
# Only those: a Homebrew library of the same name would not run on another Mac.
set(CMAKE_IGNORE_PREFIX_PATH /opt/homebrew /usr/local)
project(bbcoop LANGUAGES C CXX ASM)
set(CMAKE_CXX_STANDARD 23)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)
set(CMAKE_OPTIMIZE_DEPENDENCIES ON)

# As upstream: a release build has no cheats, save editor, debug tools or autoplay, and its log file
# keeps warnings and worse. The default is the dev build the rig drives.
option(BB_PRODUCTION "Release build: no cheats, save editor, debug tools or autoplay" OFF)
if (BB_PRODUCTION)
    add_compile_definitions(BB_PRODUCTION=1)
else()
    add_compile_definitions(BB_PRODUCTION=0)
endif()

get_filename_component(BBSC "${CMAKE_CURRENT_SOURCE_DIR}/.." ABSOLUTE)
set(BB_GPU ${BBSC}/bbport/gpu)
set(BB_EMULATOR_SRC ${BBSC}/emulator/src)
set(BB_SERVER_SRC ${BBSC}/server)

find_package(Protobuf CONFIG REQUIRED)
find_package(OpenSSL REQUIRED)
find_package(ZLIB REQUIRED)
find_package(fmt REQUIRED)
find_package(Boost REQUIRED)
find_package(magic_enum REQUIRED)
find_package(nlohmann_json CONFIG REQUIRED)
find_package(Zydis REQUIRED)
find_path(VULKAN_HEADERS vulkan/vulkan.h PATHS ${BB_DEPS}/include REQUIRED)
find_path(EPOLL_SHIM_INCLUDE sys/epoll.h PATH_SUFFIXES libepoll-shim REQUIRED)
find_library(EPOLL_SHIM_LIBRARY epoll-shim REQUIRED)

# ---- Sources: upstream's lists -------------------------------------------------------------------
# The co-op files are named one by one in upstream's list; reading it from there keeps this build
# right when a release adds one.
file(READ ${BB_GPU}/CMakeLists.txt UPSTREAM)
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS ${BB_GPU}/CMakeLists.txt)
string(REGEX MATCH "set\\(BBCOOP_SOURCES \\\${BBCOOP_SOURCES}([^)]*)\\)" FOUND "${UPSTREAM}")
if (NOT FOUND)
    message(FATAL_ERROR "bbport/gpu/CMakeLists.txt has no BBCOOP_SOURCES list any more: update mac/CMakeLists.txt")
endif()
string(CONFIGURE "${CMAKE_MATCH_1}" NAMED_SOURCES)
separate_arguments(NAMED_SOURCES UNIX_COMMAND "${NAMED_SOURCES}")
file(GLOB BBCOOP_SOURCES CONFIGURE_DEPENDS ${BB_GPU}/bbcoop/*.cpp)
list(APPEND BBCOOP_SOURCES ${NAMED_SOURCES})
file(GLOB_RECURSE BBNET_SOURCES CONFIGURE_DEPENDS ${BB_EMULATOR_SRC}/core/libraries/network/*.cpp
    ${BB_EMULATOR_SRC}/core/libraries/np/*.cpp ${BB_EMULATOR_SRC}/shadnet/*.cpp)
list(FILTER BBNET_SOURCES EXCLUDE REGEX
    "np_trophy|trophy_ui|np_sns_facebook_dialog|np_profile_dialog/|np_commerce/")
# Hooks: x86 trampolines there, the runtime's here (mac/bbcoop/guest_hooks.cpp).
list(FILTER BBCOOP_SOURCES EXCLUDE REGEX "bbcoop/guest_hooks\\.cpp$|core/guest_hook\\.cpp$")
# What libbbgpu gives them upstream: its log (the runtime's has no file) and small helpers.
set(COMMON_SOURCES ${BB_GPU}/shim/common/logging/log.cpp ${BB_GPU}/shim/common/assert.cpp
    ${BB_GPU}/shadps4/common/error.cpp ${BB_GPU}/shadps4/common/io_file.cpp
    ${BB_GPU}/shadps4/common/native_clock.cpp
    ${BB_GPU}/shadps4/common/path_util.cpp ${BB_GPU}/shadps4/common/rdtsc.cpp
    ${BB_GPU}/shadps4/common/string_util.cpp ${BB_GPU}/shadps4/common/thread.cpp)
file(GLOB MAC_SOURCES CONFIGURE_DEPENDS bbcoop/*.cpp bbnet/*.cpp)

set(PROTO_OUT ${CMAKE_CURRENT_BINARY_DIR}/proto)
file(MAKE_DIRECTORY ${PROTO_OUT})
foreach(PROTO IN ITEMS src/shadnet coop/coop)
    get_filename_component(NAME ${PROTO} NAME)
    get_filename_component(FOLDER ${BB_SERVER_SRC}/${PROTO} DIRECTORY)
    add_custom_command(OUTPUT ${PROTO_OUT}/${NAME}.pb.cc ${PROTO_OUT}/${NAME}.pb.h
        COMMAND protobuf::protoc --proto_path=${FOLDER} --cpp_out=${PROTO_OUT} ${FOLDER}/${NAME}.proto
        DEPENDS ${FOLDER}/${NAME}.proto VERBATIM)
    list(APPEND PROTO_SOURCES ${PROTO_OUT}/${NAME}.pb.cc)
endforeach()
# The build's revision for the log, refreshed at every build (bbcoop/revision.cmake).
add_custom_target(bbcoop_revision
    COMMAND ${CMAKE_COMMAND} -DOUT=${CMAKE_CURRENT_BINARY_DIR}/include/bbcoop_revision.h
            -DSOURCE=${BB_GPU} -P ${BB_GPU}/bbcoop/revision.cmake
    BYPRODUCTS ${CMAKE_CURRENT_BINARY_DIR}/include/bbcoop_revision.h)

# ---- The module ----------------------------------------------------------------------------------
# Its objects first: the tests (tests/) link them too.
add_library(bbcoop_objects OBJECT ${BBNET_SOURCES} ${BBCOOP_SOURCES} ${COMMON_SOURCES} ${MAC_SOURCES}
    ${PROTO_SOURCES} ${BB_GPU}/bbnet/bbnet_glue.cpp)
add_dependencies(bbcoop_objects bbcoop_revision)
# The port's own headers go first, as upstream; the runtime's last, for its interface only.
target_include_directories(bbcoop_objects PUBLIC ${BB_GPU}/shim ${BB_GPU}/shadps4 ${BB_GPU} ${PROTO_OUT}
    ${CMAKE_CURRENT_BINARY_DIR}/include ${BB_RUNTIME}/gpu/third_party/imgui
    ${BB_GPU}/third_party/httplib ${BB_EMULATOR_SRC} ${BB_SERVER_SRC} ${EPOLL_SHIM_INCLUDE}
    ${VULKAN_HEADERS} ${BB_RUNTIME}/gpu)
# As upstream (bbport/gpu/CMakeLists.txt says why each is on).
target_compile_definitions(bbcoop_objects PUBLIC BLOODBORNE_PARTY_DEATH_ALWAYS=1 BLOODBORNE_PARTY_HUD=1
    BLOODBORNE_NATIVE_PORT=1 CPPHTTPLIB_OPENSSL_SUPPORT CPPHTTPLIB_ZLIB_SUPPORT
    BOOST_ASIO_STANDALONE)
target_compile_definitions(bbcoop_objects PRIVATE NDEBUG)
target_compile_options(bbcoop_objects PUBLIC -Wno-deprecated-declarations
    -Wno-missing-field-initializers -fno-omit-frame-pointer)
target_compile_options(bbcoop_objects PRIVATE -fvisibility=hidden -fvisibility-inlines-hidden)
# bbcoop.h's functions are defined there; the link's list below decides what leaves the module.
file(GLOB INTERFACE_SOURCES CONFIGURE_DEPENDS ${BB_GPU}/bbcoop/*.cpp)
set_source_files_properties(${INTERFACE_SOURCES} PROPERTIES COMPILE_OPTIONS -fvisibility=default)
target_link_libraries(bbcoop_objects PUBLIC nlohmann_json::nlohmann_json protobuf::libprotobuf
    OpenSSL::SSL OpenSSL::Crypto ZLIB::ZLIB fmt::fmt Boost::headers magic_enum::magic_enum
    Zydis::Zydis ${EPOLL_SHIM_LIBRARY} "-framework Security" "-framework CoreFoundation")
target_link_directories(bbcoop_objects PUBLIC ${BB_DEPS}/lib) # Zydis names Zycore by -lZycore

add_library(bbcoop SHARED)
target_link_libraries(bbcoop PRIVATE bbcoop_objects)
# Only the module's interface is exported. What bb-probe and libbbgpu give it (gpu/bb_plugin.h, the
# runtime's C functions, libbbgpu's sceKernel* helpers) is named one by one: anything else that is
# missing fails here, not when a player starts the game.
set(FROM_THE_RUNTIME _bb_plugin_call _bb_plugin_hook _bb_plugin_unhook _bb_plugin_write_code
    _bb_plugin_is_guest_code _bb_plugin_return_address _runtime_memory_protection
    _runtime_memory_generation _runtime_trophy_unlock_from_party _runtime_thread_spawn
    _runtime_thread_join_spawned _runtime_restarting
    __ZN9Libraries6Kernel15sceKernelUsleepEj __ZN9Libraries6Kernel23sceKernelGetProcessTimeEv
    __ZN9Libraries6Kernel30sceKernelGetCompiledSdkVersionEPi __ZN9Libraries6Kernel7__ErrorEv)
list(TRANSFORM FROM_THE_RUNTIME PREPEND "-Wl,-U,")
target_link_options(bbcoop PRIVATE ${FROM_THE_RUNTIME} "-Wl,-exported_symbol,_bbnet_*"
    "-Wl,-exported_symbol,_bbcoop_*" -Wl,-dead_strip -Wl,-dead_strip_dylibs)
set_target_properties(bbcoop PROPERTIES BUILD_RPATH "@loader_path" INSTALL_RPATH "@loader_path"
    LIBRARY_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}")

option(BUILD_TESTING "The module's tests (mac/tests)" ON)
if (BUILD_TESTING AND EXISTS ${CMAKE_CURRENT_SOURCE_DIR}/tests/CMakeLists.txt)
    enable_testing()
    add_subdirectory(tests)
endif()
