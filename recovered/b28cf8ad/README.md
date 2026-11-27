# Recovered output — BindCraft request b28cf8ad

The allocation running this job (Slurm 14356417) was cancelled at 02:07:02
elapsed by the fleet watchdog (`ensure-booster-fleet.py` on `blablador`), which
mistook the healthy `molecular-tools` replica 01 for a dead one because of a
`direct_job_names` mismatch (`molecular-tools-01` vs the derived name
`molecular-tools`). Slurm records `CANCELLED by 8351`; the worker never wrote a
terminal status, so `status.json` still said `running`.

## What survived

The 4-stage trajectory phase had finished. `outputs/designs/Trajectory/`:

| Design | Binder length | Sequence present in |
|---|---|---|
| `binder_l85_s195023` | 85 | `Relaxed/` |
| `binder_l72_s352190` | 72 | `Relaxed/` |
| `binder_l84_s314509` | 84 | `Relaxed/` |
| `binder_l97_s952705` | 97 | `Relaxed/` |

Three more candidates were filtered out before relaxing:
`Trajectory/Clashing/` (`l65_s893017`, `l87_s214497`, `l86_s504185`) and
`Trajectory/LowConfidence/` (`l61_s175479`, `l66_s857112`, `l91_s580209`).

Each relaxed PDB holds the 125-residue ubiquitin target (chain A) plus its
binder (chain B): 197, 209, 210 and 222 CA atoms respectively, which matches
125 plus the binder length in every case.

## What is *not* here

- `mpnn_design_stats.csv` and `final_design_stats.csv` are **header-only (0
  rows)**: the ProteinMPNN rescoring/redesign and the final filter pass never
  ran. So these are 4 relaxed trajectory candidates, not ranked, filtered
  designs, and none of them carries an MPNN score, dG, pLDDT or pAE from that
  stage.
- `Accepted/` exists but is empty.

Treat them as leads to re-score, not as deliverable designs.

## How to read them honestly

The interface residues in `trajectory_stats.csv` are on chain B (the binder),
consistent with the binder being the designed partner. Sequences are in that
CSV for all four, so nothing needs to be re-derived to re-score them.
