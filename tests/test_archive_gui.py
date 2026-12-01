"""Tests for the graphical workflow controller."""

import os
import queue
import threading
import tkinter as tk
import unittest

from unittest.mock import patch

from src.archive_gui import ArchiveApplication, run_worker


class ArchiveGUITests(unittest.TestCase):

    def setUp(self):

        self.events = queue.Queue()
        self.stop_event = threading.Event()

        self.settings = {
            "source": ["ExampleSource"],
            "destination": "ExampleArchive",
        }

    def run_job(self):

        run_worker(
            self.settings,
            self.events,
            self.stop_event,
        )

        results = []

        while not self.events.empty():
            results.append(self.events.get_nowait())

        return results

    def test_successful_worker(self):

        expected = {"status": "passed"}

        with patch(
            "src.archive_gui.run_archive_workflow",
            return_value=expected,
        ) as workflow:

            results = self.run_job()

        workflow.assert_called_once()
        self.assertEqual(results[-1], ("result", expected))

    def test_cooperative_interruption(self):

        def simulated_workflow(*args, **kwargs):

            self.stop_event.set()

            kwargs["progress"](
                "copying",
                {"verified_copies": 10},
            )

            raise AssertionError(
                "Cancellation was not honored"
            )

        with patch(
            "src.archive_gui.run_archive_workflow",
            side_effect=simulated_workflow,
        ):

            results = self.run_job()

        self.assertEqual(results[-1], ("stopped", None))

    def test_worker_reports_error(self):

        with patch(
            "src.archive_gui.run_archive_workflow",
            side_effect=OSError("Drive unavailable"),
        ):

            results = self.run_job()

        self.assertEqual(
            results[-1],
            ("error", "OSError: Drive unavailable"),
        )


class ArchiveControlsTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk display unavailable: {error}")
        self.addCleanup(self.root.destroy)
        self.root.withdraw()
        self.app = ArchiveApplication(self.root, destination=os.path.abspath("Archive"))

    def test_options_are_on_main_screen(self):
        frame = self.app.person_entry.master
        labels = [widget.cget("text") for widget in frame.winfo_children()
                  if widget.winfo_class() in ("TLabel", "TCheckbutton")]
        self.assertIn("Minimum Facial Matches To Be Considered For Separation", labels)
        self.assertIn("Maximum video size (MiB; 0 = unlimited)", labels)
        self.assertNotIn("Advanced settings", labels)

    def test_folder_picker_adds_unique_exclusions_and_passes_list_to_worker(self):
        first = os.path.abspath("Skip first")
        second = os.path.abspath("Skip second")
        self.assertTrue(hasattr(self.app, "exclude_button"), "Folder picker is missing")
        with patch("src.archive_gui.filedialog.askdirectory",
                   side_effect=[first, second, first, ""]) as picker:
            for _ in range(4):
                self.app.exclude_button.invoke()
        self.assertEqual(self.app.exclusions.get(0, tk.END), (first, second))
        self.assertTrue(all(call.kwargs["mustexist"] for call in picker.call_args_list))

        self.app.exclusions.selection_set(0)
        self.app.remove_exclusion_button.invoke()
        self.app.sources.insert(tk.END, os.path.abspath("Source"))
        self.app.min_other_photos.set("10")
        with patch("src.archive_gui.threading.Thread") as worker:
            self.app.start()
        settings = worker.call_args.kwargs["args"][0]
        self.assertEqual(settings["exclusions"], [second])
        self.assertEqual(settings["min_other_photos"], 10)
        self.assertIn("disabled", self.app.exclude_button.state())
        self.assertIn("disabled", self.app.remove_exclusion_button.state())


if __name__ == "__main__":
    unittest.main()
