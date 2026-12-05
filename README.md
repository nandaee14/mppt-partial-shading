<div align="center">

# MPPT Under Partial Shading

**When shade splits a solar string's power curve into several peaks, how much energy does a standard tracker lose, and when is a global search worth its cost?**

[![Live demo](https://img.shields.io/badge/live%20demo-open-2a78d6)](https://nandaee14.github.io/mppt-partial-shading/)
![Python 3](https://img.shields.io/badge/python-3.9%2B-3776ab)
![Status](https://img.shields.io/badge/status-simulation%20complete-1baf7a)
![Domain](https://img.shields.io/badge/domain-power%20electronics-eb6834)

[Live demo](https://nandaee14.github.io/mppt-partial-shading/) · [Results](#results) · [Run it yourself](#run-it-yourself) · [Limitations](#limitations) · [Roadmap](#roadmap)

<br>

<a href="https://nandaee14.github.io/mppt-partial-shading/">
  <img src="assets/demo.png" alt="Interactive demo: sliders for sunlight on each module, a power-voltage curve, and a scoreboard comparing three trackers" width="860">
</a>

<sub>The interactive demo. Change the sunlight on each module and the sensor noise, and watch three trackers react.</sub>

</div>

---

## Overview

A solar panel delivers the most power at one operating voltage, the **maximum power point (MPP)**. A tracker (MPPT) finds it by nudging the voltage and watching the power. The standard method, Perturb and Observe (P&O), works well in uniform sunlight. Under partial shading the power curve gets several peaks, and P&O stays on whichever one it started near.

This project simulates that problem and tests a fix: scan the whole voltage range when the sunlight changes, then fine-tune with P&O. The hard part is deciding **when** to scan. A trigger that watches for power jumps is fooled by sensor noise, so I also test a trigger whose threshold adapts to the measured noise.

**What I found**

| Setting | Result |
|---|---|
| Plain P&O under shade | 78.3% and 67.4% efficiency in the two shaded phases (99.9% in uniform light) |
| Global scan, no noise | 97.7% overall, against 89.3% for plain P&O |
| Cost of scanning | When shade changes but there is no valley to cross, scanning scores 96.4% against 99.9% for plain P&O |
| 5% sensor noise, fixed 10% trigger | 74.6%, worse than plain P&O (87.5%), because of about 28 false scans per run |
| 5% sensor noise, noise-aware trigger | 92.8% |

Efficiency is the energy harvested divided by the energy available at the true global maximum. All figures are averages over 40 seeded random runs.

## The problem

<p align="center">
  <img src="results/pv_curves.png" alt="Power-voltage curves for four shading patterns, with one to three peaks" width="760">
</p>

Three modules are connected in series, each with a bypass diode. The same current flows through all of them and their voltages add. A module that receives less sunlight cannot carry the full current, so its bypass diode switches in and the string skips it. Each distinct sunlight level on the string adds one peak to the power curve.

P&O only trusts its last step, so it cannot cross the valley between peaks. In the plot, a tracker that starts on the right-hand hill stays there even when the left-hand hill is higher.

## How the trackers work

```mermaid
flowchart LR
    A[Read power] --> B{Reading differs from the recent average by more than the threshold?}
    B -- No --> C[Perturb and Observe step]
    C --> A
    B -- Yes --> D[Scan 25 voltages across the range]
    D --> E[Jump to the best voltage found]
    E --> A
```

| Tracker | Behaviour | Scan trigger threshold |
|---|---|---|
| Plain P&O | Steps the voltage by 0.5 V and reverses when power falls | Never scans |
| Scan, fixed trigger | P&O plus a global scan | 10% change from the average of the last 5 readings |
| Scan, noise-aware trigger | Same, with a threshold that follows the sensor noise | `max(5%, 6 × measured noise)` |

The noise-aware trigger estimates noise as the mean deviation of recent readings from their average. It waits for 10 readings before it is allowed to fire.

## Results

### Efficiency by phase, no noise (%)

| Method | Uniform | Shade 1 | Shade 2 | Dimmer | Overall |
|---|---|---|---|---|---|
| Plain P&O | 99.9 | 78.3 | 67.4 | 99.9 | 89.3 |
| Scan, fixed trigger | 99.9 | 97.0 | 96.5 | 96.4 | 97.7 |
| Scan, noise-aware trigger | 99.9 | 97.0 | 96.5 | 96.4 | 97.7 |

The experiment has four phases of 300 control steps: uniform (1000, 1000, 1000 W/m²), Shade 1 (1000, 600, 300), Shade 2 (1000, 1000, 400) and a dimmer uniform phase (800, 800, 800). Trackers start at 80% of Voc.

<p align="center">
  <img src="results/tracking.png" alt="One run with 3% sensor noise: power and voltage over time for each tracker" width="760">
</p>

### Effect of sensor noise

<p align="center">
  <img src="results/efficiency_vs_noise.png" alt="Efficiency against sensor noise for the three trackers" width="640">
</p>

The fixed trigger falls below plain P&O between 3.5% and 4% noise. At 5% noise about 700 of the 1,200 steps go to sweeping. The noise-aware trigger trails the fixed one by up to 0.2 points at 1.5% to 2.5% noise, so its advantage appears only once the noise is large enough to fool a fixed threshold. Its price is detection: at 5% noise it catches 2.0 of the 3 real changes on average.

<details>
<summary><b>Full noise table</b> (40 random runs per row)</summary>

<br>

A scan counts as a catch if it starts within 15 steps of a real shade change. Any other scan counts as false.

| Noise | Method | Efficiency (%) | Scans | False scans | Real changes caught (of 3) |
|---|---|---|---|---|---|
| 0% | Plain P&O | 89.3 | 0.0 | 0.0 | 0.0 |
| 0% | Scan, fixed trigger | 97.7 | 3.0 | 0.0 | 3.0 |
| 0% | Scan, noise-aware trigger | 97.7 | 3.0 | 0.0 | 3.0 |
| 2% | Plain P&O | 88.7 | 0.0 | 0.0 | 0.0 |
| 2% | Scan, fixed trigger | 97.0 | 3.0 | 0.1 | 2.9 |
| 2% | Scan, noise-aware trigger | 96.8 | 3.0 | 0.2 | 2.8 |
| 3% | Plain P&O | 88.3 | 0.0 | 0.0 | 0.0 |
| 3% | Scan, fixed trigger | 94.3 | 6.0 | 3.3 | 2.7 |
| 3% | Scan, noise-aware trigger | 95.6 | 2.5 | 0.1 | 2.4 |
| 5% | Plain P&O | 87.5 | 0.0 | 0.0 | 0.0 |
| 5% | Scan, fixed trigger | 74.6 | 29.6 | 28.1 | 1.5 |
| 5% | Scan, noise-aware trigger | 92.8 | 2.2 | 0.1 | 2.0 |

</details>

<details>
<summary><b>Choosing the multiplier k</b> (5% noise, 20 random runs per row)</summary>

<br>

| k | Efficiency (%) | False scans | Real changes caught (of 3) |
|---|---|---|---|
| 3 | 79.1 | 22.2 | 1.4 |
| 4 | 90.6 | 5.6 | 2.1 |
| 6 | 93.0 | 0.2 | 2.0 |
| 10 | 93.0 | 0.0 | 1.9 |
| 15 | 91.1 | 0.0 | 1.1 |

A small k sets the threshold low, so noise triggers scans. A large k sets it high, so real changes are missed. I used k = 6.

</details>

## Run it yourself

```bash
git clone https://github.com/nandaee14/mppt-partial-shading.git
cd mppt-partial-shading
pip install -r requirements.txt
python mppt_study.py              # full study, 40 random runs per setting, about a minute
python mppt_study.py --seeds 5    # quick check, numbers differ slightly
```

Runs use fixed seeds, so the default settings reproduce every number on this page. Tables are written to `results/` as CSV, next to the figures.

<details>
<summary><b>Model parameters</b></summary>

<br>

| Item | Value |
|---|---|
| Modules in string | 3, each with a bypass diode (−0.7 V) |
| Module equation | Single diode: `I = Iph − I0 (exp(V / (a·Ns·Vt)) − 1)`, `Iph` proportional to sunlight |
| Short-circuit current, Isc | 8 A at 1000 W/m² |
| Open-circuit voltage, Voc | 21.6 V per module |
| Cells per module, ideality | 36, 1.3 |
| P&O step | 0.5 V |
| Scan | 25 voltages from 5% to 98% of Voc, one control step each |
| Sensor noise | Multiplicative Gaussian on the power reading |

</details>

## Limitations

- The converter is ideal. The tracker sets the PV voltage directly, with no switching, duty cycle or converter dynamics.
- Cell temperature is fixed, series resistance is left out, and the module parameters are illustrative, not from a datasheet.
- Noise is independent Gaussian on each reading. Real sensors also have offset, delay and quantisation.
- A trigger based on power jumps can miss a shade change that barely moves power at the current operating point. In the move to the last phase, power at the old operating point fell only 14%, yet the true maximum is 324 W against the 232 W the tracker was holding.
- Three modules and four shading patterns, simulation only.

## Roadmap

- [x] Python model of a shaded series string
- [x] Plain P&O and global-scan trackers
- [x] Noise-aware scan trigger and sensitivity tests
- [x] Interactive web demo
- [ ] Fix the missed-detection weakness described above
- [ ] Rebuild the best cases in Simulink with a boost converter
- [ ] Validate one case on hardware with a small boost converter
- [ ] Neural network that predicts the best operating voltage from irradiance, temperature and previous power (planned as a follow-up project)

## Repository

```
.
├── mppt_study.py        model, trackers, experiments and figures
├── requirements.txt     Python dependencies
├── docs/
│   └── index.html       the interactive demo (a JavaScript port of the same model)
├── results/             CSV tables and PNG figures produced by the script
└── assets/
    └── demo.png         screenshot used in this README
```

The demo is a JavaScript port of the Python model. Its curves and peak counts match the Python ones, and its efficiencies agree within run-to-run noise.

## Author

**[Your name]**, third-year Electrical Engineering student, [Your university]
Contact: [your email] · GitHub: [@nandaee14](https://github.com/nandaee14)

## Acknowledgements

AI tools (Claude) were used for coding assistance and explanations.
