#!/usr/bin/env bash
# 96K Q4_0 60-minute endurance; campaign number assigned by Ollabench.
# Keep the C19 safety limits: a low VRAM reserve must stop this run.
(
cd "$(dirname "${BASH_SOURCE[0]}")/../.." || exit 1
source .venv/bin/activate

set -euo pipefail

GPU=/sys/bus/pci/devices/0000:03:00.0
OUT="thermal-test/endurance60-xhigh6144-96k-occ80-q4_0-272-$(date +%Y%m%d-%H%M%S)"
fail() { echo "ERROR: $*" >&2; exit 1; }
CAP_FILE=$(find "$GPU/hwmon/" -name power1_cap -print -quit)
[ -n "$CAP_FILE" ] || fail "Dedicated GPU power control not found."
GPU_HWMON=$(dirname "$CAP_FILE")

[ ! -e "$OUT" ] || fail "Output directory already exists: $OUT. Preserve it; do not overwrite."
[ "$(cat /sys/module/amdgpu/parameters/ppfeaturemask)" = "0xfff7bfff" ] || fail "Unexpected feature mask; use normal boot without OverDrive."
[ "$(cat "$GPU_HWMON/pwm1_enable")" = "2" ] || fail "GPU fans are not automatic."
[ "$(cat "$GPU/power_dpm_force_performance_level")" = "auto" ] || fail "GPU clock management is not automatic."
[ "$(cat "$GPU_HWMON/power1_cap_min")" = "272000000" ] || fail "Unexpected minimum power limit."
[ "$(cat "$GPU_HWMON/power1_cap_default")" = "303000000" ] || fail "Unexpected factory power limit."

systemctl is-active --quiet ollama.service || fail "Ollama service is not active."
check_idle() {
    local listing
    listing=$(ollama ps) || fail "Unable to query Ollama."
    if [ -n "$(printf '%s\n' "$listing" | tail -n +2 | grep -v '^[[:space:]]*$' || true)" ]; then
        fail "An Ollama model is already loaded. Close other inference clients first."
    fi
}
check_idle

# Verify the other seven archived inputs before making any source change.
sha256sum -c <<'HASHES'
8605cf12f51f3f8be1301fbdb2cae75eb6de2560bc74ab28c15202c81a101a9a  ollabench/api.py
44f42fa973c09bf8976c6394adc0869c647482ff832bc2a5bbce6f1e2e26ba92  ollabench/cli.py
3f0269f49d34c1182a6ab47d18ba54fe34733552ccd38537475adad20df4e066  ollabench/prompts.py
1b4e2c22387ce3eda1a4796b0aac0114b042e1ce23377b5835cbc7dfd9a655ca  configs/benchmark-c19.toml
82e764b0d0333c8beda127c3c20e266503172f2a9c96697aa598d374adbf1bef  ollabench/logs.py
861ff119ca45eeccf06066a3ef0231880d4d0845512834183b59967fbf072d2e  ollabench/monitor.py
ac2bfad2a2bbcd908eac431b52a7cb48c6041196dab88836e82c86db85cfd621  tests/test_journal_clock.py
HASHES

# Apply exact, idempotent extension of the existing quality-only policy.
python - <<'PY_PATCH'
from pathlib import Path
import hashlib, ast
p = Path('ollabench/runner.py')
raw = p.read_bytes()
sha = lambda b: hashlib.sha256(b).hexdigest()
old_hash = 'ff27b4029592f4cda0cb252aacbdd58c9a12b42eba3640c17b0d491464c51ad0'
new_hash = '4a69b9909d6ec075667663241e801a7e79074afbf1d9374db24a8357b5c95945'
changes = [('            if getattr(self, "_c20_quality_policy", False) and (\n                    stats.get("placement") != "gpu" or stats.get("loaded") is not True):\n                raise RuntimeError("Campaign 20 requires verified full GPU placement")', '            if (getattr(self, "_c20_quality_policy", False) or\n                    getattr(self, "_c36_quality_policy", False)) and (\n                    stats.get("placement") != "gpu" or stats.get("loaded") is not True):\n                raise RuntimeError("Endurance quality policy requires verified full GPU placement")'), ('        self._c20_quality_policy = os.environ.get("OLLABENCH_C20_CONTINUE_QUALITY") == "1"\n', '        self._c20_quality_policy = os.environ.get("OLLABENCH_C20_CONTINUE_QUALITY") == "1"\n        self._c36_quality_policy = os.environ.get("OLLABENCH_C36_CONTINUE_QUALITY") == "1"\n'), ('                            if not (self._c20_quality_policy and case["phase"] == "D"\n                                    and case["think"] == "xhigh" and case["output"] == 6144\n                                    and case["context"] == 16384 and case["minutes"] == 10):\n                                raise', '                            if not (case["phase"] == "D" and case["think"] == "xhigh"\n                                    and case["output"] == 6144 and (\n                                        (self._c20_quality_policy and case["context"] == 16384\n                                         and case["minutes"] == 10) or\n                                        (self._c36_quality_policy and case["context"] == 98304\n                                         and case["occupancy"] == 80 and case["minutes"] == 60))):\n                                raise')]
if sha(raw) == new_hash:
    print('Campaign 36 quality policy already applied.')
elif sha(raw) == old_hash:
    text = raw.decode('utf-8')
    for old, new in changes:
        if text.count(old) != 1:
            raise SystemExit('Patch target not unique; refusing to edit.')
        text = text.replace(old, new)
    ast.parse(text)
    patched = text.encode('utf-8')
    if sha(patched) != new_hash:
        raise SystemExit('Patched runner checksum mismatch.')
    backup = Path('backups/ollabench/runner.py.before-c36')
    backup.parent.mkdir(parents=True, exist_ok=True)
    if backup.exists():
        if sha(backup.read_bytes()) != old_hash:
            raise SystemExit('Existing backup does not match expected original.')
    else:
        with backup.open('xb') as f:
            f.write(raw)
    tmp = p.with_name('runner.py.c36.tmp')
    with tmp.open('xb') as f:
        f.write(patched)
    tmp.replace(p)
    print('Applied Campaign 36 timed quality policy; backup:', backup)
else:
    raise SystemExit('Unrecognised runner.py; refusing to edit.')
PY_PATCH

# Verify all eight inputs including the patched runner.
sha256sum -c <<'HASHES'
8605cf12f51f3f8be1301fbdb2cae75eb6de2560bc74ab28c15202c81a101a9a  ollabench/api.py
44f42fa973c09bf8976c6394adc0869c647482ff832bc2a5bbce6f1e2e26ba92  ollabench/cli.py
3f0269f49d34c1182a6ab47d18ba54fe34733552ccd38537475adad20df4e066  ollabench/prompts.py
4a69b9909d6ec075667663241e801a7e79074afbf1d9374db24a8357b5c95945  ollabench/runner.py
1b4e2c22387ce3eda1a4796b0aac0114b042e1ce23377b5835cbc7dfd9a655ca  configs/benchmark-c19.toml
82e764b0d0333c8beda127c3c20e266503172f2a9c96697aa598d374adbf1bef  ollabench/logs.py
861ff119ca45eeccf06066a3ef0231880d4d0845512834183b59967fbf072d2e  ollabench/monitor.py
ac2bfad2a2bbcd908eac431b52a7cb48c6041196dab88836e82c86db85cfd621  tests/test_journal_clock.py
HASHES

# The independent watchdog runs without sudo: verify that it can read this boot's kernel journal.
python - <<'PY_CHECK'
import json, subprocess
from pathlib import Path
boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip().replace('-', '')
p = subprocess.run(['journalctl', '-b', '-k', '-n', '1', '-q', '--no-pager', '-o', 'json'],
                   capture_output=True, text=True, timeout=8)
try:
    rows = [json.loads(line) for line in p.stdout.splitlines()]
    assert p.returncode == 0 and not p.stderr.strip() and rows
    assert rows[-1]['_BOOT_ID'].replace('-', '') == boot
    assert rows[-1]['_TRANSPORT'] == 'kernel'
    assert int(rows[-1]['__MONOTONIC_TIMESTAMP']) >= 0
except (AssertionError, KeyError, ValueError):
    raise SystemExit('Cannot verify current-boot kernel journal access as the benchmark user. Do not start inference.\n' + p.stderr)
print('Current-boot kernel journal access verified (unprivileged).')
PY_CHECK

python -m pytest -q
OLLABENCH_C20_CONTINUE_QUALITY=0 OLLABENCH_C36_CONTINUE_QUALITY=1 python -m ollabench \
    --config configs/benchmark-c19.toml endurance --allow-stress --allow-large \
    --context 98304 --minutes 60 --thinking xhigh --output 6144 \
    --occupancy 80 --dry-run

# Reapply the validated runtime power cap; never modify firmware or GRUB.
CAP=$(cat "$CAP_FILE")
case "$CAP" in
    303000000|272000000) ;;
    *) fail "Unexpected current GPU cap: $CAP" ;;
