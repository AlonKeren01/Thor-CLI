"""Evidence required before a native agent may propose or apply source edits."""

from .errors import ThorError
from .project import Project

EDIT_TOOLS = {"make_diff", "apply_diff"}


class EditPreparation:
    """Observe tool results; agent samples readiness before each model request.

    This proves concrete reads and an actual baseline, not semantic understanding.
    After the first approved edit, the original baseline remains the baseline;
    normal per-file stale-read and pinned-test checks still apply to every edit.
    """

    def __init__(self):
        self.listed = None
        self.reads = {}
        self.hits = set()
        self.baseline = None
        self.started = False

    def observe(self, name, result):
        if name == "run_tests" and "tests" in result and not self.started:
            report = result["tests"]
            # FAIL is a useful baseline. An unverified/skipped-only/empty run is
            # not evidence of executing the pinned suite.
            if (report.get("status") in ("PASS", "FAIL") and report.get("tests_run", 0) > 0
                    and not report.get("timed_out", False) and report.get("exit_code") in (0, 1)):
                self.baseline = {key: report.get(key) for key in ("status", "project_sha256", "test_sha256")}
        if not result.get("ok"):
            return
        if name == "list_files":
            self.listed = set(result["files"])
        elif name in ("read_file", "read_lines") and result.get("sha256"):
            path, digest = result["path"], result["sha256"]
            read = self.reads.get(path)
            if read is None or read["sha256"] != digest:
                read = {"sha256": digest, "ranges": [], "full": False}
                self.reads[path] = read
            if name == "read_file":
                read["full"] = True
            else:
                read["ranges"].append((result["start_line"], result["end_line"]))
        elif name in ("search_text", "semantic_search"):
            for hit in result["hits"]:
                self.hits.add((hit["path"], hit.get("line_number", hit.get("start_line")), hit["sha256"]))
        elif name == "apply_diff":
            self.started = True

    def covers(self, path, digest, first, last):
        read = self.reads.get(path)
        if not read or read["sha256"] != digest:
            return False
        if read["full"]:
            return True
        through = first - 1
        for start, end in sorted(read["ranges"]):
            if start > through + 1:
                break
            through = max(through, end)
        return through >= last

    def status(self, dispatcher):
        try:
            dispatcher.test_suite.check_unchanged()
            files = dispatcher.project.snapshot()
            hashes = Project.hashes(files)
        except (ThorError, OSError) as error:
            return {"ready": False, "missing": ["valid_project_and_pinned_tests"],
                    "next": str(error), "unread_tests": [], "baseline_status": "UNVERIFIED"}
        if self.started:
            return {"ready": True, "missing": [], "unread_tests": [],
                    "baseline_status": self.baseline["status"],
                    "next": "Continue with version-checked edits and pinned test feedback."}
        tests = dispatcher.test_suite.snapshot
        unread = [path for path in tests if path not in files or not self.covers(
            path, hashes[path], 1, len(files[path].decode("utf-8").splitlines()))]
        source_read = any(not path.casefold().startswith("test_") and read["sha256"] == hashes.get(path)
                          for path, read in self.reads.items())
        search_read = any(hashes.get(path) == digest and self.covers(path, digest, line, line)
                          for path, line, digest in self.hits)
        baseline_valid = (self.baseline is not None and self.baseline["project_sha256"] == hashes
                          and self.baseline["test_sha256"] == Project.hashes(tests))
        missing = []
        if self.listed != set(files):
            missing.append("list_files")
        if not search_read:
            missing.append("nonempty_search_and_context_read")
        if not source_read:
            missing.append("source_read")
        if not tests or unread:
            missing.append("visible_test_reads")
        if not baseline_valid:
            missing.append("baseline_test_run")
        next_step = {
            "list_files": "Call list_files to discover the current workspace.",
            "nonempty_search_and_context_read": "Find a nonempty search result, then read its matching context with read_file or read_lines.",
            "source_read": "Read the source modules needed for the change.",
            "visible_test_reads": "Read every pinned visible test file completely; read_file or combined line ranges both work. If there are no tests, a reviewed suite must be supplied before editing.",
            "baseline_test_run": "Call run_tests on the unchanged project. A completed PASS or FAIL with executed tests is required; UNVERIFIED does not count.",
        }
        return {"ready": not missing, "missing": missing, "unread_tests": unread,
                "baseline_status": self.baseline["status"] if baseline_valid else "NOT RUN OR STALE",
                "next": next_step[missing[0]] if missing else "Preparation complete. Editing tools are available on the next model turn. Read each target before editing it."}
