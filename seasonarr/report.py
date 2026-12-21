"""Per-run results, never persisted. Record a live action only after the API accepts it."""

from dataclasses import asdict, dataclass, field

from .sizes import format_bytes


@dataclass
class InstanceResult:
    service: str
    name: str
    matched: int = 0
    actions: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def removals(self):
        return [row for row in self.actions if row["action"] == "delete"]

    @property
    def removal_bytes(self):
        sizes = [row["size_bytes"] for row in self.removals]
        return None if None in sizes else sum(sizes)

    def totals(self, preview):
        size = self.removal_bytes
        amount = "total size unknown" if size is None else format_bytes(size)
        count = len(self.removals)
        noun = "file" if count == 1 else "files"
        return f"{count} {noun} {'to remove' if preview else 'removed'} ({amount})"

    def record(self, action, **fields):
        self.actions.append({"action": action, **fields})


@dataclass
class SyncReport:
    preview: bool
    date: str = ""
    instances: list[InstanceResult] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self):
        return not self.errors and not any(item.errors for item in self.instances)

    def data(self):
        data = {"ok": self.ok, **asdict(self)}
        for row, result in zip(data["instances"], self.instances, strict=True):
            row.update(removal_files=len(result.removals), removal_bytes=result.removal_bytes)
        return data
