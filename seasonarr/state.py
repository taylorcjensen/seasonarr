"""A receipt starts with a confirmed grab, never a library scan."""

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path

from .config import Instance


def digest(*values):
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def scope(instance: Instance):
    return digest(instance.service, instance.name, instance.base_url)


@dataclass(frozen=True)
class Receipt:
    identity: str
    tags: list[str]
    grab: int
    download: str
    release: str
    created: str
    file: str | None = None


class Ledger:
    def __init__(self, connection, preview):
        self.db = connection
        self.preview = preview

    def receipts(self, source):
        return {
            (parent, episode): Receipt(**json.loads(data))
            for parent, episode, data in self.db.execute(
                "SELECT parent, episode, data FROM receipts WHERE source = ?", (source,)
            )
        }

    def put(self, source, parent, episode, receipt):
        if not self.preview:
            with self.db:
                self.db.execute(
                    "INSERT OR REPLACE INTO receipts VALUES(?,?,?,?)",
                    (source, parent, episode, json.dumps(asdict(receipt))),
                )

    def forget(self, source, parent, episode):
        if not self.preview:
            with self.db:
                self.db.execute(
                    "DELETE FROM receipts WHERE source=? AND parent=? AND episode=?",
                    (source, parent, episode),
                )

    def retire_instances(self, active):
        if not self.preview:
            with self.db:
                for (source,) in self.db.execute("SELECT DISTINCT source FROM receipts").fetchall():
                    if source not in active:
                        self.db.execute("DELETE FROM receipts WHERE source=?", (source,))


@contextmanager
def ledger(directory: Path, preview: bool):
    path = directory / "state.sqlite3"
    existing = path.exists()
    if preview:
        target = path.resolve().as_uri() + "?mode=ro" if existing else ":memory:"
    else:
        target = path
    db = sqlite3.connect(target, uri=preview)
    try:
        if not existing:
            with db:
                db.execute("""CREATE TABLE receipts(
                    source TEXT, parent INTEGER, episode INTEGER, data TEXT NOT NULL,
                    PRIMARY KEY(source, parent, episode))""")
                db.execute("PRAGMA user_version=1")
        if db.execute("PRAGMA user_version").fetchone()[0] != 1 or db.execute(
            "PRAGMA quick_check"
        ).fetchall() != [("ok",)]:
            raise sqlite3.DatabaseError("unknown or damaged state")
        yield Ledger(db, preview)
    finally:
        db.close()
