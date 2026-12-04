# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Constants shared by the VNC client modules."""

from __future__ import annotations

import re
import sys

MAX_PROTOCOL_VERSION = "003.008"
MAX_PROTOCOL_HANDSHAKE = b"RFB 003.008\n"
CLIENT_IS_BIG_ENDIAN = sys.byteorder == "big"
DEFAULT_PORT = 5900
LOCAL_HOST = re.compile(r"(localhost|127\.0\.0\.\d+|::1)")

SUPPORTED_DEPTHS: dict[int, dict[str, int]] = {
    32: {
        "bpp": 32,
        "true_colour": 1,
        "red_max": 255,
        "green_max": 255,
        "blue_max": 255,
        "red_shift": 16,
        "green_shift": 8,
        "blue_shift": 0,
    },
    24: {
        "bpp": 32,
        "true_colour": 1,
        "red_max": 255,
        "green_max": 255,
        "blue_max": 255,
        "red_shift": 16,
        "green_shift": 8,
        "blue_shift": 0,
    },
    16: {
        "bpp": 16,
        "true_colour": 1,
        "red_max": 31,
        "green_max": 31,
        "blue_max": 31,
        "red_shift": 10,
        "green_shift": 5,
        "blue_shift": 0,
    },
    15: {
        "bpp": 16,
        "true_colour": 1,
        "red_max": 31,
        "green_max": 31,
        "blue_max": 31,
        "red_shift": 10,
        "green_shift": 5,
        "blue_shift": 0,
    },
    8: {
        "bpp": 8,
        "true_colour": 0,
        "red_max": 8,
        "green_max": 8,
        "blue_max": 4,
        "red_shift": 5,
        "green_shift": 2,
        "blue_shift": 0,
    },
}

ENCODINGS = [
    {"num": 16, "name": "ZRLE", "supported": 1},
    {"num": 0, "name": "Raw", "supported": 1},
    {"num": 7, "name": "Tight", "supported": 1},
    {"num": -24, "name": "JPEG quality", "supported": 1},
    {"num": -223, "name": "DesktopSize", "supported": 1},
    {"num": -224, "name": "VNC_ENCODING_LAST_RECT", "supported": 1},
    {"num": -257, "name": "VNC_ENCODING_POINTER_TYPE_CHANGE", "supported": 1},
    {"num": -261, "name": "VNC_ENCODING_LED_STATE", "supported": 1},
]

MSG_FRAMEBUFFER_UPDATE = 0
MSG_COLOUR_MAP = 1
MSG_BELL = 2
MSG_CUT_TEXT = 3
MSG_IKVM_FRONT_GROUND = 0x04
MSG_IKVM_KEEP_ALIVE = 0x16
MSG_IKVM_VIDEO_INFO = 0x33
MSG_IKVM_MOUSE_INFO = 0x37
MSG_IKVM_SESSION = 0x39
MSG_IKVM_VIEWER_LANG = 0x3C
ENC_RAW = 0
ENC_TIGHT = 7
ENC_ZRLE = 16
ENC_DESKTOP_SIZE = -223
ENC_LAST_RECT = -224
ENC_POINTER_TYPE_CHANGE = -257
ENC_LED_STATE = -261
IKVM_ENC_RGB555 = 89
IKVM_ENC_AST2100 = 87
IKVM_SCREEN_OFF_LIMIT = 33000
IKVM_TUNNEL_LIMIT = 0x1000000
SEC_TYPE_NONE = 1
SEC_TYPE_VNC = 2
SEC_TYPE_IKVM = 16
SEC_TYPE_TLS = 30
TIGHT_FILL = 0x80
TIGHT_JPEG = 0x90
TIGHT_PIXEL_SIZE = 3
STALL_FORCE_SECONDS = 2
DEFAULT_SSH_PORT = 22
FONT_INDEX_MIN_BYTES = 2
TIGHT_TRUE_COLOUR_BPP = 32
TIGHT_TRUE_COLOUR_DEPTH = 24

KEYMAP_X11 = {
    "esc": 0xFF1B,
    "down": 0xFF54,
    "right": 0xFF53,
    "up": 0xFF52,
    "left": 0xFF51,
    "equal": ord("="),
    "spc": ord(" "),
    "minus": ord("-"),
    "shift": 0xFFE1,
    "ctrl": 0xFFE3,
    "caps": 0xFFE5,
    "meta": 0xFFE7,
    "alt": 0xFFE9,
    "altgr": 0xFFEA,
    "ret": 0xFF0D,
    "tab": 0xFF09,
    "backspace": 0xFF08,
    "end": 0xFF57,
    "delete": 0xFFFF,
    "home": 0xFF50,
    "insert": 0xFF63,
    "pgup": 0xFF55,
    "pgdn": 0xFF56,
    "sysrq": 0xFF15,
    "super": 0xFFEB,
}

KEYMAP_IKVM = {
    "ctrl": 0xE0,
    "shift": 0xE1,
    "alt": 0xE2,
    "meta": 0xE3,
    "caps": 0x39,
    "sysrq": 0x9A,
    "end": 0x4D,
    "delete": 0x4C,
    "home": 0x4A,
    "insert": 0x49,
    "super": 0xE3,
    "pgup": 0x4B,
    "pgdn": 0x4E,
    "left": 0x50,
    "right": 0x4F,
    "up": 0x52,
    "down": 0x51,
    "0": 0x27,
    "ret": 0x28,
    "esc": 0x29,
    "backspace": 0x2A,
    "tab": 0x2B,
    " ": 0x2C,
    "spc": 0x2C,
    "minus": 0x2D,
    "=": 0x2E,
    "[": 0x2F,
    "]": 0x30,
    "\\": 0x31,
    ";": 0x33,
    "'": 0x34,
    "`": 0x35,
    ",": 0x36,
    ".": 0x37,
    "/": 0x38,
}

SHIFT_KEYS = {
    "~": "`",
    "!": "1",
    "@": "2",
    "#": "3",
    "$": "4",
    "%": "5",
    "^": "6",
    "&": "7",
    "*": "8",
    "(": "9",
    ")": "0",
    "_": "minus",
    "+": "=",
    "{": "[",
    "}": "]",
    "|": "\\",
    ":": ";",
    '"': "'",
    "<": ",",
    ">": ".",
    "?": "/",
}

_SOCKET_ERROR = "socket does not exist. Probably your backend instance could not start or died."
