import json


def read_part(row, offset, length):
    total = len(row["fact"])
    if not 0 <= offset < total or not 1 <= length <= 12000:
        raise ValueError(f"Use offset 0..{total - 1}, length 1..12000 characters")
    end = min(total, offset + length)
    if offset == 0 and end == total:
        return row
    more = end if end < total else None
    hint = (
        f"Call the read tool with the same space, id, version={row['revision']}, offset={end}."
        if more
        else "End of this revision."
    )
    return dict(
        row,
        fact=row["fact"][offset:end],
        offset=offset,
        total_chars=total,
        next_offset=more,
        truncated=True,
        instruction=hint + " Never replace the full fact with a fragment.",
    )


def size(item):
    return len(json.dumps(item, ensure_ascii=False).encode())


def page(rows, offset, budget):
    if offset and offset >= len(rows):
        raise ValueError("Results changed or offset out of range. Restart at offset=0.")
    out = []
    used = 640
    partial = False
    for row in rows[offset:]:
        item = row.copy()
        clipped = []
        # WO-14: with an excerpt at the evidence, the start of the body only needs to orient.
        for key, cap in [
            ("subject", 128),
            ("target", 128),
            ("source", 180),
            ("fact", 200 if "excerpt" in item else 540),
        ]:
            if len(item[key]) > cap:
                clipped.append(key)
                item[key] = item[key][:cap] + "…"
        if clipped:
            item.update(shortened=clipped, fact_chars=len(row["fact"]))
        if not out and size(item) + used > budget:
            for key in ("fact", "source", "subject", "target"):
                item[key] = row[key][:40] + "…" if len(row[key]) > 40 else row[key]
            item["shortened"] = [
                k for k in ("fact", "source", "subject", "target") if item[k] != row[k]
            ]
            item["fact_chars"] = len(row["fact"])
        length = size(item) + 2
        if used + length > budget:
            break
        used += length
        out.append(item)
        partial |= bool(item.get("shortened"))
    if rows and not out:
        raise ValueError("Increase budget to 12000 bytes")
    end = offset + len(out)
    next_offset = end if end < len(rows) else None
    hint = []
    if next_offset is not None:
        hint.append(
            f"Repeat the search tool call with identical arguments except offset={end}; or narrow query/relation."
        )
    if partial:
        hint.append(
            "For shortened records call the read tool (space,id,version=revision,offset=0) and follow next_offset. Do not infer omitted text or update from a preview."
        )
    return dict(
        result=out,
        offset=offset,
        total=len(rows),
        next_offset=next_offset,
        truncated=partial or next_offset is not None,
        instruction=" ".join(hint),
    )