esac
sudo -v
JOURNAL_SINCE=$(python -c 'import time; print(max(0, time.monotonic() - 120))')
mkdir -p thermal-test/archives diagnostics "$OUT/preflight"
if [ "$CAP" != "272000000" ]; then
    printf '%s\n' 272000000 | sudo tee "$CAP_FILE"
fi
[ "$(cat "$CAP_FILE")" = "272000000" ] || fail "272 W cap not applied."

# Explicit Q4_0 override is runtime-only and disappears on reboot.
sudo mkdir -p /run/systemd/system/ollama.service.d
sudo tee /run/systemd/system/ollama.service.d/90-benchmark-kv.conf >/dev/null <<'EOF'
[Service]
Environment="OLLAMA_KV_CACHE_TYPE=q4_0"
EOF
sudo systemctl daemon-reload
sudo systemctl restart ollama.service

# Wait for API readiness rather than assuming systemd 'active' means ready.
READY=0
for attempt in $(seq 1 30); do
    if curl -fsS --max-time 2 http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
        READY=1
        break
    fi
    sleep 1
done
[ "$READY" = 1 ] || fail "Ollama API did not become ready."
PID=$(systemctl show ollama.service -p MainPID --value)
[[ "$PID" =~ ^[1-9][0-9]*$ ]] || fail "Invalid Ollama service PID."
KV_ENV=$(sudo cat "/proc/$PID/environ" | tr '\0' '\n' | grep -E '^OLLAMA_(KV_CACHE_TYPE|FLASH_ATTENTION)=' || true)
grep -qx 'OLLAMA_KV_CACHE_TYPE=q4_0' <<< "$KV_ENV" || fail "Q4_0 not verified in the service environment."
printf '%s\n' "$KV_ENV"
check_idle

