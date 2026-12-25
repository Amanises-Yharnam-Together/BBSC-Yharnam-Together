# SPDX-FileCopyrightText: Copyright 2026 shadNet Project
# SPDX-License-Identifier: GPL-2.0-or-later

# The Mac host's own tools, built with the server (server/CMakeLists.txt adds this folder on macOS,
# after its targets): shadNet's account tool (server/clientsample) and coop-check, the simulated
# game e2e.py plays two of.
add_subdirectory("${CMAKE_CURRENT_SOURCE_DIR}/../../server/clientsample" clientsample)
# One protobuf (and abseil) for the server and the tool: built as C++20, so the tool is too.
set_target_properties(shadnet-sample PROPERTIES CXX_STANDARD 20)

set(BBSC "${CMAKE_CURRENT_SOURCE_DIR}/../..")
set(COOP_PROTO "${CMAKE_BINARY_DIR}/proto_gen")
add_executable(coop-check
    coop_check.cpp
    "${BBSC}/server/coop/coop_messages.cpp"
    "${BBSC}/server/coop/world_log.cpp"
    "${BBSC}/server/coop/link_crypto.cpp"
    "${COOP_PROTO}/coop.pb.cc"
)
# coop.pb.cc is made by the server's build (another folder's rule: CMake does not see it here).
set_source_files_properties("${COOP_PROTO}/coop.pb.cc" PROPERTIES GENERATED TRUE)
add_dependencies(coop-check shadnet)
target_include_directories(coop-check PRIVATE
    "${BBSC}/server" "${BBSC}/emulator/src" "${COOP_PROTO}"
    "${BBSC}/server/externals/protobuf/src")
target_link_libraries(coop-check PRIVATE libprotobuf)
set_target_properties(shadnet-sample coop-check PROPERTIES
    AUTOMOC OFF RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}")
