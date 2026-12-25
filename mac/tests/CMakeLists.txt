# SPDX-License-Identifier: GPL-2.0-or-later
# The module's tests. `ctest` in the build folder runs them; BLOODBORNE_EBOOT=<eboot.bin, 01.09>
# in the environment adds those that read the game (it is only read).

# ---- Upstream's co-op unit tests -----------------------------------------------------------------
# The list is upstream's (emulator/tests/CMakeLists.txt).
set(UNIT ${BBSC}/emulator/tests)
file(READ ${UNIT}/CMakeLists.txt UPSTREAM_TESTS)
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS ${UNIT}/CMakeLists.txt)
string(REGEX MATCH "add_executable\\(shadps4_bloodborne_test([^)]*)\\)" FOUND "${UPSTREAM_TESTS}")
if (NOT FOUND)
    message(FATAL_ERROR "emulator/tests/CMakeLists.txt has no shadps4_bloodborne_test any more: update mac/tests/CMakeLists.txt")
endif()
string(REPLACE "\${CMAKE_SOURCE_DIR}" "${BBSC}/emulator" UNIT_SOURCES "${CMAKE_MATCH_1}")
string(REPLACE "\${COOP_TEST_PROTO_OUT}" "${PROTO_OUT}" UNIT_SOURCES "${UNIT_SOURCES}")
separate_arguments(UNIT_SOURCES UNIX_COMMAND "${UNIT_SOURCES}")
list(TRANSFORM UNIT_SOURCES PREPEND "${UNIT}/" REGEX "^bloodborne/")
set_source_files_properties(${PROTO_OUT}/coop.pb.cc PROPERTIES GENERATED TRUE)
add_executable(bloodborne-test ${UNIT_SOURCES} no_guest_code.cpp)
add_dependencies(bloodborne-test bbcoop_objects) # makes coop.pb.*
target_include_directories(bloodborne-test PRIVATE ${BB_EMULATOR_SRC} ${BB_SERVER_SRC} ${PROTO_OUT}
    ${BB_RUNTIME}/gpu)
target_compile_definitions(bloodborne-test PRIVATE
    BLOODBORNE_COOP_SITES="${BBSC}/bbport/patches/coop-sites.json"
    BLOODBORNE_FLAG_RULES="${UNIT}/bloodborne/flag_rules_expected.txt"
    BLOODBORNE_TRACES="${UNIT}/bloodborne/traces")
target_link_libraries(bloodborne-test PRIVATE fmt::fmt protobuf::libprotobuf)
find_package(GTest QUIET)
if (GTest_FOUND)
    target_link_libraries(bloodborne-test PRIVATE GTest::gtest_main)
else()
    target_sources(bloodborne-test PRIVATE gtest-stand-in/main.cpp)
    target_include_directories(bloodborne-test PRIVATE gtest-stand-in)
endif()
add_test(NAME bloodborne-test COMMAND bloodborne-test)

