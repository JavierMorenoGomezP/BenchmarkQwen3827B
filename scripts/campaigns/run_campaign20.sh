#!/usr/bin/env bash
(
cd "$(dirname "${BASH_SOURCE[0]}")/../.." || exit 1
source .venv/bin/activate

set -euo pipefail

GPU=/sys/bus/pci/devices/0000:03:00.0
GPU_HWMON=$(dirname "$(find "$GPU/hwmon/" -name power1_cap -print -quit)")
OUT=thermal-test/endurance10-xhigh6144-c20-272

# Verify hardware configuration
if [ "$(cat "$GPU_HWMON/power1_cap")" != "272000000" ] ||
   [ "$(cat "$GPU_HWMON/pwm1_enable")" != "2" ]; then
    echo "Unexpected GPU configuration. Aborting."
    exit 1
fi

MODELS=$(ollama ps)

if [ -n "$(echo "$MODELS" | tail -n +2 | grep -v '^[[:space:]]*$')" ]; then
    echo "An Ollama model is already loaded. Aborting."
    exit 1
fi

if [ -e "$OUT/telemetry.log" ]; then
    echo "Previous telemetry exists. Aborting."
    exit 1
fi

mkdir -p thermal-test/archives "$OUT"

read -r -p "Current room temperature (C): " AMBIENT

# Record experimental configuration
{
    echo "Timestamp: $(date -Is)"
    echo "Room temperature: ${AMBIENT:-unknown} C"
    echo "Chassis fans: Same as Campaign 17"
    echo "CPU fans: Unchanged"
    echo "GPU fans: Automatic"
    echo "Power limit: $(cat "$GPU_HWMON/power1_cap")"
    echo "Context: 16384"
    echo "Thinking: xhigh"
    echo "Output budget: 6144"
    echo "Duration: 10 minutes"
    echo "Workload: 32-ticket reasoning and extraction"
    echo "Timed model-quality failure policy: record and continue"
    echo "Kernel: $(uname -r)"

    ollama --version
    sensors
    ollama ps

    sha256sum ollabench/{api,cli,prompts,runner}.py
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

echo "BENCHMARK START: $(date -Is)" | tee "$OUT/benchmark.log"

# Execute reasoning endurance
if OLLABENCH_C20_CONTINUE_QUALITY=1 python -u -m ollabench \
    --config configs/benchmark-c19.toml endurance \
    --allow-stress \
    --context 16384 \
    --minutes 10 \
    --thinking xhigh \
    --output 6144 \
    --occupancy 50 \
    2>&1 | tee -a "$OUT/benchmark.log"; then
    BENCHMARK_STATUS=0
else
    BENCHMARK_STATUS=$?
fi

{
    echo "BENCHMARK EXIT STATUS: $BENCHMARK_STATUS"
    echo "BENCHMARK END: $(date -Is)"
    ollama ps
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
    sensors
    ollama ps
} | tee "$OUT/final-configuration.txt"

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
        ollabench/runner.py

    tar -tzf "thermal-test/archives/thermal-campaign-$CID.tar.gz.tmp" >/dev/null
    mv "thermal-test/archives/thermal-campaign-$CID.tar.gz.tmp" "thermal-test/archives/thermal-campaign-$CID.tar.gz"

    echo "Archive created:"
    ls -lh "thermal-test/archives/thermal-campaign-$CID.tar.gz"
else
    echo "Campaign results directory not found."
    echo "Independent telemetry remains in $OUT"
    exit 1
fi

exit "$BENCHMARK_STATUS"
)
