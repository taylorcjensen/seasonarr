"""One summary per destination; no library titles, paths, or credentials."""

from collections import Counter

from .delivery import DeliveryError, deliver


def summarize(report):
    summary = {"ok": report.ok, "date": report.date, "errors": list(report.errors), "instances": []}
    state = "complete" if report.ok else "failed"
    lines = [f"Seasonarr sync {state} {report.date}".rstrip(), *report.errors]
    for item in report.instances:
        if not item.actions and not item.errors:
            continue
        counts = Counter(row["action"] for row in item.actions)
        summary["instances"].append({
            "service": item.service,
            "name": item.name,
            "actions": dict(counts),
            "removal_bytes": item.removal_bytes,
            "errors": list(item.errors),
        })
        changes = [f"{key}: {value}" for key, value in counts.items() if key != "delete"]
        if item.removals:
            changes.append(item.totals(False))
        lines.append(f"{item.service}.{item.name}: " + ", ".join([*changes, *item.errors]))
    return summary, "\n".join(lines)


def notify(destinations, report):
    if not destinations or report.preview:
        return
    if report.ok and not any(item.actions for item in report.instances):
        return
    summary, message = summarize(report)
    for kind, settings in destinations.items():
        try:
            deliver(kind, settings, summary, message)
        except DeliveryError as exc:
            report.errors.append(f"{kind} notification failed: {exc}")
