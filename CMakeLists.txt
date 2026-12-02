cmake_minimum_required(VERSION 3.17.0)
project(os-autoinst LANGUAGES C)

# list non-C++ source files
set(DOC_FILES
    doc/architecture.md
    doc/backend_vars.md
    doc/backends.md
    doc/memorydumps.md
    doc/networking.md
)
set(PERL_FILES
    autotest.pm
    backend/baseclass.pm
    backend/console_proxy.pm
    backend/driver.pm
    backend/python_driver.pm
    backend/python_driver_child.pm
    backend/generalhw.pm
    backend/ipmi.pm
    backend/null.pm
    backend/pvm_hmc.pm
    backend/qemu.pm
    backend/s390x.pm
    backend/spvm.pm
    backend/svirt.pm
    backend/vagrant.pm
    backend/virt.pm
    basetest.pm
    bmwqemu.pm
    commands.pm
    consoles/console.pm
    consoles/ipmiSol.pm
    consoles/localXvnc.pm
    consoles/network_console.pm
    consoles/s3270.pm
    consoles/serial_screen.pm
    consoles/sshIucvconn.pm
    consoles/ssh_screen.pm
    consoles/sshSerial.pm
    consoles/sshVirtsh.pm
    consoles/sshVirtshSUT.pm
    consoles/sshX3270.pm
    consoles/sshXtermIPMI.pm
    consoles/sshXtermVt.pm
    consoles/ttyConsole.pm
    consoles/video_base.pm
    consoles/video_stream.pm
    consoles/virtio_terminal.pm
    consoles/vnc_base.pm
    consoles/VNC.pm
    consoles/VMWare.pm
    distribution.pm
    lockapi.pm
    log.pm
    mmapi.pm
    myjsonrpc.pm
    needle.pm
    ocr.pm
    OpenQA/Benchmark/Stopwatch.pm
    OpenQA/Commands.pm
    OpenQA/Exceptions.pm
    OpenQA/Isotovideo/Backend.pm
    OpenQA/Isotovideo/CommandHandler.pm
    OpenQA/Isotovideo/Dewebsockify.pm
    OpenQA/Isotovideo/Interface.pm
    OpenQA/Isotovideo/LLMAnalysis.pm
    OpenQA/Isotovideo/NeedleDownloader.pm
    OpenQA/Isotovideo/Runner.pm
    OpenQA/Isotovideo/Utils.pm
    OpenQA/NamedIOSelect.pm
    OpenQA/Qemu/BlockDevConf.pm
    OpenQA/Qemu/BlockDev.pm
    OpenQA/Qemu/ControllerConf.pm
    OpenQA/Qemu/DriveController.pm
    OpenQA/Qemu/DriveDevice.pm
    OpenQA/Qemu/DrivePath.pm
    OpenQA/Qemu/HWProfiles.pm
    OpenQA/Qemu/MutParams.pm
    OpenQA/Qemu/PFlashDevice.pm
    OpenQA/Qemu/Proc.pm
    OpenQA/Qemu/SnapshotConf.pm
    OpenQA/Qemu/Snapshot.pm
    OpenQA/Test/RunArgs.pm
    osutils.pm
    signalblocker.pm
    testapi.pm
)
set(MISC_FILES
    consoles/icewm.cfg
    script/crop.py
    dmidata/dell_e6330/smbios_type_1.bin
    dmidata/dell_e6330/smbios_type_2.bin
    dmidata/dell_e6330/smbios_type_3.bin
    dmidata/hp_elitebook_820g1/smbios_type_1.bin
    dmidata/hp_elitebook_820g1/smbios_type_2.bin
    dmidata/hp_elitebook_820g1/smbios_type_3.bin
    dmidata/dump
    OpenQA/Qemu/hw_profiles.yaml
)
set(PYTHON_FILES
    python/os_autoinst/__init__.py
    python/os_autoinst/backend/__init__.py
    python/os_autoinst/backend/abstract.py
    python/os_autoinst/backend/base.py
    python/os_autoinst/backend/capture.py
    python/os_autoinst/backend/consoles.py
    python/os_autoinst/backend/errors.py
    python/os_autoinst/backend/screenshot.py
    python/os_autoinst/backend/serial.py
    python/os_autoinst/backend/virt.py
    python/os_autoinst/console/__init__.py
    python/os_autoinst/console/base.py
    python/os_autoinst/console/registry.py
    python/os_autoinst/ipc.py
    python/os_autoinst/log.py
    python/os_autoinst/osutils.py
    python/os_autoinst/qemu/__init__.py
    python/os_autoinst/qemu/blockdev.py
    python/os_autoinst/qemu/builder.py
    python/os_autoinst/qemu/controller.py
    python/os_autoinst/qemu/drive.py
    python/os_autoinst/qemu/mutparams.py
    python/os_autoinst/qemu/network.py
    python/os_autoinst/qemu/pflash.py
    python/os_autoinst/qemu/proc.py
    python/os_autoinst/qemu/qmp.py
    python/os_autoinst/qemu/snapshot.py
    python/os_autoinst/qemu/state.py
    python/os_autoinst/qemu/storage.py
    python/os_autoinst/state.py
    python/os_autoinst/vars.py
)
set(PYTHON_BINDINGS
    lockapi
    mmapi
    testapi
)

