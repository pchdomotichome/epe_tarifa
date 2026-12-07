"""Surface pytest failures as GitHub Actions annotations.

The Actions log bodies cannot be fetched through the API from this
environment (the blob storage host is unreachable), so without these
annotations a failing pytest job would be completely opaque: every
collection/setup/call failure becomes a ::error annotation on the check
run instead.
"""

from __future__ import annotations

from typing import Any

# GitHub caps a single annotation at 65535 chars; keep the head of the failure.
_MAX = 60000


def _annotate(kind: str, text: str) -> None:
    # Leading newline: pytest's progress characters ("F", ".") share the line.
    print(f"\n::error::{kind}: {text[:_MAX]}", flush=True)


def pytest_collectreport(report: Any) -> None:
    if report.failed:
        _annotate(f"collect {report.nodeid}", str(report.longrepr))


def pytest_exception_interact(node: Any, call: Any, report: Any) -> None:
    if report.outcome != "failed":
        return
    excinfo = getattr(call, "excinfo", None)
    if excinfo is not None:
        _annotate(f"{node.nodeid} [{report.when}]", str(excinfo.getrepr(style="short")))
    else:
        _annotate(f"{node.nodeid} [{report.when}]", str(report.longrepr))