read -r -p "Current room temperature (C, e.g. 20.1): " AMBIENT
AMBIENT=${AMBIENT/,/.}
[[ "$AMBIENT" =~ ^[0-9]+([.][0-9]+)?$ ]] || fail "Enter a numeric ambient temperature."

# Refresh after interactive input; the earlier sudo ticket may have expired.
echo "Refreshing sudo authentication before idle monitoring. Enter your password if prompted."
sudo -v || fail "Cannot authenticate for the privileged preflight journal capture."

# Record experimental configuration
{
    echo "Timestamp: $(date -Is)"
    echo "Room temperature: ${AMBIENT:-unknown} C"
    echo "Chassis fans: Same as Campaign 17"
    echo "CPU fans: Unchanged"
    echo "GPU fans: Automatic"
    echo "Power limit: $(cat "$GPU_HWMON/power1_cap")"
    echo "Context: 98304"
    echo "Target input occupancy: 80%"
    echo "Thinking: xhigh"
    echo "Requested KV cache: q4_0"
    printf '%s\n' "$KV_ENV"
    echo "Feature mask: $(cat /sys/module/amdgpu/parameters/ppfeaturemask)"
    echo "Clock management: $(cat "$GPU/power_dpm_force_performance_level")"
    echo "VRAM warning/critical: 3/2 GiB (unchanged C20 profile)"
    ollama list
    echo "Output budget: 6144"
    echo "Duration: 60 minutes"
    echo "Workload: 32-ticket reasoning and extraction"
    echo "Model-quality failure policy: record and continue only qualified timed Phase D errors; all other errors stop"
    echo "Kernel: $(uname -r)"

    ollama --version
    sensors
    ollama ps

    sha256sum ollabench/{api,cli,prompts,runner,logs,monitor}.py tests/test_journal_clock.py
    sha256sum configs/benchmark-c19.toml
} | tee "$OUT/configuration.txt"

