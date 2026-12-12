# Split Second

Test four futures of the same traffic jam at once. Split Second forks a running SUMO junction on Archil and measures how four traffic-light plans change the Boxing Day queues.

![An Archil recording of one queue splitting into four traffic plans](demo/archil-demo.gif)

## Try the recording

The included JSON files are captures from real Archil runs. Export an interactive replay and open it in Safari or Chrome. No API key or network connection is needed for playback.

```sh
python3.12 split_second.py offline \
  --recording demo/archil-15.json \
  --recording demo/archil-35.json
open runs/Split-Second.html
```

Click **Try 4 plans** at 35%, then move the slider to 15% and run it again. The recommended plan changes from longer side-road green to a shorter cycle. The replay timeline lets you pause and inspect how the queues change.

## Run live on Archil

Use Python 3.12. On a Mac, run these commands from the checkout.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-archil.txt
cp -n .env.example .env
```

Set `ARCHIL_API_KEY` in the local `.env` file. Set `ARCHIL_REGION` to the key's region if it differs from the default `aws-us-east-1`.

```sh
python split_second.py proof
python split_second.py serve --live
```

The proof command records the baseline and one fork in `runs/proof.json`. Open [localhost:8060](http://localhost:8060) for the full four-fork run. **Save JSON** exports a live run and **Import replay** plays it back. The server creates temporary sandboxes and cleans them up after comparisons.

## Why Archil

SUMO runs in-process through libsumo inside a Firecracker microVM. The signal controller and queue-based plan selector share that process. The worker and its dependencies stay on the root filesystem. When the source pauses during the traffic surge, Archil can fork the VM’s memory and disk together. Four separate workers continue from the same state.

Each fork receives its own public HTTPS endpoint. The orchestrator reconnects to each worker with a per-run token, checks the simulation clock and state, and applies exactly one signal plan. The four workers advance independently in parallel. The badge measures the wall time from pause through fork startup. Position, remaining-arrival, and process-memory hashes appear under **Snapshot evidence**.

```mermaid
flowchart TB
  U["Dashboard"] <-->|"Run events and frames"| O["Python orchestrator"]
  O -->|"Warm up and pause"| S["Archil source VM · libsumo and controller"]
  S -->|"Fork preserved memory and root disk"| F["Four Archil VMs"]
  F -->|"Independent signal plans and metrics"| O
  O --> R["Replay JSON"]
```

[Archil persistent sandbox docs](https://docs.archil.com/compute/sandboxes/introduction) · [Fork API](https://docs.archil.com/api-reference/sandboxes/fork-sandbox)

## Measured on Archil

These runs started from matched positions, clocks and future arrivals across all branches. Traffic settings use the same seeded demand generator and a different side-road arrival rate.

| Side-road traffic | Plan | Avg. stopped per car | Longest side-road wait | Cars cleared |
|---|---|---:|---:|---:|
| 15% | A · Normal lights | 35.4 s | 120 s | 126 |
| 15% | C · Shorter cycle | **32.4 s** | **113 s** | **128** |
| 35% | A · Normal lights | 60.5 s | 264 s | 125 |
| 35% | D · Longer side green | **52.7 s** | **99 s** | **135** |

At 35%, four sandboxes matched on 55 visible cars and fork startup took **8,889 ms** in the included capture. At 15%, four sandboxes matched on 42 cars and fork startup took **8,382 ms**. The two-plan proof reproduced the 35% wait results with the source as A and one live fork as D.

Metrics cover the five minutes after the split. Waiting to enter a backed-up lane counts toward stopped time. The longest side-road wait is the largest cumulative stopped time of any side-road driver. A car is cleared when it leaves the modelled junction. The agent reads the queue to tune plan D, then ranks the outcomes by lowest average stopped time, lowest side-road wait, and most cars cleared. The verdict needs no LLM key.

## Demo in 90 seconds

- **0–15 s** — Show the Boxing Day queue. Click **Try 4 plans** and show the identical starting positions.
- **15–45 s** — Show the live fork badge, moving cars and counters. Read the winning plan’s trade-off.
- **45–75 s** — Lower side-road traffic to 15% and show why the shorter cycle wins. Use the included Archil recordings for a zero-compute take.
- **75–90 s** — Open **Snapshot evidence** and show the matched positions, future arrivals and process memory.
