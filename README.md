# Ollabench Local

A Linux command-line benchmark for local Ollama models on an AMD desktop. It measures load capacity, usable prompt length, answer quality, thinking effort, repeated inference and recovery after unloading. It keeps a local SQLite history and produces Markdown, CSV, JSON and SVG reports.

**A watchdog cannot prevent a kernel hang, black screen or GPU reset.** Save your work, close other inference clients and review the limits in [benchmark.toml](benchmark.toml) before starting. Start small. An unexpected exit may leave an active Ollama runner.

## Project layout

Run commands from the project root. The CLI reads `benchmark.toml` by default. To preview a different profile offline, run `python -m ollabench --config configs/benchmark-c19.toml quick --dry-run`.

| Location | Contents |
| --- | --- |
| `ollabench/`, `tests/` | Python package and automated tests |
| `configs/` | Campaign 19 and capacity profiles |
| `scripts/campaigns/` | Numbered experiment recipes and historical reproductions |
| `scripts/suites/` | Block A, Qwen, quality and xhigh runners |
| `scripts/diagnostics/`, `scripts/maintenance/` | Incident collection, reboot recovery and local Ollama setup |
| `results/` | SQLite history, preflight checks and individual campaign reports |
| `results/suites/`, `results/block-a/` | Timestamped runs, pilot data and their archives |
| `thermal-test/` | Thermal measurements and campaign bundles in `archives/` |
| `diagnostics/` | Incident reports, logs and diagnostic archives |
| `TestPlan/` | Local test notes |

The [Campaign 19 profile](configs/benchmark-c19.toml) adds a 6,144-token output budget. The [capacity profile](configs/benchmark-capacity.toml) lowers the VRAM warning and critical thresholds to 2 GiB and 1 GiB. Select it explicitly with `--config` for capacity experiments.

Use the benchmark CLI for new runs. Historical campaign recipes can require the exact source hashes, hardware settings and files from a previous campaign. Use the source snapshot from that run when replaying it. Review individual scripts before launching them. Some change system settings, patch source files or schedule a shutdown. The eight-hour Qwen runners require a fresh `--check` after a script change.

For recovery, pass the run directory including its parent folders. Run `python scripts/diagnostics/recover_qwen_reboot.py --list` to see the available large-context runs.

## Set up and preview

Use Python 3.11 or newer with SQLite JSON support and psutil. The only Python runtime dependency is declared in [pyproject.toml](pyproject.toml). An existing Python environment with psutil can run the package directly from this directory. For an isolated installation, run these commands from the project root.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python -m ollabench --help
python -m ollabench quick --dry-run
python -m ollabench full --dry-run
python -m ollabench endurance --dry-run --context 8192 --minutes 10
```

Installation may contact your Python package index. The benchmark itself makes direct HTTP connections only to a literal loopback address, defaults to `http://127.0.0.1:11434`, ignores proxies and refuses redirects, cloud names and remote model metadata. It has no pull or model substitution path. Use a trusted, local Ollama daemon with a locally installed model. The client cannot control a proxy or a modified daemon listening on loopback. No private chat data is needed.

Dry runs are offline. They list conditional controls because capabilities vary by model. The program reads `./benchmark.toml` if present and otherwise uses equivalent built-in defaults. Global options go **before** the subcommand. The installed `ollabench` entry point also works.

```bash
python -m ollabench --config benchmark.toml --model qwen3.8:27b preflight
```

Preflight performs no inference. It checks the exact local tag, model metadata, advertised thinking values, model context limit, version, current models, GPU identities, resource availability and accessible logs. Inspect the printed JSON and `results/preflight-*.json`. A nonzero exit indicates a blocker. Already loaded models block the run because an idle cached model and another client's active runner can be hard to distinguish. No existing model is unloaded by preflight.

The PCI defaults are `0000:03:00.0` for the RX 7900 XTX and `0000:0e:00.0` for the integrated Radeon. Verify the PCI vendor, device, memory totals, driver, product description and connected displays. The sampler follows the PCI device into its own hwmon directory, independent of card or hwmon enumeration. It requires AMDGPU and usable dedicated VRAM readings. Missing optional sensors and journal access reduce protection. Systemd process environment values are read from an allowlist, falling back to unit properties. Effective service defaults, cache settings and backend may be unknown. A recent backend log is evidence from the service, which may describe an earlier load. No driver, service, kernel or desktop settings are changed.

## Run manually

**The commands in this section perform real inference.** Choose one operation at a time after reviewing the preceding result. Each new run has its own campaign ID. A failure ends that campaign with no inference retry. Review the report before starting another.

