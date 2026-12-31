Supported variables per backend
===============================

The backends are implemented in `os_autoinst/backend/`; this file lists the variables they
consume. The table is checked by `t/04-check_vars_docu.t`.


## BASE backend

| Variable | Values allowed | Default value | Explanation |
| --- | --- | --- | --- |
| CASEDIR | string | unset | Consumed by the Python backend. |
| NEEDLE_CHECK_FACTOR | boolean | 1 | Consumed by the Python backend. |
| PRODUCTDIR | string | unset | Consumed by the Python backend. |
| SCREENSHOTINTERVAL | string | 0.5 | Consumed by the Python backend. |
| STALL_DETECT_FACTOR | string | 20 | Consumed by the Python backend. |
| VERSION | string | unset | Consumed by the Python backend. |
| XRES | string | 1024 | Consumed by the Python backend. |
| YRES | string | 768 | Consumed by the Python backend. |

## ENCODER backend

| Variable | Values allowed | Default value | Explanation |
| --- | --- | --- | --- |
| EXTERNAL_VIDEO_ENCODER_ADDITIONALLY | boolean | 0 | Keep the built-in video encoder active alongside an external encoder. |
| EXTERNAL_VIDEO_ENCODER_CMD | string | undef | External video encoder command line, optionally containing `%OUTPUT_FILE_NAME%`. |
| EXTERNAL_VIDEO_ENCODER_OUTPUT_FILE_EXTENSION | string | webm | Output file extension for the external video encoder. |
| NOVIDEO | boolean | 0 | Disable the external video encoder. |
| VIDEO_ENCODER_BLOCKING_PIPE | boolean | 1 | Write video frames to encoder pipes with blocking writes. |
| XRES | string | 1024 | Video frame width used for encoder pipe sizing and screenshot scaling. |
| YRES | string | 768 | Video frame height used for encoder pipe sizing and screenshot scaling. |

## GENERALHW backend

