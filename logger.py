import json
import logging
import psycopg2
import os
from dotenv import load_dotenv
from datetime import datetime
from pathlib import Path
from collections import Counter

log = logging.getLogger("logger")

load_dotenv()

# connection neon
def get_connection():
    return psycopg2.connect(os.getenv("DATABASE_URL"))


CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS source_operations (
    operation_id VARCHAR PRIMARY KEY,
    company_id VARCHAR,
    date VARCHAR,
    wording VARCHAR,
    montant_ttc NUMERIC,
    category_actuelle VARCHAR,
    category_id_actuel INTEGER,
    file_uuid VARCHAR
);
CREATE TABLE IF NOT EXISTS runs (
    run_id                  VARCHAR PRIMARY KEY,
    timestamp               TIMESTAMPTZ NOT NULL,
    company_id              VARCHAR NOT NULL,
    tache_id                VARCHAR NOT NULL,
    llm_model               TEXT,
    nb_charge_confirmed     INTEGER DEFAULT 0,
    nb_reclassification     INTEGER DEFAULT 0,
    nb_human_review         INTEGER DEFAULT 0,
    nb_request_client_info  INTEGER DEFAULT 0,
    nb_split_operation      INTEGER DEFAULT 0,
    rapport_final           TEXT
);
CREATE TABLE IF NOT EXISTS run_operations (
    id SERIAL PRIMARY KEY,
    run_id VARCHAR REFERENCES runs(run_id),
    operation_id VARCHAR,
    decision_agent VARCHAR,
    tool_name VARCHAR,
    tool_args JSONB,
    resultat JSONB
);
CREATE TABLE IF NOT EXISTS run_decisions (
    id SERIAL PRIMARY KEY,
    run_id          VARCHAR REFERENCES runs(run_id),
    operation_id    VARCHAR NOT NULL,
    decision_agent  VARCHAR NOT NULL,
    wording         VARCHAR,
    montant_ttc     NUMERIC,
    category_actuelle VARCHAR
)
"""

# priorité des décisions : si plusieurs tools appelés sur une même opération,
# on garde la décision la plus significative
DECISION_PRIORITY = {
    "alerte_collaborateur":      ("human_review", 1),
    "split_operation":           ("split_operation", 2),
    "update_operation_category": ("reclassification", 3),
    "send_client_message":       ("request_client_info", 4),
}

# import données source
def import_source_data():
    DATA_PATH = Path(__file__).parent / "data" / "operations_cpta.json"

    with open(DATA_PATH, encoding="utf-8") as f:
        operations = json.load(f)

    conn = get_connection()
    cur = conn.cursor()

    for op in operations:
        cur.execute(
            "INSERT INTO source_operations VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
            (op["operation_id"], op["company_id"], op["date"], op["wording"],
             op["amount_eur"], op["category"], op["category_id"], op["file_uuid"])
        )

    conn.commit()
    cur.close()
    conn.close()

# creation db dans neon
def init_db():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(CREATE_TABLE_SQL)
    conn.commit()
    cur.close()
    conn.close()

# sauvegarde le run dans neon
def save_run(company_id: str, tache_id: str, llm_model: str, tools_trace: list, rapport_final: str):
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    timestamp = datetime.now().isoformat()

    conn = get_connection()
    cur = conn.cursor()

    DECISION_MAP = {
        "update_operation_category": "reclassification",
        "split_operation":           "split_operation",
        "alerte_collaborateur":      "human_review",
        "send_client_message":       "request_client_info",
        "complete_tache_dougs":      "tache_completee"
    }

    # --- calcul des décisions avant toute insertion ---
    analyzed_ops = set(
        op["tool_args"].get("operation_id")
        for op in tools_trace
        if op["tool_name"] == "get_operation_file" and op["tool_args"].get("operation_id")
    )

    decisions_par_operation = {}
    for op in tools_trace:
        operation_id = op["tool_args"].get("operation_id")
        if not operation_id:
            continue
        if op["tool_name"] in DECISION_PRIORITY:
            label, priority = DECISION_PRIORITY[op["tool_name"]]
            current = decisions_par_operation.get(operation_id)
            if current is None or priority < current[1]:
                decisions_par_operation[operation_id] = (label, priority)

    charge_confirmed_ops = analyzed_ops - set(decisions_par_operation.keys())
    for operation_id in charge_confirmed_ops:
        decisions_par_operation[operation_id] = ("charge_confirmed", 99)

    decision_counts = Counter(decision for decision, _ in decisions_par_operation.values())

    # --- runs inséré EN PREMIER (les autres tables en dépendent via FK) ---
    cur.execute(
        """INSERT INTO runs VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (
            run_id, timestamp, company_id, tache_id, llm_model,
            decision_counts.get("charge_confirmed", 0),
            decision_counts.get("reclassification", 0),
            decision_counts.get("human_review", 0),
            decision_counts.get("request_client_info", 0),
            decision_counts.get("split_operation", 0),
            rapport_final
        )
    )

    # --- run_operations : une ligne par appel de tool ---
    for op in tools_trace:
        operation_id = op["tool_args"].get("operation_id")
        decision_agent = DECISION_MAP.get(op["tool_name"])
        cur.execute(
            "INSERT INTO run_operations (run_id, operation_id, decision_agent, tool_name, tool_args, resultat) VALUES (%s, %s, %s, %s, %s, %s)",
            (run_id, operation_id, decision_agent, op["tool_name"], json.dumps(op["tool_args"]), json.dumps(op["resultat"]))
        )

    # --- run_decisions : une ligne par opération avec la décision finale ---
    for operation_id, (decision, _) in decisions_par_operation.items():
        cur.execute(
            "SELECT wording, montant_ttc, category_actuelle FROM source_operations WHERE operation_id = %s",
            (operation_id,)
        )
        row = cur.fetchone()
        wording = row[0] if row else None
        montant_ttc = row[1] if row else None
        category_actuelle = row[2] if row else None

        cur.execute(
            "INSERT INTO run_decisions (run_id, operation_id, decision_agent, wording, montant_ttc, category_actuelle) VALUES (%s, %s, %s, %s, %s, %s)",
            (run_id, operation_id, decision, wording, montant_ttc, category_actuelle)
        )

    conn.commit()
    cur.close()
    conn.close()


