#!/usr/bin/env bash
# Campaign 30: reproduce C20 F16 reasoning baseline after a fresh Ubuntu boot.
(
cd "$(dirname "${BASH_SOURCE[0]}")/../.." || exit 1
source .venv/bin/activate

set -euo pipefail

GPU=/sys/bus/pci/devices/0000:03:00.0
OUT=thermal-test/endurance10-xhigh6144-c30-f16-272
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

# Confirm the exact C20 config and source are still present before changing runtime settings.
sha256sum -c <<'HASHES'
8605cf12f51f3f8be1301fbdb2cae75eb6de2560bc74ab28c15202c81a101a9a  ollabench/api.py
44f42fa973c09bf8976c6394adc0869c647482ff832bc2a5bbce6f1e2e26ba92  ollabench/cli.py
3f0269f49d34c1182a6ab47d18ba54fe34733552ccd38537475adad20df4e066  ollabench/prompts.py
e2ab5496c5c6b3c3d9a2a2ba68308fd312002e982b42cc3699028a18d8c9eb1b  ollabench/runner.py
1b4e2c22387ce3eda1a4796b0aac0114b042e1ce23377b5835cbc7dfd9a655ca  configs/benchmark-c19.toml
HASHES

python -m pytest -q
OLLABENCH_C20_CONTINUE_QUALITY=1 python -m ollabench \
    --config configs/benchmark-c19.toml endurance --allow-stress \
    --context 16384 --minutes 10 --thinking xhigh --output 6144 \
    --occupancy 50 --dry-run

# Reapply the validated runtime power cap; never modify firmware or GRUB.
CAP=$(cat "$CAP_FILE")
case "$CAP" in
    303000000|272000000) ;;
    *) fail "Unexpected current GPU cap: $CAP" ;;
esac
sudo -v
if [ "$CAP" != "272000000" ]; then
    printf '%s\n' 272000000 | sudo tee "$CAP_FILE"
fi
[ "$(cat "$CAP_FILE")" = "272000000" ] || fail "272 W cap not applied."

# Explicit F16 override is runtime-only and disappears on reboot.
sudo mkdir -p /run/systemd/system/ollama.service.d
sudo tee /run/systemd/system/ollama.service.d/90-benchmark-kv.conf >/dev/null <<'EOF'
[Service]
Environment="OLLAMA_KV_CACHE_TYPE=f16"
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
grep -qx 'OLLAMA_KV_CACHE_TYPE=f16' <<< "$KV_ENV" || fail "F16 not verified in the service environment."
printf '%s\n' "$KV_ENV"
check_idle
mkdir -p thermal-test/archives diagnostics "$OUT"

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
    echo "Requested KV cache: f16"
    printf '%s\n' "$KV_ENV"
    echo "Feature mask: $(cat /sys/module/amdgpu/parameters/ppfeaturemask)"
    echo "Clock management: $(cat "$GPU/power_dpm_force_performance_level")"
    echo "VRAM warning/critical: 3/2 GiB (unchanged C20 profile)"
    ollama list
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
    tar -czf "diagnostics/thermal-c30-diagnostic-$(date +%Y%m%d-%H%M%S).tar.gz" "$OUT/" configs/benchmark-c19.toml
    exit 1
fi

exit "$BENCHMARK_STATUS"
)