```bash
python -m ollabench quick --context 4096
python -m ollabench quick
python -m ollabench full --max-tests 4
python -m ollabench resume 3
```

Replace numeric examples with the ID printed by your command. Quick uses at most the two smallest eligible contexts and the lowest occupancy, normally four calls. Full runs phases A through D in order. It excludes timed endurance, E and contexts of 98,304 tokens or more by default. A full run can take substantial time. Use `--max-tests` to pause after a small batch. An already selected D sequence runs as a unit.

| Phase | Example | What it measures |
|---|---|---|
| A | `python -m ollabench full --phase A` | Increasing capacities with a short fixed prompt, thinking disabled and fresh loads |
| B | `python -m ollabench full --phase B --context 8192` | Increasing estimated occupancy with the smallest output limit |
| C | `python -m ollabench full --phase C` | Same text, seed, temperature and budget across advertised modes. By default selects 16,384 to fit all three budgets |
| D | `python -m ollabench full --phase D --context 8192` | A qualifying B test followed by a cold load, a warm repeat and a changed prompt |
| E | `python -m ollabench full --phase E --context 32768` | Explicit GPU layer request using `gpu_layers`. Inspect the actual placement. The default 24 is a trial value, not a measured optimum |

To explicitly opt in to a large context, use for example `python -m ollabench full --phase A --context 98304 --allow-large`. Only try this after smaller sizes have proven reliable. Review the dry run first. A model's published maximum does not imply your machine can run it.

Timed endurance requires `--allow-stress`. The chosen configuration first has to pass a shorter task and a cold/repeat/changed sequence in the same campaign. If disabled thinking is supported, it also runs a short capacity probe. The timer then alternates the original prompt with new deterministic variants. No new call starts after the loop observes the deadline. The final request may finish later, subject to the per-request timeout.

```bash
python -m ollabench endurance --allow-stress --minutes 10 --context 8192 --occupancy 50 --output 512 --thinking disabled
```

