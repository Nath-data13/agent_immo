import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from compute_metrics import charger_ground_truth

# ---------------------------------------------------------------------------
# COMPARE RUNS — Compare N runs côte à côte
#
# Usage :
#   python eval/compare_runs.py                      ← tous les outputs dispo
#   python eval/compare_runs.py --last 5             ← les 5 derniers runs
#   python eval/compare_runs.py --company company_1  ← filtre par company
# ---------------------------------------------------------------------------


def comparer(fichiers: list[Path], company_id: str | None = None):
    runs = []
    for f in fichiers:
        with open(f, encoding="utf-8") as fp:
            data = json.load(fp)
        meta = data["metadata"]
        if company_id and meta.get("company_id") != company_id:
            continue
        outputs = {r["operation_id"]: r["runs"][0] for r in data["results"] if r["runs"]}
        runs.append({"meta": meta, "outputs": outputs, "fichier": f.name})

    if not runs:
        print("Aucun run trouvé.")
        return

    gt = charger_ground_truth()
    cid = runs[0]["meta"].get("company_id")
    gt_filtree = {k: v for k, v in gt.items() if v["company_id"] == cid}

    n = len(runs)
    print(f"\n{'='*75}")
    print(f"  COMPARAISON — {cid} — {n} run(s)")
    for i, r in enumerate(runs, 1):
        print(f"  Run {i} : {r['meta'].get('run_id')}  ({r['fichier']})")
    print(f"{'='*75}\n")

    # ── Tableau décision par décision ─────────────────────────────────────
    col = 16
    header = f"  {'op_id':<10} {'attendu':<{col}}" + "".join(f" run{i:<{col-3}}" for i in range(1, n+1))
    print(header)
    print("  " + "─" * (10 + col + n * col))

    instables = []
    for op_id, verite in gt_filtree.items():
        attendu = verite["decision_attendue"]
        decisions = [r["outputs"].get(op_id, {}).get("decision", "MANQUANTE") for r in runs]
        stable = len(set(decisions)) == 1

        if not stable:
            instables.append(op_id)

        statut = "  " if stable else "⚠️"
        ligne = f"  {statut}{op_id:<8} {attendu:<{col}}"
        for d in decisions:
            ok = "✅" if d == attendu else "❌"
            ligne += f" {ok}{d:<{col-2}}"
        print(ligne)

    # ── Moyenne par opération ─────────────────────────────────────────────
    print(f"\n{'─'*75}")
    print(f"  MOYENNE PAR OPÉRATION ({n} runs)")
    print(f"{'─'*75}")
    for op_id, verite in gt_filtree.items():
        attendu = verite["decision_attendue"]
        decisions = [r["outputs"].get(op_id, {}).get("decision", "MANQUANTE") for r in runs]
        from collections import Counter
        comptage = Counter(decisions)
        dominant = comptage.most_common(1)[0]
        taux = dominant[1] / n
        ok = "✅" if dominant[0] == attendu else "❌"
        details = "  ".join(f"{d}:{c}/{n}" for d, c in comptage.most_common())
        print(f"  {ok} {op_id:<10} {details}")
    print()

    # ── Métriques par run ─────────────────────────────────────────────────
    print(f"\n{'─'*75}")
    print(f"  {'Métrique':<25}" + "".join(f" {'Run '+str(i):>{col}}" for i in range(1, n+1)))
    print("  " + "─" * (25 + n * (col + 1)))

    recalls = []
    for i, run in enumerate(runs):
        decisions_run = []
        for op_id, verite in gt_filtree.items():
            pred = run["outputs"].get(op_id, {}).get("decision", "MANQUANTE")
            decisions_run.append({"predicted": pred, "actual": verite["decision_attendue"],
                                   "difficulty": verite.get("difficulty", "?"),
                                   "correct": pred == verite["decision_attendue"]})
        total = len(decisions_run)
        corrects = sum(1 for d in decisions_run if d["correct"])
        immo_decides = [d for d in decisions_run if d["actual"] in {"reclassification", "split_operation"} and d["predicted"] != "human_review"]
        recall = sum(1 for d in immo_decides if d["correct"]) / len(immo_decides) if immo_decides else 0
        recalls.append(recall)
        run["score"] = corrects / total if total else 0
        run["recall"] = recall

    scores_str = "".join(f" {r['score']:>{col}.1%}" for r in runs)
    recalls_str = "".join(f" {r['recall']:>{col}.1%}" for r in runs)
    print(f"  {'Score global':<25}{scores_str}")
    print(f"  {'Recall strict':<25}{recalls_str}")

    # ── Stabilité ─────────────────────────────────────────────────────────
    print(f"\n{'─'*75}")
    if recalls:
        ecart = max(recalls) - min(recalls)
        signe = "⚠️  instable" if ecart > 0.10 else "✅ stable"
        print(f"  Variance recall : min={min(recalls):.1%}  max={max(recalls):.1%}  écart={ecart:.1%}  {signe}")
    print(f"  Opérations instables : {instables if instables else 'aucune'}")
    print(f"{'='*75}\n")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--last", type=int, default=None, help="N derniers runs")
    parser.add_argument("--company", type=str, default=None, help="Filtrer par company_id")
    args = parser.parse_args()

    outputs_path = Path(__file__).parent / "outputs"
    fichiers = sorted(outputs_path.glob("*.json"))

    if not fichiers:
        print("Aucun fichier dans eval/outputs/")
        sys.exit(1)

    if args.last:
        fichiers = fichiers[-args.last:]

    comparer(fichiers, company_id=args.company)