# determine install directories
# note: Not using ${CMAKE_INSTALL_LIBDIR} here because this seems always lib in our packaging (and
#       never lib64) regardless of the architecture.
include(GNUInstallDirs)
set(OS_AUTOINST_DATA_DIR "lib/os-autoinst"
    CACHE STRING "directory to install os-autoinst internal Perl modules and misc files to")
set(OS_AUTOINST_DOC_DIR "${CMAKE_INSTALL_DATAROOTDIR}/doc/packages/os-autoinst"
    CACHE STRING "directory to install documentation to")
set(SYSTEMD_SERVICE_DIR "lib/systemd/system"
    CACHE STRING "directory to install systemd service files to")

set(CMAKE_MODULE_PATH "${CMAKE_CURRENT_SOURCE_DIR}/cmake;${CMAKE_MODULE_PATH}")

# build and install tools/libraries in sub directories
add_subdirectory(ppmclibs)
add_subdirectory(doc)
add_subdirectory(systemd)

# build the Rust leaf tools (videoencoder, snd2png) and install them next to the Perl modules
find_program(CARGO_PATH cargo)
if (NOT CARGO_PATH)
    message(FATAL_ERROR "cargo is required to build videoencoder and snd2png")
endif ()
set(RUST_TARGET_DIR "${CMAKE_BINARY_DIR}/rust" CACHE PATH "cargo target directory for the Rust workspace")
set(RUST_RELEASE_DIR "${RUST_TARGET_DIR}/release")
add_custom_target(
    rust-tools ALL
    COMMENT "Building Rust leaf tools"
    # only the binaries: the image core is built by the tinycv target in ppmclibs
    COMMAND "${CARGO_PATH}" build --release --bins --manifest-path "${CMAKE_CURRENT_SOURCE_DIR}/rust/Cargo.toml" --target-dir "${RUST_TARGET_DIR}"
    WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
    BYPRODUCTS "${RUST_RELEASE_DIR}/videoencoder" "${RUST_RELEASE_DIR}/snd2png"
)
install(PROGRAMS "${RUST_RELEASE_DIR}/videoencoder" "${RUST_RELEASE_DIR}/snd2png" DESTINATION "${OS_AUTOINST_DATA_DIR}")

