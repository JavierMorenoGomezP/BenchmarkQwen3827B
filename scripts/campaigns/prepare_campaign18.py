#!/usr/bin/env python3
"""Prepare the opt-in Campaign 18 workload in the Ollabench project."""
from pathlib import Path
import shutil
import json

root = Path.cwd()
backup = root / "backups/campaign18-originals"
paths = {name: root / "ollabench" / name
         for name in ("api.py", "cli.py", "prompts.py")}

if backup.exists():
    raise SystemExit("Backup already exists; refusing to reapply patch.")
if not all(p.is_file() for p in paths.values()):
    raise SystemExit("Run from the BenchmarkQwen3827B project directory.")

def replace_once(text, old, new, filename):
    if text.count(old) != 1:
        raise SystemExit(f"{filename}: expected exactly one matching anchor; no changes made.")
    return text.replace(old, new, 1)

originals = {name: p.read_text(encoding="utf-8") for name, p in paths.items()}
new = dict(originals)

new["api.py"] = replace_once(
    new["api.py"], '(False, "low", "medium", "high", True)',
    '(False, "low", "medium", "high", "xhigh", True)', "api.py"
)
new["cli.py"] = replace_once(
    new["cli.py"], 'choices=["disabled", "low", "medium", "high", "enabled"]',
    'choices=["disabled", "low", "medium", "high", "xhigh", "enabled"]', "cli.py"
)
new["cli.py"] = replace_once(
    new["cli.py"], 'modes=[False, "low", "medium", "high", True]',
    'modes=[False, "low", "medium", "high", "xhigh", True]', "cli.py"
)

LONG_TASK = 'def long_reasoning_task(case, seed):\n    rng = random.Random(seed + case["variant"])\n    codes = rng.sample(["lime", "red", "gold", "blue", "pink", "gray", "green", "black"], 3)\n    records, ticket_lines = [], []\n    for i in range(1, 33):\n        booked = rng.randint(4, 12)\n        cancelled = rng.randint(0, booked - 1)\n        urgent = rng.choice([True, False])\n        note = rng.choice(LINES)\n        tid = f"T{i:02d}"\n        ticket_lines.append(\n            f"Ticket {tid}: booked={booked}; cancelled={cancelled}; "\n            f"immediate={\'yes\' if urgent else \'no\'}; note={note}\\n"\n        )\n        records.append(dict(id=tid, seats=booked-cancelled,\n                            priority="urgent" if urgent else "routine", note=note))\n    expected = dict(start=codes[0], middle=codes[1], end=codes[2],\n                    total_seats=sum(r["seats"] for r in records), records=records)\n    intro = (\n        "Read this synthetic group chat. Ignore ordinary chat lines. "\n        "Return one JSON object with exactly five keys: start, middle, end "\n        "(the three check words), total_seats (sum of seats across all tickets), "\n        "and records (array of all 32 tickets in ascending ID order). "\n        "Each record must have id, seats (booked minus cancelled), "\n        "priority (urgent if immediate=yes, routine otherwise), and note "\n        "(copy note exactly, including punctuation). Do not omit records.\\n"\n    )\n    sections = [\n        f"Start check word: {codes[0]}.\\n" + "".join(ticket_lines[:11]),\n        f"Middle check word: {codes[1]}.\\n" + "".join(ticket_lines[11:22]),\n        f"End check word: {codes[2]}.\\n" + "".join(ticket_lines[22:]),\n    ]\n    tail = "Return the complete JSON object, including every ticket."\n    remaining = case["target"] - estimate(intro + "".join(sections) + tail)\n    if remaining < 0:\n        raise ValueError("Long reasoning task exceeds target")\n    parts = [intro]\n    for section in sections:\n        space = remaining // 3\n        while space >= 18:\n            line = f"{rng.choice(NAMES)}: {rng.choice(LINES)}\\n"\n            cost = estimate(line)\n            if cost > space:\n                break\n            parts.append(line)\n            space -= cost\n        parts.append(section)\n    text = "".join(parts) + tail\n    return text, expected, dict(estimated_input=estimate(text),\n                                prompt_sha256=hashlib.sha256(text.encode()).hexdigest())\n\n\n'

new["prompts.py"] = replace_once(
    new["prompts.py"], "def task(case, seed):\n",
    LONG_TASK + 'def task(case, seed):\n'
    '    if case["think"] == "xhigh" and case["output"] == 4096:\n'
    '        return long_reasoning_task(case, seed)\n',
    "prompts.py"
)

# Validate syntax before touching files.
for name, text in new.items():
    compile(text, name, "exec")

# Check that existing disabled workloads are byte-for-byte unchanged,
# and that the new deterministic oracle retains five scored fields.
old_ns, new_ns = {}, {}
exec(compile(originals["prompts.py"], "prompts.py", "exec"), old_ns)
exec(compile(new["prompts.py"], "prompts.py", "exec"), new_ns)

for variant in (0, 1, 2, 100):
    for target in (384, 8192):
        case = dict(think=False, output=512, target=target, variant=variant)
        assert old_ns["task"](case, 7900) == new_ns["task"](case, 7900)
    case = dict(think="xhigh", output=4096, target=8192, variant=variant)
    text, expected, stats = new_ns["task"](case, 7900)
    assert len(expected) == 5 and len(expected["records"]) == 32
    assert 0.95 * case["target"] <= stats["estimated_input"] <= case["target"]
    assert new_ns["score"](json.dumps(expected), expected) == 5
    assert new_ns["task"](case, 7900) == (text, expected, stats)
    wrong = json.loads(json.dumps(expected))
    wrong["records"][0]["seats"] += 1
    assert new_ns["score"](json.dumps(wrong), expected) == 4

backup.mkdir(parents=True)
for name, p in paths.items():
    shutil.copy2(p, backup / name)

try:
    for name, p in paths.items():
        p.write_text(new[name], encoding="utf-8")
except BaseException:
    for name, p in paths.items():
        shutil.copy2(backup / name, p)
    raise

print("Campaign 18 source changes applied.")
print("Offline checks passed: syntax, original workload identity, deterministic long task and scoring.")
print("Backups:", backup)
print("Next: run the existing test suite and Campaign 18 dry run.")