# Independent hardware monitoring
(
    while true; do
        echo "TIMESTAMP $(date -Is)"

        sensors -j

        for f in "$GPU"/{gpu_busy_percent,mem_busy_percent,mem_info_vram_used,pp_dpm_sclk,pp_dpm_mclk}; do
            if [ -r "$f" ]; then
                echo "$(basename "$f"):"
                cat "$f"
            fi
        done

        echo "GPU fan mode:"
        cat "$GPU_HWMON/pwm1_enable"

        echo "GPU power limit:"
        cat "$GPU_HWMON/power1_cap"

        sleep 1
    done
) > "$OUT/telemetry.log" 2>&1 &

MONITOR_PID=$!

trap 'kill "$MONITOR_PID" 2>/dev/null || true' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

echo "Recording 60 seconds of idle temperatures..."
sleep 60

kill -0 "$MONITOR_PID" 2>/dev/null || exit 1

# Save the actual preflight result and privileged journal entries before inference.
capture_journal() {
    local destination="$1"
    local access="${2:-privileged}"
    local -a prefix=(sudo -n)
    if [ "$access" = unprivileged ]; then
        prefix=()
    fi
    "${prefix[@]}" journalctl -b --no-pager -q -o json \
        --output-fields=MESSAGE,_SYSTEMD_UNIT,_TRANSPORT,_COMM \
        _TRANSPORT=kernel + _SYSTEMD_UNIT=ollama.service + \
        _COMM=ollama + _COMM=gnome-shell + _SYSTEMD_UNIT=systemd-oomd.service \
        > "$destination" 2> "$destination.stderr"
}

PREFLIGHT_STATUS=0
python -m ollabench --config configs/benchmark-c19.toml --out "$OUT/preflight"     preflight > "$OUT/preflight.log" 2>&1 || PREFLIGHT_STATUS=$?
cat "$OUT/preflight.log"
printf '%s\n' "$PREFLIGHT_STATUS" > "$OUT/preflight-exit-status.txt"

JOURNAL_STATUS=0
# Include all events during preparation, not just the two-minute lookback.
capture_journal "$OUT/journal-before.jsonl" || JOURNAL_STATUS=$?
if [ -s "$OUT/journal-before.jsonl.stderr" ]; then
    cat "$OUT/journal-before.jsonl.stderr" >&2
    JOURNAL_STATUS=1
fi
if [ "$JOURNAL_STATUS" = 0 ]; then
    python - "$OUT/journal-before.jsonl" "$JOURNAL_SINCE" > "$OUT/journal-blocks.json" <<'PYTHON' || JOURNAL_STATUS=$?
import json, sys
from pathlib import Path
from ollabench.logs import classify
boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip().replace("-", "")
cutoff = float(sys.argv[2])
events = []
rows = 0
with open(sys.argv[1]) as f:
    for line in f:
        item = json.loads(line)
        rows += 1
        if item["_BOOT_ID"].replace("-", "") != boot:
            raise SystemExit("Unexpected journal boot ID")
        if int(item["__MONOTONIC_TIMESTAMP"]) / 1e6 < cutoff:
            continue
        msg = str(item.get("MESSAGE", ""))
        kind = classify(msg)
        if kind in ("driver", "oom"):
            events.append({"kind": kind, "message": msg,
                           "timestamp": item.get("__REALTIME_TIMESTAMP"),
                           "source": item.get("_COMM") or item.get("_TRANSPORT")})
if not rows:
    raise SystemExit("Privileged journal returned no records")
print(json.dumps(events, indent=2))
sys.exit(1 if events else 0)
PYTHON
    cat "$OUT/journal-blocks.json"
fi

echo "BENCHMARK START: $(date -Is)" | tee "$OUT/benchmark.log"

# Do not run if either safety check blocks or journal capture fails.
if [ "$PREFLIGHT_STATUS" != 0 ] || [ "$JOURNAL_STATUS" != 0 ]; then
    echo "Stopped: preflight or privileged journal check failed. See saved logs." | tee -a "$OUT/benchmark.log"
    BENCHMARK_STATUS=1
