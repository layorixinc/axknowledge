import asyncio
import logging
from provider import compact, Unavailable
from vectors import Index


class Sync:
    """All queue and SQLite operations belong to the server event loop."""

    def __init__(self, store, home, spaces, provider):
        self.store = store
        self.spaces = spaces
        self.provider = provider
        self.index = Index(home)
        self.pending = {}
        self.wake = asyncio.Event()
        self.generation = 0

    def start(self):
        for space in self.spaces.intersection(self.store.spaces()):
            for cid, rev in self.index.reconcile(self.store, space).items():
                self.pending[space, cid] = rev
        if self.pending:
            self.wake.set()

    def changed(self, d):
        self.generation += 1
        space, cid = d["space"], d["id"]
        if space not in self.spaces:
            return d
        if (
            not d["deleted"]
            and self.index.db.execute(
                "SELECT 1 FROM vectors WHERE space=? AND id=? AND rev=?",
                (space, cid, d["revision"]),
            ).fetchone()
        ):
            return d
        with self.index.db:
            self.index.remove(space, cid)
        if d["deleted"]:
            self.pending.pop((space, cid), None)
        else:
            self.pending[space, cid] = d["revision"]
            self.wake.set()
        return d

    async def flush(self):
        batch = []
        for (space, cid), rev in list(self.pending.items())[:32]:
            d = await asyncio.to_thread(self.store.read, space, cid)
            if self.pending.get((space, cid)) != rev:
                continue
            if d["revision"] != rev or d["deleted"]:
                self.changed(d)
                continue
            batch.append(d)
        if not batch:
            return
        vectors = await self.provider.embed([compact(d) for d in batch])
        done = []
        with self.index.db:
            for d, v in zip(batch, vectors, strict=True):
                key = (d["space"], d["id"])
                if self.pending.get(key) != d["revision"]:
                    continue
                self.index.put(*key, d["revision"], d["relation"], v)
                done.append(key)
        for key in done:
            self.pending.pop(key)
        if done:
            self.generation += 1

    async def run(self):
        while True:
            await self.wake.wait()
            self.wake.clear()
            while self.pending:
                try:
                    await self.flush()
                except Unavailable:
                    logging.warning(
                        "Vector sync deferred: provider unavailable (%d records)",
                        len(self.pending),
                    )
                    await asyncio.sleep(60)
                except Exception:
                    # WO-16: an unexpected error used to end this task silently, stopping every
                    # later vector update. Log it and retry instead.
                    logging.exception("Vector sync failed (%d records pending)", len(self.pending))
                    await asyncio.sleep(60)
