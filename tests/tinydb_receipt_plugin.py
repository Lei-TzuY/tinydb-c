"""Record pytest collection and terminal execution, independent of exit code."""
import json
import os
from pathlib import Path


class Receipt:
    def __init__(self):
        self.warnings = []
        self.collected = []
        self.reports = {}
        self.collection_finished = False

    def pytest_collection_finish(self, session):
        self.collected = [item.nodeid for item in session.items]
        self.collection_finished = True

    def pytest_runtest_logreport(self, report):
        self.reports.setdefault(report.nodeid, {})[report.when] = report.outcome

    def pytest_warning_recorded(self, warning_message, when, nodeid, location):
        self.warnings.append({"message": str(warning_message.message),
                              "category": warning_message.category.__name__,
                              "when": when, "nodeid": nodeid})

    def pytest_sessionfinish(self, session, exitstatus):
        self.exitstatus = int(exitstatus)
        self.write()

    def pytest_unconfigure(self, config):
        if hasattr(self, "exitstatus"):
            self.write()

    def write(self):
        dest = Path(os.environ["TINYDB_PYTEST_INTERNAL_RECEIPT"])
        payload = {"collected": self.collected, "collection_finished": self.collection_finished,
                   "reports": self.reports, "warnings": self.warnings, "exitstatus": self.exitstatus}
        temp = dest.with_suffix(".tmp")
        temp.write_text(json.dumps(payload), encoding="utf-8")
        temp.replace(dest)


def pytest_configure(config):
    config.pluginmanager.register(Receipt(), "tinydb-execution-receipt")
