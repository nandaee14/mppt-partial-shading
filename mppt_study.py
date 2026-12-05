"""
mppt_study.py - MPPT under partial shading: model, trackers, experiments, figures
================================================================================

Question
    When shade splits a solar string's P-V curve into several peaks, how much
    energy does a standard tracker (Perturb & Observe) lose, and when does it
    pay to search for the global peak? Does a trigger that adapts to sensor
    noise beat a fixed one?

What this script does
    1. Models a string of 3 PV modules in series, each with a bypass diode
       (single-diode model, no series resistance, ideal converter).
    2. Simulates three trackers on a four-phase shading experiment:
         "none"     plain Perturb & Observe (P&O)
         "fixed"    P&O + global scan, triggered when power jumps by more than 10%
         "adaptive" P&O + global scan, trigger threshold follows measured noise
    3. Adds multiplicative Gaussian sensor noise to the power readings.
    4. Writes tables (CSV) and figures (PNG) to the results folder.

Run
    python mppt_study.py              # full study, 40 random runs per setting (about a minute)
    python mppt_study.py --seeds 5    # quick check with fewer runs (numbers will differ slightly)
    python mppt_study.py --out my_results

Everything is deterministic: runs use fixed seeds, so the published numbers
reproduce exactly with the default settings.
"""

import argparse
import csv
import os
from collections import deque
from functools import lru_cache

import numpy as np
import matplotlib

matplotlib.use("Agg")  # draw to files, no window needed
import matplotlib.pyplot as plt

# --------------------------------------------------------------------------
# 1. PV MODEL
# --------------------------------------------------------------------------
# Illustrative 36-cell module (not from a specific datasheet).
ISC = 8.0          # short-circuit current at 1000 W/m^2 [A]
VOC = 21.6         # open-circuit voltage of one module [V]
N_CELLS = 36       # cells in series per module
IDEALITY = 1.3     # diode ideality factor
VT = 0.02585       # thermal voltage at 25 C [V]
V_BYPASS = 0.7     # forward drop of the bypass diode [V]

A = IDEALITY * N_CELLS * VT                 # combined constant a*Ns*Vt [V]
I0 = ISC / (np.exp(VOC / A) - 1.0)          # chosen so the module reaches VOC at I = 0


def module_voltage(i, g):
    """Voltage of one module (with bypass diode) carrying current i at irradiance g.

    Single-diode model without series resistance:
        I = Iph - I0 * (exp(V / A) - 1)   =>   V = A * ln((Iph - I + I0) / I0)
    If i exceeds what the module can make (Iph), the bypass diode conducts
    and the module sits at about -0.7 V.
    """
    iph = ISC * g / 1000.0
    v = A * np.log(np.maximum(iph - i + I0, 1e-30) / I0)
    return np.maximum(v, -V_BYPASS)


def string_curve(g_list):
    """I-V and P-V curve of modules in series: same current, voltages add."""
    i_max = ISC * max(g_list) / 1000.0
    # Current points crowd towards the knee, where voltage collapses sharply.
    i = (i_max * (1 - np.logspace(-12, 0, 20000)))[::-1]
    v = sum(module_voltage(i, g) for g in g_list)
    return v, i, v * i


@lru_cache(maxsize=None)
def make_pv(g_tuple):
    """Return (current(v), Voc, true Pmax, voltage of Pmax) for a shading pattern."""
    v, i, _ = string_curve(list(g_tuple))
    ok = v >= 0
    vs, is_ = v[ok], i[ok]
    order = np.argsort(vs)
    vs, is_ = vs[order], is_[order]
    p = vs * is_
    k = p.argmax()
    return (lambda volt: np.interp(volt, vs, is_)), vs.max(), p[k], vs[k]


def count_peaks(g_list):
    """Number of local maxima of the P-V curve."""
    cur, voc, _, _ = make_pv(tuple(g_list))
    vv = np.linspace(0.5, voc, 800)
    pp = vv * cur(vv)
    d = np.diff(pp)
    return int(np.sum((d[:-1] > 0) & (d[1:] <= 0)))


# --------------------------------------------------------------------------
# 2. TRACKERS AND SIMULATION
# --------------------------------------------------------------------------
PHASES = [
    ("Uniform", [1000, 1000, 1000]),
    ("Shade 1", [1000, 600, 300]),
    ("Shade 2", [1000, 1000, 400]),
    ("Dimmer", [800, 800, 800]),
]
STEPS_PER_PHASE = 300


