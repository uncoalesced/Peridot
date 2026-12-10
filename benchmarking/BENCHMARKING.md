# Aether-Route Performance Matrix (ARPM): benchmarking guide

Peridot's results depend heavily on the machine, particularly the handoff between the CPU and the GPU. The ARPM suite measures request latency, VRAM handoff time and memory stability in one standardized run, so results from different machines can be compared.

## 1. Prerequisites

The suite needs no configuration. It finds the API key by reading `PERIDOT_AUTH_TOKEN` or `API_KEY` from the environment or from the repository's `.env` file.

- Start the Peridot server (`python server.py` or the launcher) in a separate terminal.
- Activate your virtual environment.
- Install `pynvml` (shipped by the `nvidia-ml-py` package) so the suite can read GPU power and thermal data.

## 2. Running the suite

The master runner executes the benchmarks in an order that keeps the server alive for each of them, with a short cooldown between runs so thermal throttling does not skew results.

PowerShell:

```powershell
.\venv\Scripts\python.exe benchmarking/run_all_benchmarks.py
```

| Benchmark | What it measures |
|---|---|
| Inference | End-to-end request latency across workload sizes. This is not generation throughput; use `benchmark_decode_rate.py` for that. |
| VRAM handoff | Time to take the GPU back from Folding@Home when a query arrives. |
| Memory stability | Memory leaks over many consecutive queries. |
| GPU utilization | GPU usage during inference. |
| Sustained load | Performance and stability under extended continuous use. |
| Context scaling | How performance changes with context length. |
| Cold start | Time from stopped to ready for queries. |
| Model matrix | Per model in `models/`: time to first token, decode rate and peak VRAM. It runs last because it loads each model in turn. |

## 3. The readiness rating

When the suite finishes, `benchmarking/generate_report.py` produces a System Readiness Rating (1-10), based on your hardware and the telemetry from the run. It appears in:

```text
benchmarking/reports/README_PERFORMANCE_SECTION.md
```

Rough meaning of the ranges:

| Rating | Classification | Description |
|---|---|---|
| 9–10 | Elite | System handles 8B models with minimal latency and features near-instant VRAM handoff (`<600ms`). |
| 7–8 | High Performance | Capable of sustained local inference but may require specific quantization (`Q4_K_M`) to stay within VRAM limits. |
| 5–6 | Standard | Functional, but may experience bottlenecks during context scaling or high-load sustained tasks. |

## 4. Contributing results

1. Open the GitHub Discussions Configurations board and start a new discussion.
2. Paste the contents of `benchmarking/reports/README_PERFORMANCE_SECTION.md`.
3. Attach the hardware JSON from `benchmarking/results/` so others can check the raw data.