Select 10, 30 or 60 minutes in the default configuration. Choose one duration per campaign. Both opt-ins are required for large timed runs. Available thinking selectors are `disabled`, `enabled`, `low`, `medium`, `high`, and `xhigh`. Enabled means literal boolean true. Named levels are sent only when listed by [Ollama's thinking discovery API](https://docs.ollama.com/capabilities/thinking). A general thinking capability flag is insufficient to identify named levels. Missing or unrecognized thinking metadata blocks inference. A model that lacks false skips A and explicitly uses its first supported baseline in the other phases. Check the printed plan.

With `xhigh` and a 4,096- or 6,144-token output budget, endurance uses a 32-ticket reasoning task when the input target can hold it. Smaller targets use the standard transcript. Phase C uses the same transcript across thinking modes.

The C20, C36 and C37 reproduction policies can continue their timed segment after a recorded answer-quality failure. They still stop on resource, placement or request failures. Any continued quality failure marks the campaign failed and gives the CLI a nonzero exit status.

## Safety and interruption

| Signal | Warning | Critical |
|---|---:|---:|
| Available system RAM | ≤ 6 GiB | ≤ 4 GiB |
| Dedicated VRAM free | ≤ 3 GiB | ≤ 2 GiB |
| RX 7900 XTX edge (`gpu_edge`) | ≥ 80 °C | ≥ 90 °C |
| RX 7900 XTX junction (`gpu_junction`) | ≥ 100 °C | ≥ 105 °C |
| RX 7900 XTX memory (`gpu_mem`) | ≥ 90 °C | ≥ 100 °C |
| Integrated Radeon edge (`igpu_edge`) | ≥ 85 °C | ≥ 95 °C |
| Memory PSI full avg10 | ≥ 5% | ≥ 20% |

The independent process samples approximately once per second from before the first load until cleanup. Additional request boundary snapshots improve coverage for short calls. Three consecutive sampler warnings on a single signal stop the run. Critical readings, missing required memory metrics, a lost or stale sampler, observed serious driver faults, OOM events and input truncation alerts stop it immediately upon detection. A serious driver or OOM event in the preceding two minutes also blocks preflight. Journal visibility depends on OS permissions and retention. Unavailable metrics are null or blank. No sampling frequency guarantees detection of a brief spike.

### AMD temperature monitoring

Each GPU is identified by its configured PCI address. The sampler reads the [AMDGPU hwmon channels](https://docs.kernel.org/gpu/amdgpu/thermal.html) by `temp*_label`, matching each input and critical limit by channel within that device. Channel order can change. A junction reading of 91 °C is below warning, while an edge reading of 91 °C on the same dedicated GPU stops the campaign immediately. Warnings and cancellations identify the GPU, PCI address, sensor, reading and effective threshold. Each sensor has its own consecutive-warning counter. Boundary snapshots check critical limits without adding to a warning streak.

Use the table's prefixes with `_warn_c` and `_critical_c` in [benchmark.toml](benchmark.toml). Replace the old global `gpu_warn_c` and `gpu_critical_c` keys in custom TOML files. The warning must be lower than the critical threshold. The lowest positive hardware critical limit observed during preflight or the run caps the configured critical threshold for that sensor. If this leaves the warning at or above the cap, the effective warning moves 1 °C below it. A missing hardware limit leaves the last cap in place. If no hardware limit has been reported, the configured threshold applies.

A suspended idle GPU may return `EBUSY` (errno 16). Missing readings then stay blank and do not count as thermal failures. A positive GPU busy reading makes that GPU's sensors required even if its power state says suspended. During inference, the dedicated GPU's three sensors are required when awake or when GPU or mixed placement was last observed. A suspended device may take time to wake during model loading. The integrated edge sensor is also required during inference if its utilization is unknown and it is not suspended. Missing readings on an awake, idle GPU are flagged for review.

For each required sensor, `thermal_missing_samples` consecutive misses (default 3 periodic samples) trigger cancellation and the usual unload verification. A valid reading or an idle interval resets that missing-reading counter. Missing labels, ambiguous labels, invalid values and read errors leave the temperature unavailable. No temperature is inferred from a different channel. Fan RPM and hardware limit availability do not gate inference. The application only reads sysfs and never changes runtime power management, fan curves or thermal limits.

Requests are sequential. A per-user lock prevents overlapping runs of this tool. Other Ollama clients are outside that lock, particularly clients sharing the same model. Keep them idle. Default request timeout is 300 seconds. A failed HTTP request, incomplete stream, context mismatch, unsafe count, bad answer, or unverified unload ends the run. A wrong answer fails the quality check and does not by itself prove a hardware fault.

Use Ctrl+C once to stop. The runner tries to shut down the inference socket, sends a zero keep-alive unload for its own model and requires acknowledgement plus two empty model-list observations separated by the release interval. These observations provide evidence of unloading. A disconnect alone proves nothing about server-side execution. The tool never reboots the machine, kills unrelated processes or restarts services.

If cleanup is unverified or the program crashed, avoid new requests. Check the machine locally.

```bash
ollama ps
journalctl -u ollama.service -b -n 100 --no-pager
journalctl -k -b -n 200 --no-pager
```

If your benchmark model is still running and no other user needs it, use `ollama stop qwen3.8:27b` with the actual tag. Recheck `ollama ps`, system memory and GPU activity. If Ollama is unresponsive or memory does not settle, stop testing and investigate the service and kernel logs. After an unexpected restart, inspect the previous boot before any new run.

```bash
python -m ollabench crashes
python -m ollabench report 3
```

The SQLite database defaults to `results/bench.sqlite` with WAL and full synchronization. Each request is committed as started before inference. Samples, log records, completed results and release checks commit independently. Keep the database and any adjacent WAL files together. The next preflight, benchmark, resume or crashes command with the lock marks abandoned campaigns and unfinished requests as interrupted. A changed boot ID triggers capture of matching logs from the preceding boot, subject to availability and a 20,000-record scan limit. Run `crashes` promptly. Read-only reporting does not perform recovery.

Only cleanly paused campaigns resume. Supply the same configuration, model and Ollama version, plus any required opt-ins. Completed steps are skipped. Resuming a completed campaign regenerates its report without inference. Failed and interrupted campaigns stay closed. A new campaign requires an explicit command. Use `--db PATH` and `--out DIRECTORY` before the subcommand to change storage.

## Interpret results

Open `results/campaign-ID/report.md` alongside its SVG graphs. Each report covers a **single campaign**. It distinguishes successful load capacity from contexts that also passed an actual task. Limits and recommendations are conditional on the tested samples. A ten-minute pass provides no evidence of an hour's reliability. An absent recommendation means evidence is insufficient.

- `metadata.json` includes the plan, skips, configuration, local model metadata, hardware and preflight readings. Review local artifacts before sharing them. Service logs and model templates can contain sensitive text.
- `requests.csv` and `requests.json` record settings, prompt hash, expected and actual answers, token counts, sampled peaks and streaming timings. First reasoning and answer times are seconds to the first nonempty chunk of each type. Trace and answer lengths are characters. The reasoning text itself is discarded. [Ollama chat metrics](https://docs.ollama.com/api/chat) provide combined generation counts and durations in nanoseconds. Prompt throughput subtracts explicitly reported cache hits. When cache counts are absent, rates may include reuse.
- `samples.csv` contains Unix timestamps in seconds, memory in bytes, temperatures in °C, power in watts, CPU and GPU utilization in percent and memory pressure data. Service memory uses cgroup v2. Service lifetime peak and sampled per-request peak are separate.
- `temperature.svg` and `fans.svg` show readings over time with gaps for missing samples. The Markdown report lists sensor peaks, hardware and effective limits, required-reading coverage, fan RPM ranges and observed runtime states. In `samples.csv` each sensor prefix has `_c`, `_status`, `_hw_critical_c`, `_warn_c` and `_critical_c` fields. The `gpu` and `igpu` prefixes carry `_pci`, `_runtime_status`, `_fan_rpm` and `_thermal_required`. Request exports include individual peaks such as `peak_gpu_junction_c`.
- `events.json` contains matched kernel, GNOME and Ollama messages. `releases.json` records before-load and after-unload snapshots and verification. Positive deltas can reflect cache retention, other desktop activity or delayed release. Look for repeated growth across comparable requests. Driver errors near healthy sampled headroom merit investigation even when the sampler did not see exhaustion.
- [Running model metadata](https://docs.ollama.com/api/ps) gives effective context and model byte accounting. Equal positive total and VRAM byte counts indicate reported GPU residency. A positive smaller VRAM count indicates partial offload. GTT is tracked independently and cannot identify the quantity of CPU-resident weights.

### Junction-to-edge cooling diagnostic

The dedicated GPU's `gpu_junction_warn_c` defaults to 100 °C. Its critical stop remains 105 °C. The cooling diagnostic is independent of these limits and never cancels a request.

`gpu_junction_edge_delta_c` in `samples.csv` is junction minus edge in the same sample. Missing pairs stay blank. The request exports include `peak_gpu_junction_edge_delta_c`. The report shows a time series in `junction-edge.svg`, the maximum across all valid pairs, and the highest difference maintained across three consecutive periodic readings (the largest three-reading minimum).

Three consecutive periodic differences **strictly above 30 °C** trigger a cooling investigation advisory. The report lists each episode's sample count, elapsed time between first and last readings, and minimum, median and maximum differences. Boundary snapshots contribute to the maximum only. Missing periodic readings and gaps over twice the configured sampling interval break a streak. A brief spike alone does not establish a cooling problem.

### Historical results

Thermal fields live in the existing SQLite JSON records. No schema change or backfill is required. Earlier campaigns retain their original thresholds and outcomes. Reports compute differences from historical paired readings when available. Historical `temp_c` and `igpu_temp_c` maxima alone cannot identify the sensor or the difference. To regenerate an old report separately while keeping its original files, use `python -m ollabench --out results/review report 8`.

### Prompt methodology

The synthetic group chat contains early, middle and late markers, an urgent/routine ticket and a guest count requiring information from different parts of the chat. Each correct JSON field scores one point. All five are required. This is a controlled retrieval and classification test with simple arithmetic. It does not establish general reasoning quality. A token budget is a ceiling, so the model may answer well before it.

`target` is the requested input size, `estimated_input` counts word, digit and punctuation units, and `prompt_eval_count` is the server measurement including template effects. The planner reserves the selected output budget and 128 template tokens, skips impossible cases and fits whole messages below the target. For example, 90% at 4,096 cannot fit 512 output tokens. Tokenization varies. Increase `template_tokens` for larger templates. Without an exact local tokenizer, pre-request fit is an estimate. Counts below 85% of the estimate or too large to preserve the output reserve trigger a suspected truncation failure. Check the actual occupancy, score and logs together. Output exhaustion during thinking with an empty final answer is recorded separately.

## Test and maintain

```bash
python3 -m unittest -v
```

The suite needs permission to open ephemeral loopback sockets. It uses synthetic hardware readings, a temporary SQLite database, an independent sampler and a fake HTTP server. Timed workload tests use a simulated clock. No installed model, physical GPU workload or running Ollama instance is used.

The package separates configuration and CLI (`config`, `cli`), discovery and streaming (`api`), test selection and scoring (`plan`, `prompts`), orchestration (`runner`), sampling and safety (`hardware`, `monitor`, `logs`, `safety`), persistence (`store`) and exports (`report`).
