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
    # Workflow commands are single-line: lead with a newline (pytest's progress
    # characters share the line) and encode the traceback's newlines as %0A.
    body = text[:_MAX].replace("\r\n", "\n").replace("\r", "").replace("\n", "%0A")
    print(f"\n::error::{kind}: {body}", flush=True)


def pytest_collectreport(report: Any) -> None:
    if report.failed:
        _annotate(f"collect {report.nodeid}", str(report.longrepr))


def pytest_exception_interact(node: Any, call: Any, report: Any) -> None:
    if report.outcome != "failed":
        return
    excinfo = getattr(call, "excinfo", None)
    if excinfo is not None:
        body = str(excinfo.getrepr(style="short"))
    else:
        body = str(report.longrepr)
    # Adjuntar lo capturado (stdout + logs de HA): los fallos de setup sólo
    # aparecen ahí y los cuerpos de log de Actions no se pueden descargar.
    captured = "\n".join(content for _title, content in report.sections if content)
    if captured:
        body = f"{body}\n--- captured ---\n{captured}"
    _annotate(f"{node.nodeid} [{report.when}]", body)


def pytest_terminal_summary(terminalreporter: Any, exitstatus: int, config: Any) -> None:
    """Publish the pass/fail counts: green runs have no other readable signal."""
    parts = [
        f"{len(terminalreporter.stats.get(outcome, []))} {outcome}"
        for outcome in ("passed", "failed", "skipped", "error", "xfailed", "xpassed")
        if terminalreporter.stats.get(outcome)
    ]
    body = ", ".join(parts) or "no tests"
    print(f"\n::notice::pytest exit={exitstatus}: {body}", flush=True)