# ---------------------------------------------------------------------------
# OUTPUT EVAL — sauvegarde les décisions dans eval/outputs/ pour compute_metrics
# ---------------------------------------------------------------------------

OUTPUTS_PATH = Path(__file__).parent / "eval" / "outputs"
OUTPUTS_PATH.mkdir(parents=True, exist_ok=True)

def _charger_config_modele() -> dict:
    config_path = Path(__file__).parent / "configs" / "thresholds.yaml"
    import yaml
    with open(config_path, encoding="utf-8") as f:
        return yaml.safe_load(f)["modele"]

_config_modele = _charger_config_modele()
PROMPT_VERSION = _config_modele["prompt_version"]
LLM_MODEL      = _config_modele["llm_model"]


def sauvegarder_output(company_id: str, decisions: list):
    horodatage = datetime.now().strftime("%Y%m%d_%H%M")
    nom_fichier = f"run_{PROMPT_VERSION}_{LLM_MODEL.replace('-', '')}_{company_id}_{horodatage}.json"
    chemin = OUTPUTS_PATH / nom_fichier

    results = {}
    for d in decisions:
        op_id = d.get("operation_id")
        if op_id not in results:
            results[op_id] = {"operation_id": op_id, "runs": []}
        results[op_id]["runs"].append({
            "decision": d.get("decision"),
            "confidence_score": d.get("confidence"),
            "reasoning": d.get("reasoning")
        })

    with open(chemin, "w", encoding="utf-8") as f:
        json.dump({
            "metadata": {"run_id": horodatage, "company_id": company_id, "prompt_version": PROMPT_VERSION, "model": LLM_MODEL},
            "results": list(results.values())
        }, f, ensure_ascii=False, indent=2)

    log.info("[output] Sauvegardé → %s", chemin.name)
