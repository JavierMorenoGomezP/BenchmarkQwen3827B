#!/usr/bin/env python3
# Opt-in Campaign 20 quality-failure handling. Run from benchmark project root.
from pathlib import Path
import ast
import shutil

ROOT = Path.cwd()
BACKUP = ROOT / "backups/campaign20-originals"

def replace_once(text, old, new, label):
    if text.count(old) != 1:
        raise ValueError(f"{label}: expected exactly one matching source block")
    return text.replace(old, new, 1)

def patch_prompts(text):
    text = replace_once(text, "def evaluate(case, stats, expected):",
        'class ModelQualityError(RuntimeError):\n'
        '    pass\n\n\n'
        'def evaluate(case, stats, expected):', "prompts.evaluate")
    return replace_once(text,
        '    if errors:\n        raise RuntimeError(", ".join(errors))',
        '''    if errors == ["incorrect or incomplete answer"] and (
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
        raise RuntimeError(", ".join(errors))''', "prompts.error")

def patch_runner(text):
    text = replace_once(text,
        '            evaluate(case, stats, expected)\n            self.monitor.check()',
        '''            if getattr(self, "_c20_quality_policy", False) and (
                    stats.get("placement") != "gpu" or stats.get("loaded") is not True):
                raise RuntimeError("Campaign 20 requires verified full GPU placement")
            evaluate(case, stats, expected)
            self.monitor.check()''', "runner.request")
    text = replace_once(text,
        '    def execute(self, plan, max_tests=None):\n        count = 0',
        '''    def execute(self, plan, max_tests=None):
        import os
        from .prompts import ModelQualityError
        self._c20_quality_policy = os.environ.get("OLLABENCH_C20_CONTINUE_QUALITY") == "1"
        quality_failures = 0
        count = 0''', "runner.execute")
    text = replace_once(text,
        '''                        self.request(dict(case, variant=variant,
                                          kind="changed" if variant else "repeat"), step, seq)
                        seq += 1''',
        '''                        try:
                            self.request(dict(case, variant=variant,
                                              kind="changed" if variant else "repeat"), step, seq)
                        except ModelQualityError:
                            if not (self._c20_quality_policy and case["phase"] == "D"
                                    and case["think"] == "xhigh" and case["output"] == 6144
                                    and case["context"] == 16384 and case["minutes"] == 10):
                                raise
                            # The request's finally block must have persisted the failure.
                            row = self.db.sql(
                                "SELECT state FROM requests WHERE campaign=? AND step=? AND seq=?",
                                (self.cid, step, seq)).fetchone()
                            if row is None or row["state"] != "failed":
                                raise RuntimeError("Model-quality failure was not recorded")
                            self.monitor.check()
                            quality_failures += 1
                            print(f"MODEL QUALITY FAILURE: step={step+1} seq={seq}; "
                                  "recorded as failed; continuing timed workload", flush=True)
                        seq += 1''', "runner.timed")
    return replace_once(text,
        '''            self.release()
            self.monitor.check()
        except BaseException as exc:
            state, reason = "failed", str(exc) or type(exc).__name__''',
        '''            self.release()
            self.monitor.check()
            if quality_failures:
                reason = (f"Timed workload completed with {quality_failures} "
                          "model-quality failure(s); accuracy not fully passed")
        except BaseException as exc:
            state, reason = "failed", str(exc) or type(exc).__name__''', "runner.completion")

def main():
    paths = [ROOT / "ollabench" / n for n in ("prompts.py", "runner.py")]
    originals = [p.read_text() for p in paths]
    updated = [patch_prompts(originals[0]), patch_runner(originals[1])]
    for p, source in zip(paths, updated):
        ast.parse(source, filename=str(p))
    if BACKUP.exists():
        raise SystemExit(f"{BACKUP} already exists. No files modified.")
    BACKUP.mkdir(parents=True)
    for p in paths:
        shutil.copy2(p, BACKUP / p.name)
    try:
        for p, source in zip(paths, updated):
            p.write_text(source)
    except BaseException:
        for p in paths:
            shutil.copy2(BACKUP / p.name, p)
        raise
    print("Campaign 20 patch applied. Syntax checks passed.")
    print("Backups:", BACKUP)
    print("Continuation policy is OFF unless OLLABENCH_C20_CONTINUE_QUALITY=1.")

if __name__ == "__main__":
    main()
