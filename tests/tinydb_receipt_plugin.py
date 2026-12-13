"""Record pytest collection and terminal execution, independent of exit code."""
import json
import os
from pathlib import Path


class Receipt:
    def __init__(self):
        self.collected = []
        self.reports = {}
        self.collection_finished = False

    def pytest_collection_finish(self, session):
        self.collected = [item.nodeid for item in session.items]
        self.collection_finished = True

    def pytest_runtest_logreport(self, report):
        self.reports.setdefault(report.nodeid, {})[report.when] = report.outcome

    def pytest_sessionfinish(self, session, exitstatus):
        dest = Path(os.environ["TINYDB_PYTEST_INTERNAL_RECEIPT"])
        payload = {"collected": self.collected, "collection_finished": self.collection_finished,
                   "reports": self.reports, "exitstatus": int(exitstatus)}
        temp = dest.with_suffix(".tmp")
        temp.write_text(json.dumps(payload), encoding="utf-8")
        temp.replace(dest)


def pytest_configure(config):
    config.pluginmanager.register(Receipt(), "tinydb-execution-receipt")
