"""Surface pytest failures as GitHub Actions annotations.

The Actions log bodies cannot be fetched through the API from this
environment (the blob storage host is unreachable), so without these
annotations a failing pytest job would be completely opaque: every
collection/setup/call failure becomes a ::error annotation on the check
run instead.
"""

from __future__ import annotations

from typing import Any

# GitHub cuts annotation messages at ~4096 chars: keep the head of the failure.
_MAX = 3800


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
        repr_body = str(excinfo.getrepr(style="short"))
    else:
        repr_body = str(report.longrepr)
    # El log capturado va PRIMERO (con ruido INFO/DEBUG/ loader fuera): los
    # fallos de setup de HA sólo aparecen ahí y los cuerpos de log de Actions
    # no se pueden descargar desde este entorno.
    captured_lines: list[str] = []
    for _title, content in report.sections:
        captured_lines.extend(
            line
            for line in content.splitlines()
            if line and not line.startswith(("INFO:", "DEBUG:", "WARNING:homeassistant.loader"))
        )
    body = "\n".join(captured_lines)
    prefix = f"{body}\n--- traceback ---\n" if body else ""
    # El final del repr lleva la excepción real ("E ..."): recortar por el
    # inicio si no entra entero en el límite de la anotación.
    budget = _MAX - len(prefix) - 40
    if budget > 0 and len(repr_body) > budget:
        repr_body = "...(inicio recortado)...\n" + repr_body[-budget:]
    _annotate(f"{node.nodeid} [{report.when}]", f"{prefix}{repr_body}")


def pytest_terminal_summary(terminalreporter: Any, exitstatus: int, config: Any) -> None:
    """Publish the pass/fail counts: green runs have no other readable signal."""
    parts = [
        f"{len(terminalreporter.stats.get(outcome, []))} {outcome}"
        for outcome in ("passed", "failed", "skipped", "error", "xfailed", "xpassed")
        if terminalreporter.stats.get(outcome)
    ]
    body = ", ".join(parts) or "no tests"
    print(f"\n::notice::pytest exit={exitstatus}: {body}", flush=True)