def simulate(phases=PHASES, mode="adaptive", noise=0.0, step=0.5, fixed_trigger=0.10,
             k=6.0, floor=0.05, warmup=10, scan_points=25, seed=0):
    """Run one tracker through all phases.

    mode  "none"      plain P&O, never scans
          "fixed"     scan when a reading differs from the recent average by > fixed_trigger
          "adaptive"  scan when it differs by more than max(floor, k * measured noise)
    noise  relative standard deviation of the power sensor (0.05 = 5%)

    Returns a dict with true power, best possible power, voltage, phase index,
    and scan counts. "Caught" = a scan starting within 15 steps of a real shade
    change; any other scan is counted as false.
    """
    rng = np.random.default_rng(seed)
    v = None
    direction = +1
    p_prev = None
    scanning = False
    queue, samples = [], []
    recent_p = deque(maxlen=5)     # last 5 readings: their average is the reference
    dev = deque(maxlen=20)         # recent relative deviations: our noise estimate
    n_scans = false_scans = detected = 0
    log = {"p": [], "pmax": [], "v": [], "phase": []}

    for kk, (_, g) in enumerate(phases):
        cur, voc, pmax, _ = make_pv(tuple(g))
        if v is None:
            v = 0.8 * voc          # common starting point: 80% of Voc
        v = min(v, voc)
        found_this_phase = False
        for t in range(STEPS_PER_PHASE):
            p_true = v * float(cur(v))
            p = p_true * (1 + noise * rng.standard_normal())   # what the sensor reports
            log["p"].append(p_true)
            log["pmax"].append(pmax)
            log["v"].append(v)
            log["phase"].append(kk)

            if scanning:
                samples.append((v, p))
                if queue:
                    v = queue.pop(0)
                else:
                    v = max(samples, key=lambda s: s[1])[0]   # jump to the best voltage found
                    scanning = False
                    p_prev = None
                    direction = +1
                    recent_p.clear()
                continue

            fire = False
            if len(recent_p) >= 3:
                ref = np.mean(recent_p)
                change = abs(p - ref) / ref
                if mode == "fixed":
                    thr, ready = fixed_trigger, True
                else:
                    noise_level = np.mean(dev) if len(dev) else 0.0
                    thr = max(floor, k * noise_level)          # threshold follows the noise
                    ready = len(dev) >= warmup                 # wait until noise is measured
                fire = (mode != "none") and ready and change > thr
                if not fire:
                    dev.append(change)
            if fire:
                n_scans += 1
                if kk > 0 and t <= 15 and not found_this_phase:
                    detected += 1
                    found_this_phase = True
                else:
                    false_scans += 1
                scanning = True
                samples = []
                grid = list(np.linspace(0.05 * voc, 0.98 * voc, scan_points))
                v = float(grid[0])
                queue = [float(x) for x in grid[1:]]
                continue
            recent_p.append(p)

            # Perturb & Observe: reverse direction when measured power falls
            if p_prev is not None and p < p_prev:
                direction = -direction
            p_prev = p
            v = float(np.clip(v + direction * step, 1.0, voc))

    out = {key: np.array(val) for key, val in log.items()}
    out.update(n_scans=n_scans, false_scans=false_scans, detected=detected)
    return out


def efficiency(res, phase=None):
    """Tracking efficiency [%] = energy harvested / energy available at the global maximum."""
    m = np.ones_like(res["p"], bool) if phase is None else (res["phase"] == phase)
    return 100.0 * res["p"][m].sum() / res["pmax"][m].sum()


def average_runs(mode, noise, n_seeds, **kw):
    runs = [simulate(mode=mode, noise=noise, seed=s, **kw) for s in range(n_seeds)]
    return {
        "eff": float(np.mean([efficiency(r) for r in runs])),
        "scans": float(np.mean([r["n_scans"] for r in runs])),
        "false": float(np.mean([r["false_scans"] for r in runs])),
        "caught": float(np.mean([r["detected"] for r in runs])),
        "eff_std": float(np.std([efficiency(r) for r in runs])),
        "runs": runs,
    }


# --------------------------------------------------------------------------
# 3. EXPERIMENTS
# --------------------------------------------------------------------------
MODE_NAMES = {"none": "Plain P&O", "fixed": "Scan, fixed trigger", "adaptive": "Scan, noise-aware trigger"}


