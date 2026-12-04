# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shell snippets and checksums used by the VMware datastore helpers."""

from __future__ import annotations

import re
from pathlib import Path

from os_autoinst import log
from os_autoinst import vars as runtime_vars

SHA512_DIGEST_LENGTH = 128


def _indent(script: str, level: int = 0) -> str:
    """Indent a shell snippet for interpolation and strip its trailing newline."""
    script = script.removesuffix("\n")
    if not level:
        return script
    indentation = "    " * level
    return "\n".join(f"{indentation}{line}" if line else line for line in script.split("\n"))


def vmid_script(name: str) -> str:
    """Set vmid to the VM named exactly name, so openQA-SUT-1 does not match openQA-SUT-10."""
    return f"""vmid=$(vim-cmd vmsvc/getallvms | awk '$2 == "{name}" {{ print $1 }}')"""


def _tmp_image_path(dest: str, name: str) -> str:
    """Return the path of the temporary copy for an image."""
    return f"{dest}.{name}.part"


def _failure_note_path(dest: str, name: str) -> str:
    """Return the path of the file telling waiting jobs why verification failed."""
    return f"{dest}.{name}.failed"


def _verified_record_path(dest: str) -> str:
    """Return the path recording the checksum an image was verified against."""
    return f"{dest}.verified"


def _expected_checksum(file_basename: str) -> str | None:
    """Return the expected digest from CHECKSUM_<VAR> for the named image, or None."""
    for checksum_var in sorted(key for key in runtime_vars.to_dict() if key.startswith("CHECKSUM_")):
        image = runtime_vars.get_var(checksum_var.removeprefix("CHECKSUM_"))
        if image is None:
            continue
        if str(image).endswith(".xz") and not file_basename.endswith(".xz"):
            continue
        if Path(str(image)).name != file_basename:
            continue
        checksum = runtime_vars.get_var(checksum_var)
        if checksum is None:
            continue
        text = str(checksum)
        if re.fullmatch(r"(?:[0-9a-f]{64}|[0-9a-f]{128})", text, re.IGNORECASE):
            return text.lower()
        log.diag(f"Ignoring {checksum_var}, '{text}' is not a SHA-256 or SHA-512 digest")
    return None


def _digest_script(file: str, checksum: str) -> str:
    """Return a shell snippet setting _digest and _digests for a checksum length."""
    if len(checksum) == SHA512_DIGEST_LENGTH:
        return (
            f"_digest=$(openssl dgst -sha512 \"{file}\" 2>/dev/null | awk '{{print $NF}}')\n"
            '_digests="SHA-512 $_digest"\n'
        )
    return (
        f"_digest=$(openssl dgst -sha256 \"{file}\" 2>/dev/null | awk '{{print $NF}}')\n"
        '_digests="SHA-256 $_digest"\n'
        f'if [ "$_digest" != "{checksum}" ]; then\n'
        f"    _digest=$(openssl dgst -sha512 \"{file}\" 2>/dev/null | awk '{{print $NF}}' | cut -c1-64)\n"
        '    _digests="$_digests, SHA-512 truncated $_digest"\n'
        "fi\n"
    )


def _atomic_copy_script(
    source: str,
    dest: str,
    tmp: str,
    checksum: str | None = None,
    failure_note: str | None = None,
) -> str:
    """Return the shell snippet that copies an image atomically, verifying when asked."""
    copy = _replace_notice_script(dest) + (
        f'if ! dd if="{source}" of="{tmp}" bs=1M 2>/dev/null; then\n'
        f'    rm -f "{tmp}"\n'
        f'    echo "Unable to copy {source} to {dest}"\n'
        "    exit 1\n"
        "fi\n"
    )
    note = f'echo "$_mismatch" > "{failure_note}"' if failure_note else ":"
    verify = (
        ""
        if not checksum
        else _digest_script(tmp, checksum)
        + (
            f'if [ "$_digest" != "{checksum}" ]; then\n'
            f'    rm -f "{tmp}"\n'
            f'    _mismatch="Checksum mismatch for {source}, expected {checksum} but computed $_digests"\n'
            '    echo "$_mismatch"\n'
            f"    {note}\n"
            "    exit 1\n"
            "fi\n"
            f'echo "Verified {source} against its published checksum"\n'
        )
    )
    old_record = _verified_record_path(dest)
    publish = (
        f'if ! rm -f "{old_record}" || ! mv "{tmp}" "{dest}"; then\n'
        f'    rm -f "{tmp}"\n'
        f'    echo "Unable to publish {dest}, it might be held by a running VM"\n'
        "    exit 1\n"
        "fi\n"
    ) + _record_verified_script(dest, checksum)
    return copy + verify + publish + f'echo "Copied {source} to {dest}"\n'


