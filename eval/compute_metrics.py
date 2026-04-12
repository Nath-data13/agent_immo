import json
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# COMPUTE METRICS — Évalue un output agent contre la ground truth
#
# Métriques calculées :
#   - recall_strict      : parmi les immos détectées (sans human_review),
#                          combien sont correctes
#   - recall_system      : human_review agit comme filet de sécurité —
#                          une immo escaladée n'est pas perdue
#   - escalade_inutile   : taux de human_review sur les cas faciles
#   - variance           : l'agent donne-t-il la même réponse sur plusieurs runs ?
#
# Usage :
#   python eval/compute_metrics.py                          ← dernier output
#   python eval/compute_metrics.py eval/outputs/run_...json ← fichier précis
# ---------------------------------------------------------------------------

GROUND_TRUTH_PATH = Path(__file__).parent / "data" / "ground_truth.json"

# Décisions considérées comme "immobilisation" dans notre système
DECISIONS_IMMO = {"reclassification", "split_operation"}


def charger_ground_truth() -> dict:
    with open(GROUND_TRUTH_PATH, encoding="utf-8") as f:
        return {c["operation_id"]: c for c in json.load(f)}


def compute_metrics(chemin_output: str):
    with open(chemin_output, encoding="utf-8") as f:
        data = json.load(f)

    gt = charger_ground_truth()
    meta = data["metadata"]
    outputs = {r["operation_id"]: r for r in data["results"]}

    # Filtrer la ground truth sur le company_id du run
    company_id = meta.get("company_id")
    gt_filtree = {k: v for k, v in gt.items() if v["company_id"] == company_id}

    print(f"\n{'='*65}")
    print(f"  ÉVALUATION DU RUN")
    print(f"  Modèle         : {meta.get('model', '?')}")
    print(f"  Prompt version : {meta.get('prompt_version', '?')}")
    print(f"  Company        : {company_id}")
    print(f"  Run ID         : {meta.get('run_id', '?')}")
    print(f"{'='*65}\n")

    decisions = []

    for op_id, verite in gt_filtree.items():
        decision_attendue = verite["decision_attendue"]
        difficulte = verite.get("difficulty", "inconnu")
        runs = outputs.get(op_id, {}).get("runs", [])

        if not runs:
            runs = [{"decision": "MANQUANTE", "confidence_score": None}]

        for run in runs:
            decisions.append({
                "operation_id": op_id,
                "predicted": run["decision"],
                "actual": decision_attendue,
                "confidence": run.get("confidence_score"),
                "difficulty": difficulte,
                "correct": run["decision"] == decision_attendue
            })

    # ── Affichage détaillé ──────────────────────────────────────────────────
    for op_id in gt_filtree:
        ops = [d for d in decisions if d["operation_id"] == op_id]
        for d in ops:
            statut = "✅" if d["correct"] else "❌"
            print(f"  {statut} {d['operation_id']:<10} [{d['difficulty']:<10}] "
                  f"| attendu: {d['actual']:<22} "
                  f"| obtenu: {d['predicted']:<22} "
                  f"| conf: {d['confidence']}")

    # ── Recall strict ───────────────────────────────────────────────────────
    # Parmi les cas réellement immo où l'agent n'a pas escaladé → combien corrects
    immo_decides = [d for d in decisions
                    if d["actual"] in DECISIONS_IMMO
                    and d["predicted"] != "human_review"]
    recall_strict = (
        sum(1 for d in immo_decides if d["correct"]) / len(immo_decides)
        if immo_decides else 0
    )

    # ── Recall système ──────────────────────────────────────────────────────
    # human_review = filet de sécurité : une immo escaladée est "capturée"
    all_immo = [d for d in decisions if d["actual"] in DECISIONS_IMMO]
    captures = [d for d in all_immo
                if d["predicted"] in DECISIONS_IMMO or d["predicted"] == "human_review"]
    recall_system = len(captures) / len(all_immo) if all_immo else 0

    # ── Escalade inutile ────────────────────────────────────────────────────
    # Taux de human_review sur les cas faciles
    cas_faciles = [d for d in decisions if d["difficulty"] == "facile"]
    escalades_inutiles = [d for d in cas_faciles if d["predicted"] == "human_review"]
    taux_escalade_inutile = (
        len(escalades_inutiles) / len(cas_faciles) if cas_faciles else 0
    )

    # ── Variance ────────────────────────────────────────────────────────────
    # Instabilité : l'agent donne-t-il des réponses différentes sur plusieurs runs ?
    variance_par_cas = {}
    for op_id in gt_filtree:
        decisions_op = [d["predicted"] for d in decisions if d["operation_id"] == op_id]
        variance_par_cas[op_id] = len(set(decisions_op))  # 1 = stable, > 1 = instable

    cas_instables = [k for k, v in variance_par_cas.items() if v > 1]

    # ── Résumé ──────────────────────────────────────────────────────────────
    total = len(gt_filtree)
    corrects = sum(1 for d in decisions if d["correct"])

    print(f"\n{'─'*65}")
    print(f"  Score global       : {corrects}/{total} = {corrects/total*100:.1f}%")
    print(f"  Recall strict      : {recall_strict:.1%}  (immos correctement classées)")
    print(f"  Recall système     : {recall_system:.1%}  (immos capturées incl. human_review)")
    print(f"  Escalade inutile   : {taux_escalade_inutile:.1%}  (cas faciles → human_review)")
    print(f"  Cas instables      : {len(cas_instables)} → {cas_instables if cas_instables else 'aucun'}")
    print(f"{'='*65}\n")

    return {
        "prompt_version": meta.get("prompt_version"),
        "model": meta.get("model"),
        "recall_strict": round(recall_strict, 3),
        "recall_system": round(recall_system, 3),
        "escalade_inutile_rate": round(taux_escalade_inutile, 3),
        "unstable_cases": cas_instables,
        "n_unstable": len(cas_instables)
    }


if __name__ == "__main__":
    if len(sys.argv) < 2:
        outputs = sorted(Path(__file__).parent.glob("outputs/*.json"))
        if not outputs:
            print("Aucun fichier output trouvé dans eval/outputs/")
            sys.exit(1)
        chemin = str(outputs[-1])
        print(f"Fichier output le plus récent : {chemin}")
    else:
        chemin = sys.argv[1]

    compute_metrics(chemin)
