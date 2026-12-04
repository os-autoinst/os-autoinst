# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Tkinter based debug viewer replacing the OpenCV debugviewer binary."""

import sys
import tkinter as tk
from pathlib import Path

from PIL import Image, ImageTk

WIDTH = 1024
HEIGHT = 768
REFRESH_MS = 300
TITLE = "Display window"
PLACEHOLDER_COLOR = "black"
USAGE = " Usage: debugviewer qemuscreenshot/last.png"
EXPECTED_ARGS = 2


def fit(image: Image.Image) -> Image.Image:
    """Scale an image to the fixed display size."""
    return image.convert("RGB").resize((WIDTH, HEIGHT))


def load_frame(path: Path) -> Image.Image:
    """Load a frame from disk and fall back to the placeholder on read errors."""
    try:
        with Image.open(path) as image:
            return fit(image)
    except OSError:
        return Image.new("RGB", (WIDTH, HEIGHT), PLACEHOLDER_COLOR)


class DebugViewer:
    """Refresh the last frame every REFRESH_MS and quit on the first keystroke."""

    def __init__(self, path: Path, root: tk.Tk | None = None) -> None:
        """Create the window and bind the exit keys."""
        self.path = path
        self.root = root if root is not None else tk.Tk()
        self.root.title(TITLE)
        self.label = tk.Label(self.root)
        self.label.pack()
        self.photo: ImageTk.PhotoImage | None = None
        self.running = True
        self.root.bind("<Key>", self.quit)
        self.root.protocol("WM_DELETE_WINDOW", self.quit)

    def show(self) -> None:
        """Render the current frame into the label."""
        self.photo = ImageTk.PhotoImage(load_frame(self.path), master=self.root)
        self.label.configure(image=self.photo)

    def tick(self) -> None:
        """Render one frame and schedule the next refresh while running."""
        self.show()
        if self.running:
            self.root.after(REFRESH_MS, self.tick)

    def quit(self, _event: object = None) -> None:
        """Stop the refresh loop and destroy the window."""
        self.running = False
        self.root.destroy()

    def run(self) -> None:
        """Show the first frame and enter the Tk main loop."""
        self.tick()
        self.root.mainloop()


def main(argv: list[str] | None = None) -> int:
    """Run the viewer for the single frame path given on the command line."""
    args = sys.argv if argv is None else argv
    if len(args) != EXPECTED_ARGS:
        sys.stdout.write(f"{USAGE}\n")
        return -1
    DebugViewer(Path(args[1])).run()
    return 0