# ---- On the runtime's CPU layer ------------------------------------------------------------------
# The host loads a module as bb-probe does. The runtime's hook engine and plugin interface are its
# own sources (gpu/shim), its CPU layer the bbcpu submodule's.
file(GLOB BB_CPU_SOURCES CONFIGURE_DEPENDS ${BB_RUNTIME}/bbcpu/src/cpu/*.c ${BB_RUNTIME}/bbcpu/src/cpu/*.S)
if (NOT BB_CPU_SOURCES)
    message(FATAL_ERROR "${BB_RUNTIME}/bbcpu is empty: git submodule update --init bbcpu")
endif()
add_library(bbcpu STATIC ${BB_CPU_SOURCES})
target_compile_options(bbcpu PRIVATE $<$<COMPILE_LANGUAGE:C>:-std=gnu11> -UNDEBUG -w)
target_include_directories(bbcpu PRIVATE ${BB_DEPS}/include)
add_library(runtime-side OBJECT runtime_stand_ins.cpp ${BB_RUNTIME}/gpu/shim/bb_plugin.cpp
    ${BB_RUNTIME}/gpu/shim/bbport_guest_code_hooks.cpp)
target_include_directories(runtime-side PRIVATE ${BB_RUNTIME}/gpu ${BB_RUNTIME}/gpu/shim
    ${BB_RUNTIME}/bbcpu/src ${BB_RUNTIME}/src)
target_link_libraries(runtime-side PUBLIC bbcpu Zydis::Zydis)
target_link_directories(runtime-side PUBLIC ${BB_DEPS}/lib)
add_executable(runtime-host runtime_host.cpp)
target_link_libraries(runtime-host PRIVATE runtime-side)
set_target_properties(runtime-host PROPERTIES ENABLE_EXPORTS ON) # the module finds bb_plugin_* there

# Functions in x86-64 code, taken out of the library file (never run by the host itself).
add_custom_command(OUTPUT guest_code.bin
    COMMAND ${CMAKE_C_COMPILER} -target x86_64-apple-macos15 -O1 -fno-jump-tables -fno-stack-protector
            -fno-builtin -w -shared
            ${CMAKE_CURRENT_SOURCE_DIR}/guest_code.c -o guest_code.dylib
    COMMAND segedit guest_code.dylib -extract __TEXT __text guest_code.bin
    DEPENDS guest_code.c VERBATIM)
add_custom_target(guest-code DEPENDS guest_code.bin)

add_library(module-test MODULE test_guest_calls.cpp test_memory.cpp test_network.cpp)
target_include_directories(module-test PRIVATE ${BB_RUNTIME}/bbcpu/src)
target_compile_options(module-test PRIVATE -fvisibility=hidden)
target_link_libraries(module-test PRIVATE bbcoop_objects)
target_link_options(module-test PRIVATE ${FROM_THE_RUNTIME} -Wl,-U,_bbcpu_add_guest_code)
add_dependencies(module-test guest-code)
# Translated, and interpreted (BB_JIT=0).
foreach (JIT IN ITEMS 1 0)
    add_test(NAME guest-calls-jit${JIT} COMMAND runtime-host $<TARGET_FILE:module-test> test_guest_calls
        ${CMAKE_CURRENT_BINARY_DIR}/guest_code.bin)
    set_tests_properties(guest-calls-jit${JIT} PROPERTIES ENVIRONMENT
        "BB_JIT=${JIT};BB_GPU_USER_DIR=${CMAKE_CURRENT_BINARY_DIR};BB_LOG_FILE=${CMAKE_CURRENT_BINARY_DIR}/guest-calls-jit${JIT}.log")
endforeach()

add_test(NAME memory COMMAND runtime-host $<TARGET_FILE:module-test> test_memory)

add_test(NAME network COMMAND runtime-host $<TARGET_FILE:module-test> test_network)
set_tests_properties(network PROPERTIES ENVIRONMENT
    "BB_GPU_USER_DIR=${CMAKE_CURRENT_BINARY_DIR};BB_LOG_FILE=${CMAKE_CURRENT_BINARY_DIR}/network.log;SHADPS4_NET_FIREWALL=127.0.0.1:*")

# Upstream's network tests (its shadps4_http_test), with the module's own code in place of its stubs.
file(GLOB NETWORK_TESTS CONFIGURE_DEPENDS ${UNIT}/network/test_*.cpp)
add_library(http-test MODULE ${NETWORK_TESTS} ${UNIT}/stubs/kernel_stub.cpp)
target_include_directories(http-test PRIVATE ${BB_EMULATOR_SRC} ${BB_SERVER_SRC} ${BBSC}/emulator)
target_compile_definitions(http-test PRIVATE
    BLOODBORNE_SERVER_LINK_CONTRACTS="${BB_SERVER_SRC}/tests/contracts/server_link_frames.txt")
target_link_libraries(http-test PRIVATE bbcoop_objects)
target_link_options(http-test PRIVATE ${FROM_THE_RUNTIME})
if (GTest_FOUND)
    target_link_libraries(http-test PRIVATE -Wl,-force_load,$<TARGET_FILE:GTest::gtest_main> GTest::gtest)
else()
    target_sources(http-test PRIVATE gtest-stand-in/main.cpp)
    target_include_directories(http-test PRIVATE gtest-stand-in)
endif()
add_test(NAME http-test COMMAND runtime-host $<TARGET_FILE:http-test> main)
set_tests_properties(http-test PROPERTIES ENVIRONMENT "BB_GPU_USER_DIR=${CMAKE_CURRENT_BINARY_DIR}")

# Co-op installed over the game's image, with the patches of each frame rate the launcher offers.
add_executable(install-test test_install.cpp ${BB_RUNTIME}/src/runtime_prepare.c
    ${BB_RUNTIME}/src/runtime_patches.c)
target_include_directories(install-test PRIVATE ${BB_RUNTIME}/src ${BB_RUNTIME}/gpu ${BB_EMULATOR_SRC})
target_compile_options(install-test PRIVATE -w)
target_link_libraries(install-test PRIVATE runtime-side)
set_target_properties(install-test PROPERTIES ENABLE_EXPORTS ON)
add_dependencies(install-test bbcoop)
if (DEFINED ENV{BLOODBORNE_EBOOT})
    get_filename_component(GAME "$ENV{BLOODBORNE_EBOOT}" DIRECTORY)
    set(BLOODBORNE_GAME "${GAME}" CACHE PATH "The game's folder (01.09), only read by the tests")
endif()
if (BLOODBORNE_GAME)
    foreach (KIND IN ITEMS 30 60 90 uncap traces)
        set(WORK ${CMAKE_CURRENT_BINARY_DIR}/install-${KIND})
        file(MAKE_DIRECTORY ${WORK})
        set(FPS ${KIND})
        set(SWITCHES "")
        if (KIND STREQUAL traces) # every feature a setting turns on, too
            set(FPS 60)
            set(SWITCHES ";SHADPS4_BLOODBORNE_SEND_PACE=1;SHADPS4_BLOODBORNE_PACKET_TRACE=1;SHADPS4_BLOODBORNE_RE_TRACE=1;BB_COOP_TRACE=1;SHADPS4_BLOODBORNE_AUTOPLAY=${CMAKE_CURRENT_SOURCE_DIR}/autoplay.txt")
        endif()
        add_test(NAME install-${KIND} COMMAND install-test $<TARGET_FILE:bbcoop> "${BLOODBORNE_GAME}"
            ${BB_RUNTIME}/patches/Bloodborne.xml ${FPS} ${WORK})
        set_tests_properties(install-${KIND} PROPERTIES ENVIRONMENT
            "BB_GPU_USER_DIR=${WORK};BB_LOG_FILE=${WORK}/coop.log;SHADPS4_BLOODBORNE_SEAMLESS_COOP=1;SHADPS4_BLOODBORNE_PARTY=install test;SHADPS4_BLOODBORNE_PARTY_ROLE=host;SHADPS4_BLOODBORNE_SAVE_BACKUPS=off${SWITCHES}")
    endforeach()
endif()

# ---- The log -------------------------------------------------------------------------------------
# Upstream's tests of the log the module writes (BB_LOG_FILE): a dev build's and a production one's.
foreach (KIND IN ITEMS file production)
    add_executable(log-${KIND}-test ${BBSC}/bbport/tests/test_log_${KIND}.cpp
        ${BB_GPU}/shim/common/logging/log.cpp ${BB_GPU}/shadps4/common/thread.cpp
        ${BB_GPU}/shadps4/common/error.cpp ${BB_GPU}/shadps4/common/string_util.cpp)
    target_include_directories(log-${KIND}-test PRIVATE ${BB_GPU}/shim ${BB_GPU}/shadps4)
    target_compile_options(log-${KIND}-test PRIVATE -UNDEBUG)
    target_link_libraries(log-${KIND}-test PRIVATE fmt::fmt)
    add_test(NAME log-${KIND}-test COMMAND log-${KIND}-test)
endforeach()
target_compile_options(log-file-test PRIVATE -UBB_PRODUCTION -DBB_PRODUCTION=0)
target_compile_options(log-production-test PRIVATE -UBB_PRODUCTION -DBB_PRODUCTION=1)