def table_per_phase(n_seeds):
    rows = []
    for mode in ("none", "fixed", "adaptive"):
        runs = [simulate(mode=mode, noise=0.0, seed=s) for s in range(n_seeds)]
        per = [np.mean([efficiency(r, k) for r in runs]) for k in range(len(PHASES))]
        rows.append([MODE_NAMES[mode]] + [f"{x:.1f}" for x in per] + [f"{np.mean([efficiency(r) for r in runs]):.1f}"])
    return ["Method"] + [p[0] for p in PHASES] + ["Overall"], rows


def table_noise(n_seeds, noises=(0.0, 0.02, 0.03, 0.05)):
    header = ["Noise %", "Method", "Efficiency %", "Scans", "False scans", "Real changes caught (of 3)"]
    rows = []
    for noise in noises:
        for mode in ("none", "fixed", "adaptive"):
            a = average_runs(mode, noise, n_seeds)
            rows.append([f"{noise * 100:.0f}", MODE_NAMES[mode], f"{a['eff']:.1f}",
                         f"{a['scans']:.1f}", f"{a['false']:.1f}", f"{a['caught']:.1f}"])
    return header, rows


def table_k_sweep(n_seeds, noise=0.05, ks=(3, 4, 6, 10, 15)):
    header = ["k", "Efficiency %", "False scans", "Real changes caught (of 3)"]
    rows = []
    for k in ks:
        a = average_runs("adaptive", noise, n_seeds, k=float(k))
        rows.append([str(k), f"{a['eff']:.1f}", f"{a['false']:.1f}", f"{a['caught']:.1f}"])
    return header, rows


def curve_efficiency_vs_noise(n_seeds, noises):
    data = {m: [] for m in ("none", "fixed", "adaptive")}
    for noise in noises:
        for mode in data:
            data[mode].append(average_runs(mode, noise, n_seeds)["eff"])
    return data


