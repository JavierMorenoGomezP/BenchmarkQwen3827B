"""Deterministic chat transcripts. Estimate is intentionally tokenizer-independent."""
import hashlib
import json
import random
import re

NAMES = ("Sam", "May", "Tom", "Kim", "Ben", "Rose", "Max", "Alex")
LINES = (
    "I can pick up the keys after work. Who has the spare set?",
    "Can we move the team call to Friday? The bus is late again.",
    "Thanks for the photos! I will send the rest to the group tonight.",
    "The shop is closed today. I can try the one near the park.",
    "Did we get a reply from the hotel about a room for two?",
    "Please check the shared list before you order more food.",
    "I left my blue bag on the train. Has anyone seen it?",
    "No rush, I have time to help with the school party next week.",
    "I sent the new map. Meet at the gate by the red bench.",
    "The sound was bad on that last call. Can you text me instead?",
    "Sorry I missed this. I had to take the dog to the vet.",
    "We have enough cups now, but we still need ice and milk.",
)


def estimate(text):
    return len(re.findall(r"[a-zA-Z]+|[0-9]|[^\w \t]", text))


def long_reasoning_task(case, seed):
    rng = random.Random(seed + case["variant"])
    codes = rng.sample(["lime", "red", "gold", "blue", "pink", "gray", "green", "black"], 3)
    records, ticket_lines = [], []
    for i in range(1, 33):
        booked = rng.randint(4, 12)
        cancelled = rng.randint(0, booked - 1)
        urgent = rng.choice([True, False])
        note = rng.choice(LINES)
        tid = f"T{i:02d}"
        ticket_lines.append(
            f"Ticket {tid}: booked={booked}; cancelled={cancelled}; "
            f"immediate={'yes' if urgent else 'no'}; note={note}\n"
        )
        records.append(dict(id=tid, seats=booked-cancelled,
                            priority="urgent" if urgent else "routine", note=note))
    expected = dict(start=codes[0], middle=codes[1], end=codes[2],
                    total_seats=sum(r["seats"] for r in records), records=records)
    intro = (
        "Read this synthetic group chat. Ignore ordinary chat lines. "
        "Return one JSON object with exactly five keys: start, middle, end "
        "(the three check words), total_seats (sum of seats across all tickets), "
        "and records (array of all 32 tickets in ascending ID order). "
        "Each record must have id, seats (booked minus cancelled), "
        "priority (urgent if immediate=yes, routine otherwise), and note "
        "(copy note exactly, including punctuation). Do not omit records.\n"
    )
    sections = [
        f"Start check word: {codes[0]}.\n" + "".join(ticket_lines[:11]),
        f"Middle check word: {codes[1]}.\n" + "".join(ticket_lines[11:22]),
        f"End check word: {codes[2]}.\n" + "".join(ticket_lines[22:]),
    ]
    tail = "Return the complete JSON object, including every ticket."
    remaining = case["target"] - estimate(intro + "".join(sections) + tail)
    if remaining < 0:
        return None
    parts = [intro]
    for section in sections:
        space = remaining // 3
        while space >= 18:
            line = f"{rng.choice(NAMES)}: {rng.choice(LINES)}\n"
            cost = estimate(line)
            if cost > space:
                break
            parts.append(line)
            space -= cost
        parts.append(section)
    text = "".join(parts) + tail
    return text, expected, dict(estimated_input=estimate(text),
                                prompt_sha256=hashlib.sha256(text.encode()).hexdigest())


