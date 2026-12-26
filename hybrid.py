import asyncio
import time
from collections import OrderedDict
from dedupe import group
from errors import Overloaded
from provider import Provider, Unavailable, sanitize
from import_studio import redact
from sync_vectors import Sync


def allowlist(policy):
    """External-search policy (external-spaces.json): a list of spaces, or ["*"] for every space,
    including spaces created later. Returns (spaces, everything)."""
    from graph import name

    if not isinstance(policy, list):
        raise ValueError("Expected list of external spaces")
    if "*" in policy:
        if policy != ["*"]:
            raise ValueError('Use ["*"] alone or a list of spaces')
        return set(), True
    for space in policy:
        name(space)
    return set(policy), False


DECISIVE = ("Decision", "Preference")


def coverage(d):
    asked = len(d.get("matched", ())) + len(d.get("unmatched", ()))
    return len(d.get("matched", ())) / asked if asked else 0.0


def promote(rows, primary, relevant):
    """WO-18: move the first relevant decision of the current project (primary space) to the top.
    Returns True when the order changed."""
    for i, d in enumerate(rows):
        # WO-19: a past version stays searchable but never leads.
        if d.get("superseded"):
            continue
        if d["space"] == primary and d["relation"] in DECISIVE and (d["space"], d["id"]) in relevant:
            if i:
                rows.insert(0, rows.pop(i))
            return bool(i)
    return False


def prioritize(rows, spaces, dense=()):
    """WO-18: label each result's role and lead with a relevant project decision. The first space
    is the current project (axk scope order); relevance is a dense top-3 hit or half the asked words."""
    primary = spaces[0]
    for d in rows:
        d["space_role"] = "primary" if d["space"] == primary else "shared"
    if len(spaces) < 2:
        return False
    # A past version's words never make the current version of the same id relevant (WO-19).
    relevant = set(dense) | {
        (d["space"], d["id"]) for d in rows if not d.get("superseded") and coverage(d) >= 0.5
    }
    return promote(rows, primary, relevant)


PINNED, RELATIVE = 2, 0.9


def pinned(by_space, primary):
    """WO-19: the current project's dense hits that a crowded shared space would push out of the
    fused list: its top PINNED keys, and those of them close enough to the overall best dense score
    (RELATIVE) to count as relevant for promotion."""
    best = max((s for hits in by_space.values() for s, _ in hits[:1]), default=0.0)
    top = by_space.get(primary, [])[:PINNED]
    keys = [(primary, cid) for _, cid in top]
    strong = [(primary, cid) for s, cid in top[:1] if best > 0 and s >= RELATIVE * best]
    return keys, strong


def rare_last(rows, lacking):
    """WO-19: rows without the query's rare identifier follow the rows that have it (stable)."""
    if not lacking:
        return rows
    return [d for d in rows if (d["space"], d["id"]) not in lacking] + [
        d for d in rows if (d["space"], d["id"]) in lacking
    ]


def fuse(a, b):
    weights = {}
    for ids in (a, b):
        for i, key in enumerate(ids):
            weights[key] = weights.get(key, 0) + 1 / (10 + i)
    return sorted(weights, key=weights.get, reverse=True)


