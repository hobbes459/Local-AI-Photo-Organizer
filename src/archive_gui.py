"""Minimal graphical interface for automated media archival."""

import argparse
import os
import queue
import threading
import time
import tkinter as tk

from tkinter import ttk, filedialog, messagebox

from src.archive_workflow import run_archive_workflow


VERSION = "Beta v1.0"


STAGE_NAMES = {
    "starting": "Starting",
    "discovery": "Discovering media",
    "analysis": "Analyzing media",
    "metadata": "Extracting metadata",
    "sensitive": "Screening sensitive content",
    "visual_duplicates": "Finding visual duplicates",
    "semantic": "Categorizing photographs",
    "faces": "Analyzing faces",
    "quality": "Assessing image quality",
    "person_groups": "Grouping faces",
    "planning": "Organizing archive",
    "incremental_inventory": "Checking existing archive",
    "preflight": "Checking destination",
    "copying": "Copying and verifying files",
    "audit": "Verifying archive",
    "finished": "Processing finished",
}


def run_worker(settings, events, stop_event):
    """Run the archival workflow outside the GUI thread."""

    last_stage = None
    last_update = 0.0

    def progress(stage, details):

        nonlocal last_stage, last_update

        # Cancellation is cooperative. Existing backend
        # interruption handlers preserve completed work.
        if stop_event.is_set() and stage != "finished":
            raise KeyboardInterrupt()

        now = time.monotonic()

        # Avoid flooding the GUI with thousands of updates.
        if (
            stage != last_stage
            or now - last_update >= 0.25
            or stage == "finished"
        ):

            events.put((
                "progress",
                (stage, dict(details)),
            ))

            last_stage = stage
            last_update = now

    try:

        progress("starting", {})

        result = run_archive_workflow(
            **settings,
            progress=progress,
        )

        events.put(("result", result))

    except KeyboardInterrupt:

        events.put(("stopped", None))

    except Exception as error:

        events.put((
            "error",
            f"{type(error).__name__}: {error}",
        ))