# debugviewer is a Python module shipped with a generated launcher
set(DEBUGVIEWER_LAUNCHER "${CMAKE_BINARY_DIR}/debugviewer-launcher")
file(WRITE "${DEBUGVIEWER_LAUNCHER}" "#!/usr/bin/env python3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / 'python'))
sys.path.insert(0, '${CMAKE_CURRENT_SOURCE_DIR}/python')

from os_autoinst.debugviewer import main

sys.exit(main())
")
install(PROGRAMS "${DEBUGVIEWER_LAUNCHER}" DESTINATION "${OS_AUTOINST_DATA_DIR}")
install(FILES python/os_autoinst/__init__.py python/os_autoinst/debugviewer.py
    DESTINATION "${OS_AUTOINST_DATA_DIR}/python/os_autoinst")

# allow symlinking created executables into source directory
# note: This target is supposed to be used for making a development environment. The symlinks will
#       allow isotovideo to find all native executables created by this build.
get_filename_component(SRC_DIR "${CMAKE_SOURCE_DIR}" REALPATH)
get_filename_component(BIN_DIR "${CMAKE_BINARY_DIR}" REALPATH)
if (NOT SRC_DIR STREQUAL BIN_DIR)
    set(OUT_OF_SOURCE_TREE_BUILD_COMMANDS
        COMMAND ln -fs "${RUST_RELEASE_DIR}/videoencoder" "${CMAKE_CURRENT_SOURCE_DIR}/videoencoder"
        COMMAND ln -fs "${RUST_RELEASE_DIR}/snd2png" "${CMAKE_CURRENT_SOURCE_DIR}/snd2png/snd2png"
        COMMAND ln -fs "${DEBUGVIEWER_LAUNCHER}" "${CMAKE_CURRENT_SOURCE_DIR}/debugviewer/debugviewer"
    )
    foreach (PYTHON_BINDING IN LISTS PYTHON_BINDINGS)
        list(APPEND OUT_OF_SOURCE_TREE_BUILD_COMMANDS
            COMMAND ln -fs "${CMAKE_CURRENT_BINARY_DIR}/${PYTHON_BINDING}.py" "${CMAKE_CURRENT_SOURCE_DIR}/${PYTHON_BINDING}.py"
        )
    endforeach ()
endif ()
add_custom_target(
    setup-fonts
    COMMENT "Ensuring X11/Fontconfig fonts required by localXvnc (icewm, xterm) are available in container builds"
    COMMAND "${CMAKE_CURRENT_SOURCE_DIR}/tools/setup-fonts"
)
add_custom_target(
    symlinks
    COMMENT "Symlinking created executables into source directory"
    COMMAND chmod +x "${DEBUGVIEWER_LAUNCHER}"
    COMMAND mkdir -p "${CMAKE_CURRENT_SOURCE_DIR}/debugviewer"
    COMMAND mkdir -p "${CMAKE_CURRENT_SOURCE_DIR}/ppmclibs/blib/arch/auto/tinycv"
    COMMAND mkdir -p "${CMAKE_CURRENT_SOURCE_DIR}/ppmclibs/blib/lib"
    COMMAND ln -fs "../../tinycv.pm" "${CMAKE_CURRENT_SOURCE_DIR}/ppmclibs/blib/lib/tinycv.pm"
    COMMAND ln -fs $<TARGET_FILE:tinycv> "${CMAKE_CURRENT_SOURCE_DIR}/ppmclibs/blib/arch/auto/tinycv/tinycv.so"
    ${OUT_OF_SOURCE_TREE_BUILD_COMMANDS}
)
add_dependencies(symlinks rust-tools tinycv)
add_custom_target(
    prepare-dev-environment
    COMMENT "Preparing development environment (symlinks and container fonts)"
)
add_dependencies(prepare-dev-environment symlinks setup-fonts)

# create installable versions of isotovideo and cv.pm
set(OS_AUTOINST_VERSION "" CACHE STRING "os-autoinst version to set for the installation")
find_program(GIT_BIN git)
if (OS_AUTOINST_VERSION)
    set(OS_AUTOINST_VERSION_REPLACE "${OS_AUTOINST_VERSION}")
elseif (GIT_BIN AND IS_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/.git")
    execute_process(COMMAND "${GIT_BIN}" rev-parse HEAD
                    WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
                    OUTPUT_VARIABLE OS_AUTOINST_VERSION_REPLACE)
    string(REPLACE "\n" "" OS_AUTOINST_VERSION_REPLACE "${OS_AUTOINST_VERSION_REPLACE}")
else ()
    set(OS_AUTOINST_VERSION_REPLACE "unknown")
endif ()
add_custom_command(
    COMMENT "Make directory to store intermediate files for install target"
    COMMAND mkdir -p "${CMAKE_CURRENT_BINARY_DIR}/install-target"
    OUTPUT "${CMAKE_CURRENT_BINARY_DIR}/install-target"
)
add_custom_command(
    COMMENT "Make install version of isotovideo"
    COMMAND
        sed -e "\"s,\\$$installprefix = undef\;,\\$$installprefix = '${CMAKE_INSTALL_PREFIX}/${OS_AUTOINST_DATA_DIR}'\;,\""
            -e "\"s,my \\$$thisversion = \\(.*\\);,my \\$$thisversion = '${OS_AUTOINST_VERSION_REPLACE}';,\""
        "${CMAKE_CURRENT_SOURCE_DIR}/script/isotovideo" > "${CMAKE_CURRENT_BINARY_DIR}/install-target/isotovideo"
    DEPENDS "isotovideo" "CMakeLists.txt" "${CMAKE_CURRENT_BINARY_DIR}/install-target"
    OUTPUT "${CMAKE_CURRENT_BINARY_DIR}/install-target/isotovideo"
)
add_custom_command(
    COMMENT "Make install version of cv.pm"
    COMMAND
        sed -e "\"s,\\$$sysdir = undef\;,\\$$sysdir = '${CMAKE_INSTALL_PREFIX}/${OS_AUTOINST_DATA_DIR}'\;,\""
        "${CMAKE_CURRENT_SOURCE_DIR}/cv.pm" > "${CMAKE_CURRENT_BINARY_DIR}/install-target/cv.pm"
    DEPENDS "cv.pm" "CMakeLists.txt" "${CMAKE_CURRENT_BINARY_DIR}/install-target"
    OUTPUT "${CMAKE_CURRENT_BINARY_DIR}/install-target/cv.pm"
)
add_custom_target(generate-install-versions ALL
    COMMENT "Generate install version of isotovideo and cv.pm"
    DEPENDS "${CMAKE_CURRENT_BINARY_DIR}/install-target/isotovideo" "${CMAKE_CURRENT_BINARY_DIR}/install-target/cv.pm"
)

# install non-C++ files
set(EXECUTABLE_PERMISSIONS OWNER_READ OWNER_WRITE OWNER_EXECUTE GROUP_READ GROUP_EXECUTE WORLD_READ WORLD_EXECUTE)
install(
    FILES "${CMAKE_CURRENT_BINARY_DIR}/install-target/isotovideo"
    DESTINATION "${CMAKE_INSTALL_BINDIR}"
    PERMISSIONS ${EXECUTABLE_PERMISSIONS}
)
install(
    FILES "${CMAKE_CURRENT_SOURCE_DIR}/script/os-autoinst-generate-needle-preview"
    DESTINATION "${CMAKE_INSTALL_BINDIR}"
    PERMISSIONS ${EXECUTABLE_PERMISSIONS}
)
foreach (FILE README.md COPYING ${GENERATED_DOC_FILES})
    install(FILES "${FILE}" DESTINATION "${OS_AUTOINST_DOC_DIR}")
endforeach ()
foreach (PYTHON_BINDING IN LISTS PYTHON_BINDINGS)
    configure_file("cmake/templates/api.py.in" "${PYTHON_BINDING}.py")
    install(
        FILES "${CMAKE_CURRENT_BINARY_DIR}/${PYTHON_BINDING}.py"
        DESTINATION "${OS_AUTOINST_DATA_DIR}"
    )
endforeach ()
foreach (FILE ${PERL_FILES} ${MISC_FILES})
    get_filename_component(SUB_DIR ${FILE} DIRECTORY)
    install(FILES "${FILE}" DESTINATION "${OS_AUTOINST_DATA_DIR}/${SUB_DIR}")
endforeach ()
foreach (FILE ${PYTHON_FILES})
    get_filename_component(SUB_DIR ${FILE} DIRECTORY)
    install(FILES "${FILE}" DESTINATION "${OS_AUTOINST_DATA_DIR}/${SUB_DIR}")
endforeach ()
install(FILES "${CMAKE_CURRENT_BINARY_DIR}/install-target/cv.pm" DESTINATION "${OS_AUTOINST_DATA_DIR}")
install(FILES "schema/Wheels-01.yaml" DESTINATION "${OS_AUTOINST_DATA_DIR}/schema")

install(
    FILES "script/os-autoinst-openvswitch"
    DESTINATION "${OS_AUTOINST_DATA_DIR}/script"
    PERMISSIONS ${EXECUTABLE_PERMISSIONS}
    COMPONENT "openvswitch" EXCLUDE_FROM_ALL
)
install(
    FILES "script/os-autoinst-setup-multi-machine"
    DESTINATION "${CMAKE_INSTALL_BINDIR}"
    PERMISSIONS ${EXECUTABLE_PERMISSIONS}
    COMPONENT "openvswitch" EXCLUDE_FROM_ALL
)
install(
    FILES "etc/dbus-1/system.d/org.opensuse.os_autoinst.switch.conf"
    DESTINATION "${CMAKE_INSTALL_FULL_SYSCONFDIR}/dbus-1/system.d"
    COMPONENT "openvswitch"
    EXCLUDE_FROM_ALL
)
foreach (EXTRA_SCRIPT script/check_qemu_oom script/dewebsockify script/vnctest)
    install(
        FILES "${EXTRA_SCRIPT}"
        DESTINATION "${OS_AUTOINST_DATA_DIR}/script"
        PERMISSIONS ${EXECUTABLE_PERMISSIONS}
    )
endforeach ()
add_custom_target(install-openvswitch
    COMMAND "${CMAKE_COMMAND}" -DCMAKE_INSTALL_COMPONENT=openvswitch -P "${CMAKE_BINARY_DIR}/cmake_install.cmake")

# add tests
include(test-targets)

# add target to update files containing dependency information
add_custom_target(
    update-deps
    COMMENT "Updating dependency information"
    COMMAND "${CMAKE_CURRENT_SOURCE_DIR}/tools/update-deps" --cpanfile cpanfile --specfile dist/rpm/os-autoinst.spec --dockerfile container/os-autoinst_dev/Dockerfile
    WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
)

# add target for formatting C++ source code
find_program(CLANG_FORMAT_PATH clang-format)
add_custom_target(
    tidy-cpp
    COMMENT "Formatting C++ source code"
    COMMAND "${CMAKE_CURRENT_SOURCE_DIR}/tools/check-cpp-style" "${CLANG_FORMAT_PATH}" --fix
    WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
)

# add target for formatting Python source code
find_program(RUFF_PATH ruff)
add_custom_target(
    tidy-python
    COMMENT "Formatting Python source code"
    COMMAND "${RUFF_PATH}" format .
    COMMAND "${RUFF_PATH}" check --fix .
    WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
)

# add target for formatting Perl source code
add_custom_target(
    tidy-perl
    COMMENT "Formatting Perl source code"
    COMMAND "${CMAKE_CURRENT_SOURCE_DIR}/tools/tidyall" --all
    WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
)

# unified tidy target
add_custom_target(
    tidy
    COMMENT "Formatting all source code"
    DEPENDS tidy-cpp tidy-python tidy-perl
)