class Engine:
    """Searches run on the event loop; store calls run in worker threads.

    Identical searches at one index generation share a single flight task that
    survives caller cancellation, so abandoned work still counts toward
    max_flights until it finishes.
    """

    def __init__(self, store, home, spaces, provider=None):
        self.store = store
        self.provider = provider or Provider()
        self.sync = Sync(store, home, spaces, self.provider)
        self.cache = OrderedDict()
        self.cache_epoch = self.sync.generation
        self.flights = {}
        self.max_flights = 64
        self.slots = asyncio.Semaphore(4)
        self.metrics = dict.fromkeys(
            (
                "searches",
                "hits",
                "coalesced",
                "flights",
                "outstanding",
                "busy",
                "failures",
                "unavailable",
                "queue_timeout",
                "index_changed",
                "query_embeds",
                "judge_calls",
            ),
            0,
        )

    async def search(self, spaces, query, limit, relation, mode, revisions="current"):
        spaces = tuple(dict.fromkeys(spaces))
        if not 1 <= limit <= 50 or not 1 <= len(query) <= 400:
            raise ValueError("limit 1..50, query 1..400")
        if mode not in ("auto", "local", "hybrid"):
            raise ValueError("Use auto, local or hybrid")
        if revisions not in ("current", "all"):
            raise ValueError("revisions must be current or all")
        self.metrics["searches"] += 1
        epoch = self.sync.generation
        if epoch != self.cache_epoch:
            self.cache.clear()
            self.cache_epoch = epoch
        key = (spaces, query, limit, relation, mode, revisions)
        cached = self.cache.get(key)
        if cached and cached[0] > time.monotonic():
            self.cache.move_to_end(key)
            self.metrics["hits"] += 1
            return dict(cached[1], cached=True)
        flight = self.flights.get((epoch, key))
        if flight:
            self.metrics["coalesced"] += 1
        else:
            if len(self.flights) >= self.max_flights:
                self.metrics["busy"] += 1
                raise Overloaded("Too many concurrent searches; retry shortly")
            flight = asyncio.create_task(self._run(epoch, key))
            self.flights[epoch, key] = flight
            self.metrics["flights"] += 1
            self.metrics["outstanding"] = len(self.flights)
            flight.add_done_callback(lambda t, k=(epoch, key): self._landed(k, t))
        return dict(await asyncio.shield(flight))

    def _landed(self, k, task):
        if self.flights.get(k) is task:
            del self.flights[k]
        self.metrics["outstanding"] = len(self.flights)
        if not task.cancelled() and task.exception() is not None:
            self.metrics["failures"] += 1

    async def _run(self, epoch, key):
        spaces, query, limit, relation, mode, revisions = key
        allowed = self.sync.spaces.issuperset(spaces)
        # Past versions have no vectors; searching them stays local.
        online = (
            allowed
            and mode != "local"
            and revisions == "current"
            and redact(query) == query
            and sanitize(query) == " ".join(query.split())
        )
        n = max(8, limit) if online else limit
        local = await asyncio.to_thread(self.store.search, spaces, query, n, relation, revisions)
        # The hybrid path fuses and judges the unpromoted local order, then promotes itself.
        rows = list(local)
        promoted = prioritize(rows, spaces)
        result = dict(
            result=rows[:limit], mode="local", evidence="unjudged", cached=False
        )
        if promoted:
            result["priority"] = "project_decision"
        if online:
            try:
                async with asyncio.timeout(5):
                    await self.slots.acquire()
                try:
                    result = await self._hybrid(
                        local, spaces, query, n, limit, relation, mode
                    )
                finally:
                    self.slots.release()
            except TimeoutError:
                self.metrics["queue_timeout"] += 1
                result["reason"] = "provider_queue_timeout"
            except Unavailable:
                self.metrics["unavailable"] += 1
                result["reason"] = "provider_unavailable"
        elif mode != "local":
            result["reason"] = (
                "past_revisions_local" if revisions != "current"
                else "space_policy" if not allowed else "sensitive_query"
            )
        if epoch != self.sync.generation:
            self.metrics["index_changed"] += 1
            fresh = await asyncio.to_thread(self.store.search, spaces, query, limit, relation, revisions)
            changed = dict(result=fresh, mode="local", reason="index_changed", evidence="unjudged", cached=False)
            if prioritize(fresh, spaces):
                changed["priority"] = "project_decision"
            return changed
        if result.get("reason") not in ("provider_unavailable", "provider_queue_timeout"):
            self.cache[key] = (time.monotonic() + 300, result)
            if len(self.cache) > 128:
                self.cache.popitem(last=False)
        return result

    async def _hybrid(self, local, spaces, query, n, limit, relation, mode):
        prompt = (
            "Instruct: Given a Korean game development question, retrieve the experiment or workflow that answers it.\nQuery: "
            if spaces == ("gamestudio",)
            else "Instruct: Retrieve evidence answering the question.\nQuery: "
        )
        self.metrics["query_embeds"] += 1
        vector = (await self.provider.embed([prompt + query]))[0]
        by_space = {space: self.sync.index.top(space, vector, relation, n) for space in spaces}
        dense = [(score, (space, cid)) for space, hits in by_space.items() for score, cid in hits]
        ordered = [k for _, k in sorted(dense, reverse=True)[:n]]
        dense_top = ordered[:3]
        docs = {(d["space"], d["id"]): d for d in local}
        keys = fuse(list(docs), ordered)[:n]
        if len(spaces) > 1:
            pins, strong = pinned(by_space, spaces[0])
            keys += [k for k in pins if k not in keys]
            dense_top += strong
        missing = [k for k in keys if k not in docs]
        if missing:
            docs.update(
                zip(
                    missing,
                    await asyncio.to_thread(
                        lambda: [self.store.read(*k) for k in missing]
                    ),
                )
            )
        live = [
            d
            for d in map(docs.get, keys)
            if not d["deleted"] and (not relation or relation == d["relation"])
        ]
        lacking = await asyncio.to_thread(self.store.annotate, query, live)
        # WO-05: the judge and the caller see one representative per content.
        rows = group(rare_last(live, lacking), len(keys))
        evidence = "unjudged"
        if mode == "auto" and rows:
            self.metrics["judge_calls"] += 1
            pick = await self.provider.judge(query, rows[:8])
            if pick is None:
                # WO-15: the judge found no direct evidence among these rows. That is a signal for
                # the caller, not proof of absence; dropping the rows lost answerable questions.
                evidence = "insufficient"
            else:
                rows.insert(0, rows.pop(pick))
                evidence = "selected_first"
        out = dict(result=rows, mode=mode, evidence=evidence, cached=False)
        if prioritize(rows, spaces, dense_top):
            # The judge's pick, if any, now follows the project's decision.
            out["priority"] = "project_decision"
        out["result"] = rows[:limit]
        return out

    async def close(self):
        """Call after the sync worker stopped: cancels searches, then releases clients."""
        flights = list(self.flights.values())
        for task in flights:
            task.cancel()
        await asyncio.gather(*flights, return_exceptions=True)
        self.cache.clear()
        await self.provider.close()
        self.sync.index.db.close()