class ArchiveApplication:

    def __init__(self, root, destination=""):

        self.root = root

        root.title(f"Local Photo Organizer - {VERSION}")
        root.geometry("660x580")
        root.minsize(540, 550)

        self.events = queue.Queue()
        self.stop_event = threading.Event()

        self.worker = None
        self.running = False
        self.closing = False

        self.destination = tk.StringVar(
            value=destination
        )

        self.max_video_mib = tk.StringVar(
            value="1024"
        )

        self.min_other_photos = tk.StringVar(value="1")

        self.status = tk.StringVar(value="Ready")

        self.details = tk.StringVar(
            value="Select source and destination folders."
        )

        frame = ttk.Frame(root, padding=16)

        frame.pack(fill="both", expand=True)

        frame.columnconfigure(0, weight=1)

        heading = ttk.Frame(frame)
        heading.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 14))

        ttk.Label(
            heading,
            text="Local Photo Organizer",
            font=("Segoe UI", 16, "bold"),
        ).pack(anchor="w")
        ttk.Label(heading, text="Created by Russell Carter").pack(anchor="w")

        ttk.Label(
            frame, text="Source drives / folders"
        ).grid(
            row=1, column=0, sticky="w"
        )

        self.sources = tk.Listbox(
            frame,
            height=4,
            selectmode=tk.EXTENDED,
            exportselection=False,
        )

        self.sources.grid(
            row=2, column=0,
            columnspan=2,
            sticky="ew",
            pady=(4, 4),
        )

        source_buttons = ttk.Frame(frame)

        source_buttons.grid(
            row=3, column=0,
            columnspan=2, sticky="w",
        )

        self.add_button = ttk.Button(
            source_buttons,
            text="Add Source",
            command=lambda: self.add_directory(
                self.sources, "Select source drive or folder"
            ),
        )

        self.add_button.pack(side="left")

        self.remove_button = ttk.Button(
            source_buttons,
            text="Remove Selected",
            command=lambda: self.remove_directories(self.sources),
        )

        self.remove_button.pack(
            side="left", padx=(6, 0)
        )

        ttk.Label(
            frame, text="Destination folder"
        ).grid(
            row=4, column=0,
            sticky="w",
            pady=(16, 4),
        )

        self.destination_entry = ttk.Entry(
            frame,
            textvariable=self.destination,
        )

        self.destination_entry.grid(
            row=5, column=0,
            sticky="ew",
        )

        self.browse_button = ttk.Button(
            frame,
            text="Browse...",
            command=self.choose_destination,
        )

        self.browse_button.grid(
            row=5, column=1,
            padx=(6, 0),
        )

        ttk.Label(
            frame, text="Maximum video size (MiB; 0 = unlimited)"
        ).grid(row=6, column=0, sticky="w", pady=(12, 0))

        self.video_entry = ttk.Entry(
            frame, textvariable=self.max_video_mib, width=10
        )
        self.video_entry.grid(row=6, column=1, sticky="e", pady=(12, 0))

        ttk.Label(
            frame, text="Minimum Facial Matches To Be Considered For Separation"
        ).grid(row=7, column=0, sticky="w", pady=(8, 0))

        self.person_entry = ttk.Spinbox(
            frame, from_=1, to=100, width=8,
            textvariable=self.min_other_photos,
        )
        self.person_entry.grid(row=7, column=1, sticky="e", pady=(8, 0))

        exclusion_buttons = ttk.Frame(frame)
        exclusion_buttons.grid(
            row=8, column=0, columnspan=2, sticky="w", pady=(12, 4)
        )

        self.exclude_button = ttk.Button(
            exclusion_buttons,
            text="Exclude Directories",
            command=lambda: self.add_directory(
                self.exclusions, "Select a directory to exclude"
            ),
        )
        self.exclude_button.pack(side="left")

        self.remove_exclusion_button = ttk.Button(
            exclusion_buttons,
            text="Remove Exclusion",
            command=lambda: self.remove_directories(self.exclusions),
        )
        self.remove_exclusion_button.pack(side="left", padx=(6, 0))

        exclusion_list = ttk.Frame(frame)
        exclusion_list.grid(row=9, column=0, columnspan=2, sticky="ew")

        self.exclusions = tk.Listbox(
            exclusion_list,
            height=3,
            selectmode=tk.EXTENDED,
            exportselection=False,
        )
        scrollbar = ttk.Scrollbar(
            exclusion_list, orient="vertical", command=self.exclusions.yview
        )
        self.exclusions.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.exclusions.pack(side="left", fill="both", expand=True)

        buttons = ttk.Frame(frame)

        buttons.grid(
            row=10, column=0,
            columnspan=2,
            sticky="ew",
            pady=(14, 14),
        )

        self.start_button = ttk.Button(
            buttons,
            text="Start / Resume",
            command=self.start,
        )

        self.start_button.pack(
            side="left", fill="x",
            expand=True,
        )

        self.stop_button = ttk.Button(
            buttons,
            text="Stop Safely",
            command=self.stop,
            state="disabled",
        )

        self.stop_button.pack(
            side="left", fill="x",
            expand=True, padx=(8, 0),
        )

        ttk.Label(
            frame,
            textvariable=self.status,
            font=("Segoe UI", 11, "bold"),
        ).grid(
            row=11, column=0,
            columnspan=2, sticky="w",
        )

        self.progress_bar = ttk.Progressbar(
            frame,
            mode="indeterminate",
        )

        self.progress_bar.grid(
            row=12, column=0,
            columnspan=2, sticky="ew",
            pady=(8, 8),
        )

        ttk.Label(
            frame,
            textvariable=self.details,
            wraplength=530,
            justify="left",
        ).grid(
            row=13, column=0,
            columnspan=2, sticky="w",
        )

        root.protocol(
            "WM_DELETE_WINDOW",
            self.close,
        )

        root.after(100, self.poll_events)

    def add_directory(self, directory_list, title):

        folder = filedialog.askdirectory(
            parent=self.root, title=title, mustexist=True
        )
        if not folder:
            return

        folder = os.path.abspath(folder)
        existing = {
            os.path.normcase(value) for value in directory_list.get(0, tk.END)
        }
        if os.path.normcase(folder) not in existing:
            directory_list.insert(tk.END, folder)
            directory_list.see(tk.END)

    def remove_directories(self, directory_list):

        for index in reversed(directory_list.curselection()):
            directory_list.delete(index)

    def choose_destination(self):

        folder = filedialog.askdirectory(
            title="Select destination folder",
            mustexist=False,
        )

        if folder:

            self.destination.set(
                os.path.abspath(folder)
            )

    def set_running(self, running):

        self.running = running

        state = "disabled" if running else "normal"

        for widget in (
            self.sources,
            self.add_button,
            self.remove_button,
            self.destination_entry,
            self.browse_button,
            self.video_entry,
            self.person_entry,
            self.exclusions,
            self.exclude_button,
            self.remove_exclusion_button,
            self.start_button,
        ):

            widget.configure(state=state)

        self.stop_button.configure(
            state="normal" if running else "disabled"
        )

        if running:

            self.progress_bar.start(12)

        else:

            self.progress_bar.stop()

    def start(self):

        if self.running:
            return

        sources = list(
            self.sources.get(0, tk.END)
        )

        destination = self.destination.get().strip()

        if not sources or not destination:

            messagebox.showerror(
                "Missing selection",
                "Select at least one source and a destination.",
            )

            return

        if not os.path.isabs(destination):

            messagebox.showerror(
                "Invalid destination",
                "Enter an absolute destination path.",
            )

            return

        try:

            maximum = int(
                self.max_video_mib.get()
            )

            if maximum < 0:
                raise ValueError()

        except ValueError:

            messagebox.showerror(
                "Invalid video limit",
                "Enter a nonnegative whole number.",
            )

            return

        try:
            minimum_other_photos = int(self.min_other_photos.get())
            if not 1 <= minimum_other_photos <= 100:
                raise ValueError
        except ValueError:
            messagebox.showerror(
                "Invalid facial match minimum",
                "Enter a whole number from 1 to 100.",
            )
            return

        settings = {
            "source": sources,
            "destination": destination,
            "max_video_mib": maximum,
            "min_other_photos": minimum_other_photos,
            "exclusions": list(self.exclusions.get(0, tk.END)),
            "new_pass": True,
        }

        self.stop_event.clear()

        self.set_running(True)

        self.status.set("Starting")
        self.details.set(
            "Original files will not be moved or deleted."
        )

        self.worker = threading.Thread(
            target=run_worker,
            args=(
                settings,
                self.events,
                self.stop_event,
            ),
            daemon=False,
        )

        self.worker.start()

    def stop(self):

        if not self.running:
            return

        self.stop_event.set()

        self.status.set("Stopping safely...")

        self.details.set(
            "Waiting for the next safe processing checkpoint."
        )

        self.stop_button.configure(state="disabled")

    def finish(self):

        self.set_running(False)

        if self.closing:

            self.root.destroy()

    def poll_events(self):

        try:

            while True:

                kind, payload = self.events.get_nowait()

                if kind == "progress":

                    if self.stop_event.is_set():
                        continue

                    stage, details = payload

                    self.status.set(
                        STAGE_NAMES.get(stage, stage)
                    )

                    numbers = [
                        f"{key.replace('_', ' ').title()}: {value:,}"
                        for key, value in details.items()
                        if type(value) is int
                    ]

                    self.details.set(
                        " | ".join(numbers[:8])
                        or "Processing..."
                    )

                elif kind == "result":

                    summary = payload["archive_summary"]

                    status = payload["status"]

                    self.status.set(
                        f"Finished - {status.title()}"
                    )

                    extra = summary.get("additional_photo_placements", 0)
                    self.details.set(
                        f"Planned copies: {summary['copy']:,} "
                        f"({extra:,} extra folder placements)\n"
                        f"Exact duplicates: "
                        f"{summary['exact_duplicate']:,}\n"
                        f"Excluded: {summary['excluded']:,}\n"
                        f"Pending: {summary['pending']:,}\n"
                        f"Verified copies: "
                        f"{payload['audit']['summary']['verified_copies']:,}"
                    )

                    self.finish()

                elif kind == "stopped":

                    self.status.set("Stopped safely")

                    self.details.set(
                        "Saved progress retained. "
                        "Use the same selections to resume."
                    )

                    self.finish()

                elif kind == "error":

                    self.status.set("Operation stopped")
                    self.details.set(payload)

                    self.finish()

        except queue.Empty:

            pass

        if not self.closing or self.running:

            self.root.after(100, self.poll_events)

    def close(self):

        if self.running:

            self.closing = True
            self.stop()

        else:

            self.root.destroy()


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--destination",
        default="",
    )

    args = parser.parse_args()

    root = tk.Tk()

    ArchiveApplication(
        root,
        destination=args.destination,
    )

    root.mainloop()


if __name__ == "__main__":
    main()
