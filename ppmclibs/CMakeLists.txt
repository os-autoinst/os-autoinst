project(ppmclibs C)
cmake_minimum_required(VERSION 3.17.0)

# The XS shim is plain C and only marshals Perl values to the Rust core's
# `extern "C"` ABI; the image operations themselves live in rust/os-autoinst-core.

# find perl
find_program(PERL_PATH perl)
if (NOT PERL_PATH)
    message(FATAL_ERROR "Unable to find perl.")
endif ()
message(STATUS "Perl executable: ${PERL_PATH}")

# re-run CMake if the Perl binary changes
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${PERL_PATH}")

execute_process(
    COMMAND "${PERL_PATH}" -e "print(join(';', @INC))"
    OUTPUT_VARIABLE PERL_INCLUDE_PATHS
)
message(STATUS "Detected Perl include paths: ${PERL_INCLUDE_PATHS}")

# query Perl version to use as a compilation definition
execute_process(
    COMMAND "${PERL_PATH}" -e "print $^V"
    OUTPUT_VARIABLE PERL_VERSION
    OUTPUT_STRIP_TRAILING_WHITESPACE
)
message(STATUS "Detected Perl version: ${PERL_VERSION}")

# find directory to install the tinycv Perl module to
set(PERL_INSTALL_CONFIGURATION_VARIABLE "installvendorarch"
    CACHE STRING "Perl configuration variable to query for the tinycv install directory")
execute_process(
    COMMAND "${PERL_PATH}" "-V:${PERL_INSTALL_CONFIGURATION_VARIABLE}"
    OUTPUT_VARIABLE PERL_INSTALL_VENDORARCH
)
if (PERL_INSTALL_VENDORARCH MATCHES "${PERL_INSTALL_CONFIGURATION_VARIABLE}='(.*)';")
    set(PERL_INSTALL_VENDORARCH "${CMAKE_MATCH_1}")
    message(STATUS "Detected Perl ${PERL_INSTALL_CONFIGURATION_VARIABLE} (for tinycv): ${PERL_INSTALL_VENDORARCH}")
else ()
    message(FATAL_ERROR "Unable to detect Perl ${PERL_INSTALL_CONFIGURATION_VARIABLE} (for tinycv).")
endif ()

# find Perl's header files
set(PERL_INCLUDE_DIRECTORY)
foreach(PERL_INCLUDE_PATH ${PERL_INCLUDE_PATHS})
    if (EXISTS "${PERL_INCLUDE_PATH}/CORE/EXTERN.h")
        set(PERL_INCLUDE_DIRECTORY "${PERL_INCLUDE_PATH}/CORE")
    endif ()
endforeach()
if (NOT PERL_INCLUDE_DIRECTORY)
    message(FATAL_ERROR "Unable to find Perl's header within ${PERL_INCLUDE_PATHS}.")
endif()

# find typemap file used by xsubpp
set(PERL_TYPEMAP)
foreach(PERL_INCLUDE_PATH ${PERL_INCLUDE_PATHS})
    if (EXISTS "${PERL_INCLUDE_PATH}/ExtUtils/typemap")
        set(PERL_TYPEMAP "${PERL_INCLUDE_PATH}/ExtUtils/typemap")
    endif ()
endforeach()
if (NOT PERL_TYPEMAP)
    message(FATAL_ERROR "Unable to find ExtUtils/typemap within ${PERL_INCLUDE_PATHS}.")
endif()

# make rule for invoking xsubpp (C output, no C++ preprocessor)
find_program(XSUBPP_PATH xsubpp)
if (NOT XSUBPP_PATH)
    message(FATAL_ERROR "Unable to find xsubpp.")
endif ()
message(STATUS "xsubpp executable: ${XSUBPP_PATH}")

# re-run CMake if the xsubpp binary changes
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${XSUBPP_PATH}")

set(PREPROCESSED_XS_FILE "${CMAKE_CURRENT_BINARY_DIR}/tinycv-xs.c")
add_custom_command(
    COMMENT "Preprocessing Perl XS file"
    COMMAND "${XSUBPP_PATH}"
        -typemap "${PERL_TYPEMAP}"
        -typemap "${CMAKE_CURRENT_SOURCE_DIR}/typemap"
        "${CMAKE_CURRENT_SOURCE_DIR}/tinycv.xs"
        -output "${PREPROCESSED_XS_FILE}"
    DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/tinycv.xs"
            "${PERL_TYPEMAP}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tinycv_c.h"
            "${CMAKE_CURRENT_SOURCE_DIR}/typemap"
            "${XSUBPP_PATH}"
    OUTPUT "${PREPROCESSED_XS_FILE}"
)

# the Rust core is a cdylib with a plain C ABI; cargo decides what to rebuild
find_program(CARGO_PATH cargo)
if (NOT CARGO_PATH)
    message(FATAL_ERROR "Unable to find cargo for the tinycv image core.")
endif ()
set(rust_target_dir "${CMAKE_CURRENT_SOURCE_DIR}/../rust/target")
set(rust_core_lib "${rust_target_dir}/release/libos_autoinst_core.so")
add_custom_target(rust-image-core ALL
    COMMENT "Building Rust tinycv image core"
    COMMAND "${CARGO_PATH}" build --release --offline -p os-autoinst-core
    WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/../rust"
    BYPRODUCTS "${rust_core_lib}"
)

add_library(tinycv MODULE
    tinycv_c.h
    "${PREPROCESSED_XS_FILE}"
)
add_dependencies(tinycv rust-image-core)
set_source_files_properties("${PREPROCESSED_XS_FILE}" PROPERTIES LANGUAGE C)
target_link_libraries(tinycv PRIVATE "${rust_core_lib}")
target_include_directories(tinycv PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}" "${PERL_INCLUDE_DIRECTORY}")
target_compile_definitions(tinycv PRIVATE "-DVERSION=\"1.0\"" "-DXS_VERSION=\"1.0\"" "-D_LARGEFILE_SOURCE" "-D_FILE_OFFSET_BITS=64" "-DDETECTED_PERL_VERSION=\"${PERL_VERSION}\"")
set_target_properties(tinycv PROPERTIES
    PREFIX ""
    BUILD_RPATH "${rust_target_dir}/release"
    INSTALL_RPATH "$ORIGIN"
) # remove lib prefix (library is *not* supposed to be called libtinycv.so)

# install the native library and Perl code
install(TARGETS tinycv LIBRARY DESTINATION "${PERL_INSTALL_VENDORARCH}/auto/tinycv")
install(FILES "${CMAKE_CURRENT_SOURCE_DIR}/tinycv.pm" DESTINATION "${PERL_INSTALL_VENDORARCH}")
install(FILES "${rust_core_lib}" DESTINATION "${PERL_INSTALL_VENDORARCH}/auto/tinycv")
