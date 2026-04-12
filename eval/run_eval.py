import argparse
import time
from pathlib import Path
from agent.orchestrator import lancer_analyse
import sys
sys.path.insert(0, str(Path(__file__).parent))
from compute_metrics import compute_metrics

PAUSE_ENTRE_RUNS = 30  # secondes — évite le rate limit Anthropic

# ---------------------------------------------------------------------------
# RUN EVAL — Lance N runs successifs et mesure la stabilité de l'agent
#
# Usage :
#   python eval/run_eval.py                  ← 3 runs, toutes les companies
#   python eval/run_eval.py --runs 5         ← 5 runs
#   python eval/run_eval.py --company company_1 --runs 3
# ---------------------------------------------------------------------------

COMPANIES = [("company_1", "tache-002"), ("company_2", "tache-002")]


def lancer_n_runs(company_id: str, tache_id: str, n: int):
    print(f"\n{'='*65}")
    print(f"  EVAL : {company_id} — {n} run(s)")
    print(f"{'='*65}")

    outputs_path = Path(__file__).parent / "outputs"
    fichiers_avant = set(outputs_path.glob("*.json"))

    for i in range(1, n + 1):
        print(f"\n── Run {i}/{n} " + "─" * 45)
        lancer_analyse(company_id=company_id, tache_id=tache_id)
        if i < n:
            print(f"[PAUSE] {PAUSE_ENTRE_RUNS}s avant le prochain run...")
            time.sleep(PAUSE_ENTRE_RUNS)

    # Nouveaux fichiers générés pendant ces runs
    nouveaux = sorted(
        f for f in (set(outputs_path.glob("*.json")) - fichiers_avant)
        if company_id in f.name
    )

    if not nouveaux:
        print("Aucun output généré.")
        return

    # ── Métriques par run ─────────────────────────────────────────────────
    print(f"\n{'─'*65}")
    print(f"  MÉTRIQUES PAR RUN")
    print(f"{'─'*65}")
    resultats = [compute_metrics(str(f)) for f in nouveaux]

    # ── Variance ──────────────────────────────────────────────────────────
    if len(resultats) < 2:
        return

    recalls = [r["recall_strict"] for r in resultats]
    ecart = max(recalls) - min(recalls)

    print(f"\n{'─'*65}")
    print(f"  STABILITÉ SUR {n} RUNS")
    print(f"{'─'*65}")
    print(f"  Recall strict : min={min(recalls):.1%}  max={max(recalls):.1%}  écart={ecart:.1%}", end="")
    print("  ⚠️  instable" if ecart > 0.10 else "  ✅ stable")

    instables = sorted({op for r in resultats for op in r["unstable_cases"]})
    if instables:
        print(f"  Opérations instables : {instables}")
        print(f"  → Ces opérations changent de décision entre runs : revoir le prompt")
    else:
        print(f"  Opérations instables : aucune")
    print(f"{'='*65}\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=3, help="Nombre de runs (défaut: 3)")
    parser.add_argument("--company", type=str, default=None, help="company_id spécifique (optionnel)")
    args = parser.parse_args()

    companies = [(args.company, "tache-002")] if args.company else COMPANIES
    for company_id, tache_id in companies:
        lancer_n_runs(company_id, tache_id, args.runs)