def _atomic_decompress_script(source: str, dest: str, tmp: str, checksum: str | None = None) -> str:
    """Return the shell snippet that copies and decompresses an image atomically."""
    notice = _replace_notice_script(dest)
    record = _indent(_record_verified_script(dest, checksum), 1)
    old_record = _verified_record_path(dest)
    return (
        f"{notice}\n"
        f'if dd if="{source}" of="{tmp}.xz" bs=1M 2>/dev/null && xz --decompress "{tmp}.xz"'
        f' && rm -f "{old_record}" && mv "{tmp}" "{dest}"; then\n'
        f"{record}\n"
        f'    echo "Decompressed {source} to {dest}"\n'
        "else\n"
        f'    rm -f "{tmp}" "{tmp}.xz"\n'
        f'    echo "Unable to decompress {source} to {dest}"\n'
        "    exit 1\n"
        "fi\n"
    )


def _record_verified_script(dest: str, checksum: str | None = None) -> str:
    """Return the shell snippet writing the verification record."""
    record = _verified_record_path(dest)
    return f'echo "{checksum}" > "{record}"\n' if checksum else ""


def _verified_script(checksum: str | None = None) -> str:
    """Return the shell snippet defining _verified()."""
    if not checksum:
        return '_verified() { test -e "$1"; }\n'
    record = _verified_record_path("$1")
    return (
        f'_verified() {{\n    test -e "$1" || return 1\n    test "$(cat "{record}" 2>/dev/null)" = "{checksum}"\n}}\n'
    )


def _replace_notice_script(dest: str) -> str:
    """Return the shell snippet announcing that an unverified image is replaced."""
    return f'[ ! -e "{dest}" ] || echo "Replacing {dest}, it is not verified against the published checksum"\n'


def _copy_marker_path(dest: str) -> str:
    """Return the marker directory claimed by the job copying an image."""
    return f"{dest}.copying"


def _claim_copy_script(
    dest: str,
    owner: str,
    checksum: str | None = None,
    interval: int = 10,
    stall_timeout: int = 300,
) -> str:
    """Return the shell snippet ensuring only one job copies an image."""
    marker = _copy_marker_path(dest)
    own_note = _failure_note_path(dest, owner)
    waited_note = _failure_note_path(dest, "$_waited_for")
    check_waited = (
        ""
        if not checksum
        else _indent(
            f"""_owner=$(cat "{marker}/owner" 2>/dev/null)
_owner_left=''
[ -z "$_waited_for" ] || [ "$_owner" = "$_waited_for" ] || _owner_left=1
if [ -n "$_owner_left" ] && grep -qF "{checksum}" "{waited_note}" 2>/dev/null; then
    cat "{waited_note}"
    echo "Not copying {dest} again, the copy of $_waited_for failed its verification"
    exit 1
fi
[ -z "$_owner" ] || _waited_for=$_owner
""",
            1,
        )
    )
    return (
        "_claimed=''\n"
        "_heartbeat_pid=''\n"
        f"""_owns_marker() {{ test "$(cat "{marker}/owner" 2>/dev/null)" = "{owner}"; }}
_heartbeat() {{
    _beat=0
    while kill -0 $$ 2>/dev/null && _owns_marker; do
        _beat=$((_beat + 1))
        echo "$_beat" > "{marker}/heartbeat"
        sleep {interval}
    done
}}
_release_claim() {{
    if [ -n "$_heartbeat_pid" ]; then
        kill "$_heartbeat_pid" 2>/dev/null
    fi
    if [ -n "$_claimed" ] && _owns_marker; then
        rm -rf "{marker}"
    fi
    true
}}
trap _release_claim EXIT
_seen=''
_stalled=0
_waited_for=''
until _verified "{dest}"; do
{check_waited}
    if mkdir "{marker}" 2>/dev/null; then
        echo "{owner}" > "{marker}/owner"
        rm -f "{own_note}"
        _claimed=1
        _heartbeat > /dev/null 2>&1 &
        _heartbeat_pid=$!
        break
    fi
    _marker_state=$(cat "{marker}/owner" "{marker}/heartbeat" 2>/dev/null)
    if [ "$_marker_state" != "$_seen" ]; then
        _seen=$_marker_state
        _stalled=0
    else
        _stalled=$((_stalled + {interval}))
    fi
    if [ "$_stalled" -ge {stall_timeout} ]; then
        echo "No heartbeat from the job copying {dest} for {stall_timeout}s, taking the copy over"
        rm -rf "{marker}"
        _stalled=0
        continue
    fi
    echo "Waiting for another job to copy {dest}"
    sleep {interval}
done
"""
    )
