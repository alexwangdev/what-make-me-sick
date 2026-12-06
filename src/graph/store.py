"""Thread-safe wrapper around one relate-db connection.

relate connections are bound to the thread that opened them, so every statement runs on a
single dedicated worker thread. A version counter bumps on every write so the engine can
cache its diary snapshot.
"""
from __future__ import annotations

import atexit
import queue
import threading
import uuid
import weakref
from concurrent.futures import Future
from pathlib import Path

import relate

_OPEN = weakref.WeakSet()


@atexit.register
def _close_all():
    for s in list(_OPEN):
        try:
            s.close()
        except Exception:
            pass


class Store:
    def __init__(self, path: str | Path = ":memory:", read_only: bool = False):
        self.path = str(path)
        self.read_only = read_only
        self.version = 0
        self.token = uuid.uuid4().hex
        self._conn = None
        self._q: queue.Queue = queue.Queue()
        self._thread = threading.Thread(target=self._loop, name="relate-worker", daemon=True)
        self._thread.start()
        try:
            self._call(self._open)
        except Exception:
            self._q.put(None)
            self._thread = None
            raise
        _OPEN.add(self)

    # -- worker thread ---------------------------------------------------------------
    def _loop(self):
        while True:
            item = self._q.get()
            if item is None:
                return
            fn, args, fut = item
            try:
                fut.set_result(fn(*args))
            except BaseException as e:  # noqa: BLE001 - forwarded to the caller
                fut.set_exception(e)

    def _call(self, fn, *args):
        if self._thread is None:
            raise RuntimeError("store is closed")
        fut: Future = Future()
        self._q.put((fn, args, fut))
        return fut.result()

    def _open(self):
        self._conn = relate.connect(self.path, read_only=True) if self.read_only else relate.connect(self.path)

    # -- execution -----------------------------------------------------------------
    def _exec(self, query, params):
        cur = self._conn.execute(query, params or {})
        return [r.data() for r in cur.fetchall()]

    def run(self, query: str, params: dict | None = None) -> list[dict]:
        """Run a read statement and return plain-dict rows."""
        return self._call(self._exec, query, params)

    def _check_writable(self):
        if self.read_only:
            raise PermissionError("diary is open read-only; adopt it before writing")

    def write(self, query: str, params: dict | None = None) -> list[dict]:
        self._check_writable()
        rows = self._call(self._exec, query, params)
        self.version += 1
        return rows

    def write_many(self, statements: list[tuple[str, dict]]):
        """Run several writes in one transaction."""
        self._check_writable()

        def go():
            self._conn.autocommit = False
            try:
                for q, p in statements:
                    self._conn.execute(q, p or {})
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
            finally:
                self._conn.autocommit = True

        self._call(go)
        self.version += 1

    def counts(self) -> dict:
        nodes = {r["label"]: r["n"] for r in self.run(
            "MATCH (n) RETURN labels(n)[0] AS label, count(*) AS n")}
        edges = {r["t"]: r["n"] for r in self.run(
            "MATCH ()-[r]->() RETURN type(r) AS t, count(*) AS n")}
        return {"nodes": dict(sorted(nodes.items())), "edges": dict(sorted(edges.items()))}

    def close(self):
        if self._thread is None:
            return

        def go():
            if self._conn is not None:
                self._conn.close()
                self._conn = None

        try:
            self._call(go)
        finally:
            self._q.put(None)
            self._thread.join(timeout=5)
            self._thread = None
            _OPEN.discard(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