| Variable | Values allowed | Default value | Explanation |
| --- | --- | --- | --- |
| GENERAL_HW_CMD_DIR | string |  | Directory with allowed CMD scripts. Note: This variable should be set in the workers.ini file, otherwise it will be ignored by openQA. |
| GENERAL_HW_EDID | string |  | EDID to be set on relevant /dev/video device (see 'GENERAL_HW_VIDEO_STREAM_URL'), used directly as an argument for 'v4l2-ctl --set-edit'. Example values: 'type=hdmi', 'file=/some/path'. |
| GENERAL_HW_FLASH_CMD | string |  | Shell command to flash a disk image on SUT (in CMD_DIR), optional |
| GENERAL_HW_INPUT_CMD | string |  | Shell command to control keyboard/mouse of the SUT, should wait for keyboard events on its stdin (in syntax used in 'send_key'), or mouse events as 'mouse_move <x> <y>' or 'mouse_button <buttons-pressed-mask>'. The command should print an "ok" line for each input (or an error message in case of an error). This is used only if GENERAL_HW_VIDEO_STREAM_URL is set. |
| GENERAL_HW_IS_SHUTDOWN_CMD | string |  | Shell command to check if SUT is powered down (in CMD_DIR). Should return exit code 0 if it is, or 1 otherwise. |
| GENERAL_HW_NO_SERIAL | boolean |  | Don't use serial |
| GENERAL_HW_SOL_CMD | string |  | Shell Script to output serial output (in CMD_DIR) |
| GENERAL_HW_VIDEO_CMD_PREFIX | string |  | Prefix to prepend to 'ffmpeg' and 'v4l2-ctl' commands, can be used to run them on a different host via SSH. Example: 'ssh root@pikvm'. Note: the value is tokenized on spaces, so avoid their use in command name or any of the parameters. |
| GENERAL_HW_VIDEO_STREAM_URL | string |  | Video stream URL (in ffmpeg's syntax) to receive, for example 'udp://@:5004' or '/dev/video0'. Using 'ustreamer:///dev/videoN' will use ustreamer from PiKVM instead of ffmpeg to read '/dev/videoN'. The URL can have '?fps=..' appended to specify desired FPS to capture with. The URL can also have 'format=' parameter to specify ustream format (default is UYVY, can be also set to BGR24, RGB24, RGB24swap). The URL can also have 'mediadev=...' and 'mediaentity=' parameters, necessary on Raspberry Pi 5. Ustreamer support requires pack("D") working, which rules out openSUSE 15.5's perl. |
| GENERAL_HW_VNC_DEPTH | integer | 16 | Color depth for VNC server |
| GENERAL_HW_VNC_IP | string |  | Hostname of the gadget's network. If not set, SSH consoles will be used |
| GENERAL_HW_VNC_JPEG | integer | 0 | Advertise support for Tight JPEG encoding |
| GENERAL_HW_VNC_PASSWORD | string |  | Password for VNC server |
| GENERAL_HW_VNC_PORT | integer | 5900 | VNC Port number |
| HARDWARE_CONSOLE_LOG | boolean | undef | Enable direct log capture of the GENERAL_HW_SOL_CMD output (e.g. firmware and kernel messages) into hardware-console-log.txt, disabled by default. Works also with GENERAL_HW_NO_SERIAL. |
| HDDSIZEGB | integer | 10 | Creates HDD with specified size in GiB |
| NUMDISKS | integer | 1 | Number of disks attached to machine |
| WORKER_HOSTNAME | string | undef | Worker hostname |

## IPMI backend

| Variable | Values allowed | Default value | Explanation |
| --- | --- | --- | --- |
| HARDWARE_CONSOLE_LOG | boolean | undef | Enable direct log capture of sol console, disabled by default |
| IPMI_BACKEND_MC_RESET | boolean | undef | Reset ipmi main board before test for sol console stability |
| IPMI_DO_NOT_POWER_OFF | boolean | undef | Don't power off the machine after test |
| IPMI_DO_NOT_RESTART_HOST | boolean | undef | Don't restart the machine before test |
| IPMI_HOSTNAME | string | undef | Hostname/IP for IPMI interface |
| IPMI_HW | string | supermicro | Hardware used for IPMI interface |
| IPMI_OPTIONS | string | -I lanplus | Additional options for the IPMI interface |
| IPMI_PASSWORD | string | undef | Password for the IPMI interface |
| IPMI_SKIP_SELFTEST | boolean | undef | Don't perform BMC selftest |
| IPMI_USER | string | undef | Username for the IPMI interface |
| WORKER_HOSTNAME | string | undef | Worker hostname |

## PVM_HMC backend

| Variable | Values allowed | Default value | Explanation |
| --- | --- | --- | --- |
| HARDWARE_CONSOLE_LOG | boolean | undef | Enable direct log capture of mkvterm console, disabled by default |
| HMC_HOSTNAME | string |  | Sets the remote host to connect tp |
| HMC_MACHINE_NAME | string |  | Sets the public name of the host |
| HMC_PASSWORD | string |  | Password for the remote host |
| HMC_USERNAME | string |  | Username for the remote host, defaults to hscroot |
| LPAR_ID | string | udef | LPAR id |

## QEMU backend

| Variable | Values allowed | Default value | Explanation |
| --- | --- | --- | --- |
| ARCH | x86_64\\|i686\\|aarch64\\|... | depends on tested medium | Architecture of VM. |
| HDDMODEL | see qemu -device ? | virtio-blk | Storage device for virtualized HDD. |
| NUMDISKS | integer | 1 | Number of disks to be created and attached to VM, can be 0 to disable disks, if using RAIDLEVEL, will be set to 4 |
| OFW | boolean | 0 | QEMU Open Firmware is in use |
| QEMU_DISABLE_SNAPSHOTS | boolean | undef | If set, disable snapshots in QEMU. This needs to be set when using vmdk disk images or in case the worker has slow disks to avoid save_vm calls failing due to timeouts (See https://bugzilla.suse.com/show_bug.cgi?id=1035453[bsc#1035453]) |
| QEMU_HWPROFILE | string | undef | Name of a predefined hardware profile (see `OpenQA/Qemu/hw_profiles.yaml`) or path to a file containing QEMU arguments. A value that exists as a file (absolute path or relative to `CASEDIR`) is treated as a file; otherwise it is looked up as a profile name. Arguments in the file are newline-separated and support comments via `#`. Custom files are read as UTF-8. |
| QEMU_NON_FATAL_DBUS_CALL | boolean | 0 | Ignore failed dbus calls and ignore instead of fatal exits |

## QEMU_CMDLINE backend

| Variable | Values allowed | Default value | Explanation |
| --- | --- | --- | --- |
| ARCH | string | unset | Consumed by the Python backend. |
| BIOS | string | found | Consumed by the Python backend. |
| BOOTFROM | string | c | Consumed by the Python backend. |
| BOOT_MENU | boolean | 1 | Consumed by the Python backend. |
| BOOT_MENU_TIMEOUT | string | unset | Consumed by the Python backend. |
| DELAYED_START | string | unset | Consumed by the Python backend. |
| FIDO2 | string | unset | Consumed by the Python backend. |
| LAPTOP | string | unset | Consumed by the Python backend. |
| NBF | string | unset | Consumed by the Python backend. |
| NICMODEL | string | unset | Consumed by the Python backend. |
| NICPCIADDR | string | unset | Consumed by the Python backend. |
| NICTYPE | string | = "user": | Consumed by the Python backend. |
| NICTYPE_USER_OPTIONS | string | unset | Consumed by the Python backend. |
| OFFLINE_SUT | string | unset | Consumed by the Python backend. |
| OFW | string | re.search(r"s390x|pvm_hmc | Consumed by the Python backend. |
| OVS_DEBUG | string | unset | Consumed by the Python backend. |
| PXEBOOT | string | = "once" else "n") | Consumed by the Python backend. |
| QEMUCPU | string | unset | Consumed by the Python backend. |
| QEMUMACHINE | string | unset | Consumed by the Python backend. |
| QEMURAM | boolean | 0 | Consumed by the Python backend. |
| QEMU_APPEND | string | unset | Consumed by the Python backend. |
| QEMU_AUDIOBACKEND | string | none | Consumed by the Python backend. |
| QEMU_AUDIODEV | string | intel-hda | Consumed by the Python backend. |
| QEMU_BALLOON_TARGET | string | unset | Consumed by the Python backend. |
| QEMU_ENABLE_SMBD | string | unset | Consumed by the Python backend. |
| QEMU_HUGE_PAGES_PATH | string | unset | Consumed by the Python backend. |
| QEMU_NO_FDC_SET | string | unset | Consumed by the Python backend. |
| QEMU_NO_KVM | string | unset | Consumed by the Python backend. |
| QEMU_NO_TABLET | string | unset | Consumed by the Python backend. |
| QEMU_ONLY_EXEC | string | unset | Consumed by the Python backend. |
| QEMU_SMBIOS | string | unset | Consumed by the Python backend. |
| QEMU_SOUNDHW | string | hda | Consumed by the Python backend. |
| QEMU_VIDEO_DEVICE | string | unset | Consumed by the Python backend. |
| QEMU_VIRTIO_KEYBOARD | string | unset | Consumed by the Python backend. |
| QEMU_VIRTIO_RNG | boolean | 1 | Consumed by the Python backend. |
| UEFI | string | is_arm(arch | Consumed by the Python backend. |
| VDE_PORT | string | unset | Consumed by the Python backend. |
| VDE_SOCKETDIR | string | unset | Consumed by the Python backend. |
| VNC | boolean | 0 | Consumed by the Python backend. |
| VNCKB | string | unset | Consumed by the Python backend. |
| VNC_EXTRA_VARS | string | unset | Consumed by the Python backend. |
| WORKER_HOSTNAME | string | matched.get("host | Consumed by the Python backend. |

## QEMU_MIGRATION backend

| Variable | Values allowed | Default value | Explanation |
| --- | --- | --- | --- |
| QEMU_MAX_MIGRATION_TIME | string | 240 | Consumed by the Python backend. |

## QEMU_PARAMS backend

| Variable | Values allowed | Default value | Explanation |
| --- | --- | --- | --- |
| ARCH | string | unset | Consumed by the Python backend. |
| BIOS | string | found | Consumed by the Python backend. |
| LAPTOP | string | unset | Consumed by the Python backend. |
| QEMU | string | unset | Consumed by the Python backend. |
| QEMUTPM | string | unset | Consumed by the Python backend. |
| QEMUTPM_PATH_PREFIX | string | f"{tempfile.gettempdir( | Consumed by the Python backend. |
| QEMUTPM_VER | string | unset | Consumed by the Python backend. |
| QEMUVGA | string | unset | Consumed by the Python backend. |
| QEMU_OVERRIDE_VIDEO_DEVICE_AARCH64 | string | unset | Consumed by the Python backend. |
| QEMU_VIDEO_DEVICE | string | unset | Consumed by the Python backend. |
| QEMU_VIDEO_DEVICE_OPTIONS | string | unset | Consumed by the Python backend. |
| UEFI | string | is_arm(arch | Consumed by the Python backend. |
| UEFI_PFLASH_CODE | string | find_ovmf() | Consumed by the Python backend. |
| UEFI_PFLASH_VARS | string | unset | Consumed by the Python backend. |
| VIRTIO_CONSOLE | boolean | 1 | Consumed by the Python backend. |
| VIRTIO_CONSOLE_NUM | boolean | 1 | Consumed by the Python backend. |
| WORKER_CLASS | string | unset | Consumed by the Python backend. |
| WORKER_INSTANCE | string | unset | Consumed by the Python backend. |

## QEMU_PROCESS backend

| Variable | Values allowed | Default value | Explanation |
| --- | --- | --- | --- |
| QEMU_WAIT_FINISH | string | unset | Consumed by the Python backend. |

## QEMU_QMP backend

| Variable | Values allowed | Default value | Explanation |
| --- | --- | --- | --- |
| QEMUCPUS | string | 2 | Consumed by the Python backend. |
| QEMURAM | boolean | 0 | Consumed by the Python backend. |
| QEMU_BALLOON_TARGET | string | unset | Consumed by the Python backend. |
| QEMU_BALLOON_TIMEOUT | string | 5 | Consumed by the Python backend. |
| QEMU_COMPRESS_LEVEL | string | 6 | Consumed by the Python backend. |
| QEMU_COMPRESS_THREADS | string | self.variables.get("QEMUCPUS | Consumed by the Python backend. |
| QEMU_DUMP_COMPRESS_METHOD | string | unset | Consumed by the Python backend. |
| QEMU_MAX_BANDWIDTH | string | unset | Consumed by the Python backend. |
| QEMU_MULTIFD_CHANNELS | string | 2 | Consumed by the Python backend. |
| QEMU_ONLY_EXEC | string | unset | Consumed by the Python backend. |

## QEMU_SETUP backend

| Variable | Values allowed | Default value | Explanation |
| --- | --- | --- | --- |
| KEEPHDDS | string | self.variables.get("SKIPTO | Consumed by the Python backend. |
| MULTIPATH | string | unset | Consumed by the Python backend. |
| NICMAC | string | ,".join(settings["nicmac"]) | Consumed by the Python backend. |
| NICTYPE | string | = "user": | Consumed by the Python backend. |
| NICVLAN | string | unset | Consumed by the Python backend. |
| NUMDISKS | boolean | 1 | Consumed by the Python backend. |
| RAIDLEVEL | string | unset | Consumed by the Python backend. |
| SKIPTO | string | (testorder[0 | Consumed by the Python backend. |
| TAPDEV | string | ,".join(settings["tapdev"]) | Consumed by the Python backend. |
| TAPDOWNSCRIPT | string | unset | Consumed by the Python backend. |
| TAPSCRIPT | string | unset | Consumed by the Python backend. |
| VDE_PORT | string | unset | Consumed by the Python backend. |
| VDE_SOCKETDIR | string | unset | Consumed by the Python backend. |
| VDE_USE_SLIRP | string | unset | Consumed by the Python backend. |
| VIRTIO_CONSOLE | boolean | 1 | Consumed by the Python backend. |
| WORKER_ID | boolean | 0 | Consumed by the Python backend. |

## QEMU_SNAPSHOT backend

| Variable | Values allowed | Default value | Explanation |
| --- | --- | --- | --- |
| NAME | string | matched.get("host | Consumed by the Python backend. |
| QEMUCPUS | string | 2 | Consumed by the Python backend. |
| QEMU_COMPRESS_LEVEL | string | 6 | Consumed by the Python backend. |
| QEMU_COMPRESS_QCOW2 | boolean | 1 | Consumed by the Python backend. |
| QEMU_COMPRESS_THREADS | string | self.variables.get("QEMUCPUS | Consumed by the Python backend. |
| QEMU_MAX_BANDWIDTH | string | unset | Consumed by the Python backend. |
| QEMU_MULTIFD_CHANNELS | string | 2 | Consumed by the Python backend. |
| SAVE_STORAGE_TIMEOUT | string | 900 | Consumed by the Python backend. |

## S390X backend

| Variable | Values allowed | Default value | Explanation |
| --- | --- | --- | --- |
| WORKER_HOSTNAME | string | undef | Worker hostname |

## SCREENSHOT backend

| Variable | Values allowed | Default value | Explanation |
| --- | --- | --- | --- |
| NO_DEBUG_IO | string | unset | Consumed by the Python backend. |

## SPVM backend

| Variable | Values allowed | Default value | Explanation |
| --- | --- | --- | --- |
| NOVALINK_HOSTNAME | string | undef | Novalink target host to connect to |
| NOVALINK_PASSWORD | string | undef | Password to authenticate on Novalink host |

## SVIRT backend

| Variable | Values allowed | Default value | Explanation |
| --- | --- | --- | --- |
| VIRSH_GUEST | string |  | Where to look for VNC server (SUT or VM) |
| VIRSH_GUEST_PASSWORD | string |  | VNC password of the guest |
| VIRSH_HOSTNAME | string |  | SSH Host with virsh |
| VIRSH_INSTANCE | integer |  | VM's instance number on VIRSH_HOSTNAME |
| VIRSH_PASSWORD | string |  | Password for user account on above host |
| VIRSH_USERNAME | string |  | Username on above host, defaults to root |
| VIRSH_VMM_FAMILY | string |  | Host's hypervisor ('kvm', 'xen') |
| VMWARE_REMOTE_VMM | string |  | Set the vmware Virtual Machine Manager |

## SVIRT_COMMANDS backend

| Variable | Values allowed | Default value | Explanation |
| --- | --- | --- | --- |
| HYPERV_SERIAL_PORT | string | unset | Consumed by the Python backend. |
| HYPERV_SERVER | string | unset | Consumed by the Python backend. |
| JOBTOKEN | string | unset | Consumed by the Python backend. |
| VMWARE_HOST | string | unset | Consumed by the Python backend. |
| VMWARE_SERIAL_PORT | string | unset | Consumed by the Python backend. |

## SVIRT_VM backend

| Variable | Values allowed | Default value | Explanation |
| --- | --- | --- | --- |
| NUMDISKS | boolean | 1 | Consumed by the Python backend. |
| SVIRT_KEEP_VM_RUNNING | boolean | 1 | Consumed by the Python backend. |
| VIRSH_HOSTNAME | string | unset | Consumed by the Python backend. |
| VIRSH_PASSWORD | string | unset | Consumed by the Python backend. |
| VIRSH_USERNAME | string | root | Consumed by the Python backend. |

## VAGRANT backend

| Variable | Values allowed | Default value | Explanation |
| --- | --- | --- | --- |
| VAGRANT_BOX_URL | string | undef | URL to the json file that contains the links to the published versions of the vagrant boxes. This is only required for boxes that are hosted in the Open Build Service and not for those hosted on Vagrant Cloud. |
| VAGRANT_UP_TIMEOUT | integer | 300 | The maximum time in seconds that `vagrant up` is allowed to take (note that this includes download times as well). |