elif OLLABENCH_C20_CONTINUE_QUALITY=0 OLLABENCH_C36_CONTINUE_QUALITY=1 python -u -m ollabench \
    --config configs/benchmark-c19.toml endurance \
    --allow-stress --allow-large \
    --context 98304 \
    --minutes 60 \
    --thinking xhigh \
    --output 6144 \
    --occupancy 80 \
    2>&1 | tee -a "$OUT/benchmark.log"; then
    BENCHMARK_STATUS=0
else
    BENCHMARK_STATUS=$?
fi

{
    echo "BENCHMARK EXIT STATUS: $BENCHMARK_STATUS"
    echo "BENCHMARK END: $(date -Is)"
    ollama ps || echo "WARNING: Ollama state unavailable after benchmark"
} | tee -a "$OUT/benchmark.log"

echo "Recording 120 seconds of post-benchmark telemetry..."
sleep 120

kill "$MONITOR_PID" 2>/dev/null || true
wait "$MONITOR_PID" 2>/dev/null || true
trap - EXIT

# Record final configuration
{
    cat "$GPU_HWMON/power1_cap"
    cat "$GPU_HWMON/pwm1_enable"
    sensors || echo "WARNING: Final sensor query failed"
    ollama ps || echo "WARNING: Final Ollama state unavailable"
} | tee "$OUT/final-configuration.txt"

# Capture events during inference and cooldown, including a failed startup.
# After a one-hour run the sudo ticket may be expired. Do not block on a
# password prompt. Retain the failed privileged attempt and try user access,
# which was verified for the current-boot kernel journal before inference.
if capture_journal "$OUT/journal-after.jsonl" &&
   [ -s "$OUT/journal-after.jsonl" ] && [ ! -s "$OUT/journal-after.jsonl.stderr" ]; then
    echo "privileged" > "$OUT/journal-after-access.txt"
else
    mv "$OUT/journal-after.jsonl" "$OUT/journal-after.privileged-attempt.jsonl"
    mv "$OUT/journal-after.jsonl.stderr" "$OUT/journal-after.privileged-attempt.stderr"
    if capture_journal "$OUT/journal-after.jsonl" unprivileged &&
       [ -s "$OUT/journal-after.jsonl" ] && [ ! -s "$OUT/journal-after.jsonl.stderr" ]; then
        echo "unprivileged; full privileged journal coverage not verified" > "$OUT/journal-after-access.txt"
        echo "NOTE: final journal captured without sudo; full privileged coverage not verified."
    else
        echo "unverified; inspect journal-after.jsonl.stderr and privileged-attempt.stderr" > "$OUT/journal-after-access.txt"
        echo "WARNING: final journal capture incomplete or failed; inspect saved logs."
    fi
fi
# Export results
CID=$(awk '/^Campaign [0-9]+$/ {print $2; exit}' "$OUT/benchmark.log")

if [ -n "$CID" ] && [ -d "results/campaign-$CID" ]; then
    if [ -e "thermal-test/archives/thermal-campaign-$CID.tar.gz" ]; then
        echo "Archive already exists. Refusing overwrite."
        exit 1
    fi
    tar -czf "thermal-test/archives/thermal-campaign-$CID.tar.gz.tmp" \
        "results/campaign-$CID/" \
        "$OUT/" \
        benchmark.toml \
        configs/benchmark-c19.toml \
        ollabench/api.py \
        ollabench/cli.py \
        ollabench/prompts.py \
        ollabench/runner.py \
        ollabench/logs.py \
        ollabench/monitor.py \
        tests/test_journal_clock.py

    tar -tzf "thermal-test/archives/thermal-campaign-$CID.tar.gz.tmp" >/dev/null
    mv "thermal-test/archives/thermal-campaign-$CID.tar.gz.tmp" "thermal-test/archives/thermal-campaign-$CID.tar.gz"

    echo "Archive created:"
    ls -lh "thermal-test/archives/thermal-campaign-$CID.tar.gz"
else
    echo "Campaign results directory not found."
    echo "Independent telemetry remains in $OUT"
    tar -czf "diagnostics/thermal-96k-q4-endurance60-diagnostic-$(date +%Y%m%d-%H%M%S).tar.gz" "$OUT/" configs/benchmark-c19.toml ollabench/logs.py
    exit 1
fi

exit "$BENCHMARK_STATUS"
)