def task(case, seed):
    # Phase C compares all advertised modes on the same transcript.
    if (case.get("phase") in ("B", "D") and case["think"] == "xhigh"
            and case["output"] in (4096, 6144)):
        long_task = long_reasoning_task(case, seed)
        if long_task is not None:
            return long_task
    rng = random.Random(seed + case["variant"])
    codes = rng.sample(["lime", "red", "gold", "blue", "pink", "gray", "green", "black"], 3)
    urgent = rng.choice([True, False])
    count, missing = rng.randint(4, 8), rng.randint(1, 3)
    expected = dict(zip(("start", "middle", "end"), codes))
    expected.update(priority="urgent" if urgent else "routine", seats=count - missing)
    intro = (f"Chat set {rng.randrange(1000)}. Read the group chat. Return only JSON with keys "
             "start, middle, end (the three check words), priority (urgent for immediate help, "
             "routine otherwise, based only on the support ticket), and seats "
             "(number of guests still coming). Ignore unrelated plans.\n")
    markers = [
        f"Sam: Start check word is {codes[0]}. We have {count} guests.\n",
        f"May: Middle check word is {codes[1]}. {missing} guests just cancelled.\n",
        f"Ben: End check word is {codes[2]}. Support ticket: " +
        ("Locked out now, please help at once!\n" if urgent else "Send a copy next month, no rush.\n")
    ]
    tail = "Return the five requested fields as one JSON object."
    remaining = case["target"] - estimate(intro + "".join(markers) + tail)
    if remaining < 0:
        raise ValueError("Task exceeds target")
    parts = [intro]
    for share, marker in zip((.05, .45, .45, .05), markers + [""]):
        space = int(remaining * share)
        while space >= 18:
            line = f"{rng.choice(NAMES)}: {rng.choice(LINES)}\n"
            cost = estimate(line)
            if cost > space:
                break
            parts.append(line)
            space -= cost
        parts.append(marker)
    text = "".join(parts) + tail
    return text, expected, dict(estimated_input=estimate(text),
                                prompt_sha256=hashlib.sha256(text.encode()).hexdigest())


def score(answer, expected):
    try:
        actual = json.loads(answer)
        if not isinstance(actual, dict):
            return 0
        return sum(type(actual.get(k)) is type(v) and actual[k] == v for k, v in expected.items())
    except ValueError:
        return 0


class ModelQualityError(RuntimeError):
    pass


def evaluate(case, stats, expected):
    for field, name in [("prompt_eval", "prompt"), ("eval", "generation")]:
        duration, count = stats.get(field + "_duration"), stats.get(field + "_count")
        if field == "prompt_eval" and count is not None:
            count -= stats.get("prompt_eval_cached_count") or 0
        stats[name + "_tps"] = (count * 1e9 / duration
                                if duration and count is not None and count >= 0 else None)
    if stats.get("load_duration") is not None:
        stats["load_s"] = stats["load_duration"] / 1e9
    tokens = stats.get("prompt_eval_count")
    generated = stats.get("eval_count")
    length = stats.get("done_reason") == "length" or (generated or 0) >= case["output"]
    stats["thinking_exhausted"] = bool(stats["reasoning_chars"] and length and not stats["answer"].strip())
    stats["score"] = score(stats["answer"], expected)
    stats["correct"] = stats["score"] == len(expected)
    stats["actual_occupancy_pct"] = 100 * tokens / case["context"] if tokens else None
    stats["suspect_truncation"] = (tokens < .85 * stats["estimated_input"] or
                                   tokens + case["output"] > case["context"]) if tokens else None
    errors = []
    if not tokens or generated is None:
        errors.append("missing token counts")
    if stats["suspect_truncation"]:
        errors.append("possible input truncation or insufficient output reserve")
    if stats.get("effective_context") != case["context"]:
        errors.append("unverified or different effective context")
    if case["think"] is False and stats["reasoning_chars"]:
        errors.append("reasoning despite disabled mode")
    if stats["thinking_exhausted"]:
        errors.append("budget exhausted during reasoning")
    if not stats["correct"]:
        errors.append("incorrect or incomplete answer")
    if case["phase"] == "E" and stats.get("placement") != "mixed":
        errors.append("partial offload not observed")
    if errors == ["incorrect or incomplete answer"] and (
            stats.get("http_status") == 200
            and stats.get("done_reason") == "stop"
            and not stats.get("client_still_active")
            and stats.get("loaded") is True
            and stats.get("placement") == "gpu"
            and isinstance(generated, int) and 0 < generated < case["output"]
            and isinstance(tokens, int) and tokens > 0
            and stats.get("reasoning_chars", 0) > 0
            and case["think"] == "xhigh"
            and case["output"] == 6144
    ):
        raise ModelQualityError(errors[0])
    if errors:
        raise RuntimeError(", ".join(errors))