def write_csv(path, header, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def print_table(title, header, rows):
    print("\n" + title)
    widths = [max(len(str(x)) for x in col) for col in zip(header, *rows)]
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    print(fmt.format(*header))
    for r in rows:
        print(fmt.format(*r))


# --------------------------------------------------------------------------
# 4. FIGURES
# --------------------------------------------------------------------------
SURFACE, INK, INK2, MUTED, GRID, AXIS = "#fcfcfb", "#0b0b0b", "#52514e", "#898781", "#e1e0d9", "#c3c2b7"
SERIES = {"none": "#2a78d6", "fixed": "#eb6834", "adaptive": "#1baf7a"}
DASH = {"none": "-", "fixed": (0, (6, 3)), "adaptive": (0, (1, 2))}
MARK = {"none": "o", "fixed": "s", "adaptive": "^"}


def style_axes(ax):
    ax.set_facecolor(SURFACE)
    ax.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(AXIS)
    ax.tick_params(colors=INK2)
    ax.xaxis.label.set_color(INK2)
    ax.yaxis.label.set_color(INK2)
    ax.title.set_color(INK)


def fig_pv_curves(path):
    fig, ax = plt.subplots(figsize=(8, 4.6), facecolor=SURFACE)
    colors = [MUTED, "#2a78d6", "#eb6834", "#1baf7a"]
    for (name, g), c in zip(PHASES, colors):
        v, i, p = string_curve(g)
        ok = v >= 0
        _, _, pmax, vmpp = make_pv(tuple(g))
        n = count_peaks(g)
        ax.plot(v[ok], p[ok], color=c, linewidth=2,
                label=f"{name} {g}  ({n} peak{'s' if n != 1 else ''})")
        ax.plot(vmpp, pmax, "D", color=c, markersize=8, markeredgecolor=SURFACE, markeredgewidth=2)
    ax.set_xlabel("String voltage [V]")
    ax.set_ylabel("Power [W]")
    ax.set_title("P-V curves for each shading pattern (diamond = global maximum)", loc="left", fontsize=11)
    ax.set_xlim(left=0)
    ax.set_ylim(bottom=0)
    ax.legend(frameon=False, fontsize=8.5, labelcolor=INK2,
              title="Phase, irradiance per module [W/m$^2$], (peaks)", title_fontsize=8.5)
    style_axes(ax)
    fig.tight_layout()
    fig.savefig(path, dpi=160, facecolor=SURFACE)
    plt.close(fig)


def fig_tracking(path, noise=0.03, seed=0):
    fig, ax = plt.subplots(figsize=(9, 4.4), facecolor=SURFACE)
    res = {m: simulate(mode=m, noise=noise, seed=seed) for m in ("none", "fixed", "adaptive")}
    ax.plot(res["none"]["pmax"], color=MUTED, linewidth=1.5, label="Best possible")
    for m, r in res.items():
        ax.plot(r["p"], color=SERIES[m], linewidth=2, linestyle=DASH[m],
                label=f"{MODE_NAMES[m]}  ({efficiency(r):.1f}%)")
    for k, (name, g) in enumerate(PHASES):
        x0 = k * STEPS_PER_PHASE
        if k:
            ax.axvline(x0, color=AXIS, linewidth=1)
        ax.text(x0 + 6, 1.02, f"{name}\n{g}", transform=ax.get_xaxis_transform(), fontsize=7.5, color=INK2, va="bottom")
    ax.set_xlabel("Control step")
    ax.set_ylabel("True power harvested [W]")
    ax.set_title(f"Tracking through changing shade, {noise * 100:.0f}% sensor noise (one run)", loc="left", fontsize=11, pad=34)
    ax.set_xlim(0, len(PHASES) * STEPS_PER_PHASE)
    ax.set_ylim(bottom=0)
    # legend below the plot so it never covers the traces
    ax.legend(frameon=False, fontsize=8.5, labelcolor=INK2, loc="upper left",
              bbox_to_anchor=(0.0, -0.16), ncol=2, title="Tracker (efficiency over the run)",
              title_fontsize=8.5)
    style_axes(ax)
    fig.tight_layout()
    fig.savefig(path, dpi=160, facecolor=SURFACE, bbox_inches="tight")
    plt.close(fig)


def fig_efficiency_vs_noise(path, noises, data, n_seeds):
    fig, ax = plt.subplots(figsize=(8, 4.4), facecolor=SURFACE)
    x = [n * 100 for n in noises]
    for m in ("none", "fixed", "adaptive"):
        ax.plot(x, data[m], color=SERIES[m], linewidth=2, linestyle=DASH[m], marker=MARK[m],
                markersize=6, markeredgecolor=SURFACE, markeredgewidth=1.5, label=MODE_NAMES[m])
    ax.set_xlabel("Sensor noise [% of reading]")
    ax.set_ylabel("Tracking efficiency [%]")
    ax.set_title(f"Efficiency against sensor noise (mean of {n_seeds} runs)", loc="left", fontsize=11)
    ax.set_ylim(60, 100)
    ax.legend(frameon=False, fontsize=9, labelcolor=INK2, loc="lower left")
    style_axes(ax)
    fig.tight_layout()
    fig.savefig(path, dpi=160, facecolor=SURFACE)
    plt.close(fig)


# --------------------------------------------------------------------------
# 5. MAIN
# --------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seeds", type=int, default=40, help="random runs per setting (default 40)")
    ap.add_argument("--out", default="results", help="output folder (default: results)")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)

    print("Shading patterns (W/m^2 per module):")
    for name, g in PHASES:
        _, voc, pmax, vmpp = make_pv(tuple(g))
        print(f"  {name:<8} {g}  peaks={count_peaks(g)}  Pmax={pmax:.1f} W at {vmpp:.1f} V")

    h, r = table_per_phase(args.seeds)
    print_table("Tracking efficiency [%] by phase, no noise", h, r)
    write_csv(os.path.join(args.out, "per_phase.csv"), h, r)

    h, r = table_noise(args.seeds)
    print_table(f"Effect of sensor noise ({args.seeds} runs per row)", h, r)
    write_csv(os.path.join(args.out, "noise_table.csv"), h, r)

    k_seeds = max(1, min(args.seeds, 20))
    h, r = table_k_sweep(k_seeds)
    print_table(f"Multiplier k in the noise-aware threshold, 5% noise ({k_seeds} runs per row)", h, r)
    write_csv(os.path.join(args.out, "k_sweep.csv"), h, r)

    noises = [round(0.005 * j, 3) for j in range(11)]
    data = curve_efficiency_vs_noise(args.seeds, noises)
    write_csv(os.path.join(args.out, "efficiency_vs_noise.csv"),
              ["noise"] + list(data), [[n] + [f"{data[m][j]:.2f}" for m in data] for j, n in enumerate(noises)])

    fig_pv_curves(os.path.join(args.out, "pv_curves.png"))
    fig_tracking(os.path.join(args.out, "tracking.png"))
    fig_efficiency_vs_noise(os.path.join(args.out, "efficiency_vs_noise.png"), noises, data, args.seeds)
    print(f"\nSaved tables and figures in ./{args.out}/")


if __name__ == "__main__":
    main()
