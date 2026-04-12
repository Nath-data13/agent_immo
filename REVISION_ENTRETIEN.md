# Document de révision — AI Agent Immo @ Dougs

---

## 1. LE PROBLÈME MÉTIER

Les comptables Dougs vérifient chaque année que les dépenses clients ne sont pas mal classées :
une dépense passée en **charge** alors qu'elle devrait être en **immobilisation**.

**Risque si rien n'est fait :**
- Résultat de l'entreprise faussé
- Risque de redressement fiscal pour le client
- Une charge déduit deux fois la même dépense

**Pourquoi automatiser :**
Le volume de dossiers est devenu trop important pour un traitement 100% manuel.
Mais une erreur automatique sur un sujet comptable = risque grave → l'humain garde la main sur les cas ambigus.

---

## 2. PRINCIPE DIRECTEUR — QUI DÉCIDE QUOI ?

```
LLM (probabiliste)          Code déterministe
────────────────────         ──────────────────────────
Lit la facture               Collecte les données
Applique les règles          Route la décision
Évalue le montant            Exécute l'action
JUGE                         COLLECTE / ROUTE / EXÉCUTE
```

**Le LLM ne touche jamais aux données directement — il décide, le code exécute.**

**Code déterministe** = pour les mêmes données en entrée, le code produit toujours le même résultat.
Pas de hasard, pas d'interprétation, pas de LLM. Opposé du LLM qui est probabiliste.

---

## 3. LES RÈGLES MÉTIER — RAG STATIQUE

4 fichiers `.md` lus au démarrage et injectés dans le prompt :

| Fichier | Contenu |
|---|---|
| `regles_generales.md` | Seuil 500€, durée > 1 an, réparation vs amélioration |
| `regles_sarl.md` | Seuil 500€ HT, PCG 311-3 logiciels externalisés |
| `regles_lmnp.md` | Seuil 500€ TTC, réparation vs amélioration logement |
| `categories_cpta.md` | Table correspondance compte PCG / catégorie Dougs |

**Pourquoi RAG statique et pas vectoriel :**
Volume faible (~3 pages), règles stables, pas besoin d'embedding ni de recherche sémantique.
Justifié pour ce périmètre — pas de sur-ingénierie.

**Si les règles changent :**
1. Fiscaliste Dougs modifie le fichier `.md`
2. On relance le pipeline eval sur la ground truth
3. Si métriques stables → on déploie. Sinon → on ne déploie pas.

**Comment ça se passerait vraiment chez Dougs en production :**
Les règles comptables ne viendraient pas de fichiers `.md` statiques.
Elles seraient récupérées dynamiquement via une requête API au serveur MCP Dougs :

```
# Prototype (ce projet)
get_accounting_rules("SARL")
→ lit RAG/regles_sarl.md en local

# Production Dougs
get_accounting_rules("SARL")
→ GET https://api.dougs.fr/rules?type=SARL&year=2024
→ retourne les règles à jour depuis la base Dougs
```

Avantages en prod :
- Les règles sont toujours à jour (pas besoin de modifier un fichier manuellement)
- La version des règles est tracée côté Dougs
- Un changement de loi fiscale est répercuté automatiquement sans redéploiement
Le tool `get_accounting_rules` ne changerait pas son interface — seulement son implémentation interne.

---

## 4. LES 5 DÉCISIONS POSSIBLES

| Décision | Condition | Exécution |
|---|---|---|
| `charge_confirmed` | Dépense correctement en charge | Rien |
| `reclassification` | Doit être immobilisée | update_operation_category |
| `split_operation` | Facture mixte charge + immo | split + update |
| `request_client_info` | Justificatif ou info manquante | send_client_message |
| `human_review` | Cas ambigu, conf < 0.70 | alerte_collaborateur |

**Si file_uuid absent** → `request_client_info` (pas une erreur technique — c'est un cas métier, le justificatif manque).

---

## 5. LES SEUILS DE CONFIANCE

La **confidence** = score que l'agent donne à sa propre décision (0 à 1).
C'est une auto-évaluation du LLM — pas un calcul mathématique précis.

```
conf >= 0.80  →  Cas clair    → exécution automatique
0.70–0.80     →  Zone de doute → critic agent obligatoire
conf < 0.70   →  Cas ambigu   → human_review direct
```

**Configurables dans `configs/thresholds.yaml`** — sans toucher au code.

---

## 6. LES 6 MODULES DU PROJET

### Context Agent — Python pur, aucun LLM
Collecte le contexte avant toute analyse :
- `get_company_context` → type entreprise (SARL/LMNP)
- `get_operations` → liste des opérations à analyser
- `get_categories` → catégories comptables disponibles
- `get_accounting_rules` → règles fiscales depuis RAG

### Analysis Agent — LLM (claude-sonnet-4-6)
- Reçoit opération + contexte complet
- Appelle `get_operation_file` pour lire la facture (file_uuid)
- Appelle `soumettre_decision` (OBLIGATOIRE) → décision + confidence + reasoning
- Si pas de décision → fallback automatique `human_review` confidence 0.0
- Singleton client + prompt (chargés une seule fois au démarrage)

### Critic Agent — LLM (claude-sonnet-4-6)
- Appelé UNIQUEMENT si 0.70 ≤ confidence < seuil_auto
- Reçoit opération + contexte + décision_agent
- Vérifie : seuil bien calculé ? réparation/amélioration ? PCG 311-3 ?
- Appelle `soumettre_verdict` : confirmer / corriger / human_review
- Ne renvoie PAS à l'agent analyse — sens unique

**Les 3 cas de sortie du critic et où va le résultat :**

**Cas 1 — confirmer**
Le critic est d'accord avec l'agent analyse.
```
Résultat : décision originale inchangée
           + champ "raisonnement_critic" ajouté
Stocké   : checkpoint → puis Neon DB + eval/outputs à la fin du run
Ensuite  : passe directement à l'executor → exécution de la décision
```

**Cas 2 — corriger**
Le critic détecte une erreur (mauvais seuil, mauvaise catégorie).
```
Résultat : décision remplacée par celle du critic
           + champ "corrige_par_critic: true" ajouté
Stocké   : checkpoint → puis Neon DB + eval/outputs à la fin du run
Ensuite  : passe à l'executor → c'est la décision CORRIGÉE qui est exécutée
```

**Cas 3 — human_review**
Le critic ne peut pas trancher non plus.
```
Résultat : décision forcée à human_review
           + raison d'escalade ajoutée
Stocké   : checkpoint → puis Neon DB + eval/outputs à la fin du run
Ensuite  : executor appelle alerte_collaborateur → comptable prend la main
```

**L'agent analyse ne rejoue jamais** — le flux est toujours sens unique :
```
analysis_agent → [critic si zone grise] → executor → checkpoint → Neon DB
```

### Executor — Python pur, aucun LLM
- Routeur déterministe : if/elif sur les 5 décisions
- Appelle le bon tool WRITE selon la décision
- Une 6e décision inconnue → ne s'exécute pas (2e barrière)

### Checkpoint — Python pur, aucun LLM
- Sauvegarde chaque décision après analyse dans `eval/checkpoints/`
- Thread-safe via Lock (2 workers en parallèle)
- Si crash → reprise à la dernière opération non traitée
- Supprimé automatiquement à la fin d'un run réussi

### Orchestrator — Python pur, aucun LLM
Chef d'orchestre — coordonne tout sans décider :
1. Collecte contexte (context_agent)
2. Reprise sur checkpoint si crash
3. Analyse en parallèle (2 workers) → critic si zone grise
4. Checkpoint après chaque décision
5. Exécution (executor)
6. Clôture si toutes ops traitées (complete_tache_dougs)
7. Sauvegarde (eval/outputs + Neon DB)
8. Surveillance (monitoring)

---

## 7. LES 10 TOOLS

### READ (4) — collecte, Python pur
- `get_company_context` → type entreprise, régime TVA
- `get_operations` → opérations à analyser
- `get_categories` → catégories PCG disponibles
- `get_accounting_rules` → règles RAG selon type entreprise

### REASON (2) — exposés au LLM uniquement
- `get_operation_file` → détail lignes facture via file_uuid
- `soumettre_decision` → schéma JSON contraint (pas un fichier Python — c'est un schéma déclaré dans analysis_agent.py)

### WRITE (5) — exécution, Python pur
- `update_operation_category` → reclassification
- `split_operation` → ventilation mixte charge/immo
- `send_client_message` → demande info au client
- `alerte_collaborateur` → escalade au comptable
- `complete_tache_dougs` → clôture la tâche si tout traité

**Important :** `soumettre_decision` n'a pas de fichier dans `agent/tools/` — ce n'est pas un vrai tool Python qui s'exécute. C'est un schéma JSON qui contraint la réponse du LLM.

---

## 8. LES CONTRÔLES — 4 CATÉGORIES

### Anti-hallucination (2 barrières structurelles)
**Barrière 1 — soumettre_decision (analysis_agent.py)**
Champ `decision` est un enum JSON avec 5 valeurs.
L'API Anthropic refuse toute réponse hors liste.

**Barrière 2 — Executor (executor.py)**
if/elif sur les 5 décisions connues.
Une 6e décision inventée → aucun elif → aucune action.

### Vérification métier
**Critic agent**
Second regard LLM sur les cas incertains (0.70–0.80).
Vérifie les règles fiscales, corrige si besoin.
Ce n'est pas de l'anti-hallucination — c'est du contrôle qualité.

### Résilience
**Fallback** = plan de secours si quelque chose échoue :
- Agent ne répond pas → human_review automatique confidence 0.0
- API indisponible → retry 1s/2s/4s → si échec → human_review "ERREUR_TECHNIQUE"

**Checkpoint** → reprise sur crash sans perte de décisions

**Retry backoff** → `get_operation_file` réessaie 3 fois avant d'abandonner

### Surveillance
**Monitoring post-run** → calcule recall_strict + escalade_inutile après chaque run
Si recall_strict < 90% ou escalade_inutile > 10% → alerte Slack à l'AI Agent Engineer

---

## 9. LOGGER ET NEON DB

4 tables PostgreSQL (Neon) :

| Table | Contenu |
|---|---|
| `source_operations` | Données brutes importées (1 fois) |
| `runs` | 1 ligne par exécution complète |
| `run_operations` | 1 ligne par appel de tool (granularité max) |
| `run_decisions` | Décision finale consolidée par opération |

**Initialiser les tables + importer les données :**
```bash
python -c "from logger import init_db, import_source_data; init_db(); import_source_data()"
```

---

## 10. PIPELINE D'ÉVALUATION

```
eval/data/ground_truth.json   ← 9 opérations annotées manuellement (ne change jamais)
eval/outputs/                 ← résultats bruts de chaque run (1 fichier par run/company)
eval/compute_metrics.py       ← métriques sur un output
eval/compare_runs.py          ← comparaison N runs côte à côte
eval/run_eval.py              ← lance N runs successifs (30s entre chaque)
eval/analysis.ipynb           ← visualisation des perfs
```

**4 métriques :**
- `recall_strict` : % immos correctement classées (sans human_review)
- `recall_système` : % immos capturées (human_review inclus comme filet)
- `escalade_inutile` : % cas faciles escaladés en human_review
- `variance` : l'agent donne-t-il la même réponse sur plusieurs runs ?

**Seuils minimum prod :**
- recall_strict >= 90%
- escalade_inutile <= 10%

**La ground truth ne sert pas à l'agent** — elle sert uniquement à mesurer ses performances après coup.

---

## 11. CONFIGURATION DYNAMIQUE

Tout dans `configs/thresholds.yaml` — zéro réécriture de code :

```yaml
seuils:
  charge_confirmed: 0.85
  reclassification: 0.80
  split_operation: 0.80
  seuil_critic_min: 0.70
  human_review_max: 0.70

modele:
  llm_model: "claude-sonnet-4-6"    # changer ici pour migration LLM
  prompt_version: "v1.0"

alertes:
  recall_strict_min: 0.90
  escalade_inutile_max: 0.10
```

---

## 12. PROMPTS VERSIONNÉS

```
prompts/agent_analyse/
├── current.txt    ← version active
└── v1.0.txt       ← archive

prompts/critic_agent/
├── current.txt    ← version active
└── v1.0.txt       ← archive
```

**Process de modification :**
1. Archiver d'abord : `cp current.txt v1.1.txt`
2. Modifier `current.txt`
3. Relancer pipeline eval pour vérifier que les métriques ne régressent pas

---

## 13. MIGRATION LLM — MÉTHODOLOGIE

**Cas 1 — Changer de version Claude (sonnet → opus) :**
→ Modifier `llm_model` dans `thresholds.yaml`. C'est tout.
Même SDK, même format de tools, même boucle ReAct.

**Cas 2 — Changer de provider (Claude → OpenAI) :**
→ Réécriture du code agent obligatoire. Chaque provider a son propre SDK,
format de tools, et structure de réponse. Le YAML ne peut pas absorber ça.

**Processus de validation après migration :**
1. Lancer 5 runs avec l'ancien modèle → sauvegarder les métriques
2. Changer `llm_model` dans le YAML
3. Lancer 5 runs avec le nouveau modèle
4. Comparer avec `compare_runs.py`
5. Si recall_strict >= référence ET variance stable → migration validée
6. Sinon → rollback immédiat (rechanger le YAML)

---

## 14. LANCER LE PROJET

```bash
# Initialiser Neon DB + importer les données
python -c "from logger import init_db, import_source_data; init_db(); import_source_data()"

# Lancer un run complet (les 2 companies)
python -m agent.orchestrator

# Lancer N runs successifs pour évaluation
python -m eval.run_eval --runs 4

# Voir les métriques du dernier run
python eval/compute_metrics.py

# Comparer les 5 derniers runs
python eval/compare_runs.py --last 5 --company company_1

# Tests unitaires (sans API, sans coût)
pytest tests/ -v
```

**Pourquoi `python -m agent.orchestrator` et pas `python orchestrator.py` :**
Les imports utilisent `from agent.xxx import` — Python doit partir de la racine
pour résoudre le package `agent`. Le `-m` garantit ça.

---

## 15. TESTS — CE QU'ON TESTE ET POURQUOI

```
tests/test_tools.py       ← tools READ (Python pur, données JSON locales)
tests/test_executor.py    ← routage des 5 décisions (Python pur)
tests/test_checkpoint.py  ← résilience crash (Python pur)
```

**On ne teste PAS :**
- `orchestrator.py` → requiert LLM → couvert par pipeline eval
- `context_agent.py` → enchaîne 4 tools déjà testés → doublon
- `analysis_agent.py` → comportement LLM → non testable avec assert
- `critic_agent.py` → même raison

**Règle :** on teste uniquement le code déterministe.
Le comportement LLM est mesuré par les métriques d'évaluation.

---

## 16. VRAIS PROBLÈMES RENCONTRÉS

1. **Changement de provider** (Mistral → Gemini → Claude)
   Clé Mistral expirée. Gemini Free → erreur 523 serveur saturé.
   Claude → facturation rapide car baseline trop gourmande.
   Chaque changement = réécriture du code agent (SDK différent).

2. **Baseline trop lourde**
   Tout dans un seul agent → trop de ressources, trop lent.
   Solution : découpage en modules avec 1 rôle chacun.

3. **Rate limit 429**
   5 workers en parallèle → saturation API Anthropic.
   Solution : réduit à 2 workers.

4. **Paramètres de tools mal recopiés**
   Schémas déclarés dans l'agent ne correspondaient pas aux fonctions Python.
   Solution : tests unitaires sur les tools.

5. **Chemins cassés après refactoring**
   `.parent.parent` pointait vers `agent/` au lieu de la racine.
   Solution : `.parent.parent.parent` + tests qui vérifient les chemins.

6. **KeyError `company_type`**
   `context_agent.py` utilisait `entreprise["company_type"]`
   mais le JSON avait `"type"`.

7. **Scores confidence 0.00**
   L'agent ne soumettait pas `soumettre_decision` → fallback human_review.
   Solution : prompt revu pour marquer soumettre_decision OBLIGATOIRE.

8. **Solde API vide**
   Toutes les décisions tombent en human_review confidence 0.00.
   Ce n'est pas l'agent qui est mauvais — c'est l'API qui refuse.
   Le monitoring le détecte et déclenche l'alerte correctement.

---

## 17. QUESTIONS PIÈGES PAR PROFIL

### Lead Developer Full Stack
- "Si on ajoute une 6e décision, tu modifies quoi ?"
  → executor.py + enum soumettre_decision + prompt. 3 endroits.

- "Le singleton est-il thread-safe ?"
  → Risque théorique : 2 threads créent chacun un client. Pas dangereux (stateless).
  En prod stricte : ajouter un Lock comme sur le checkpoint.

- "Comment tu sais que l'orchestrator fonctionne ?"
  → Tests unitaires couvrent chaque module. Pipeline eval = test d'intégration réel.

- "Si le fichier checkpoint est corrompu au crash ?"
  → json.load() lève une exception → repart de zéro pour cette tâche.
  En prod : écriture dans fichier temporaire puis rename atomique.

### Head of Operations
- "Qui est responsable si l'agent se trompe ?"
  → Toute action automatique est visible dans Dougs avec mention "traité automatiquement".
  Le comptable peut contester. La responsabilité reste chez Dougs.

- "Comment on explique ça au comptable ?"
  → L'agent pré-traite les cas évidents. Le comptable se concentre sur les cas complexes.
  Il reste responsable, l'agent lui fait gagner du temps.

- "Qui met à jour les règles RAG ?"
  → Le fiscaliste Dougs modifie le `.md` + validation eval avant déploiement.

### Strategic Project Manager Agentique
- "Pourquoi un critic plutôt que baisser le seuil ?"
  → Baisser le seuil augmente les erreurs. Le critic apporte un second regard
  sans sacrifier la précision. Coût LLM supplémentaire sur 10% des cas seulement.

- "recall_strict vs escalade_inutile : lequel priorises-tu ?"
  → recall_strict TOUJOURS en premier. Rater une immo = risque fiscal.
  escalade_inutile = problème d'efficacité. On ne fait jamais l'inverse.

- "9 cas en ground truth c'est suffisant ?"
  → Non pour la prod. Suffisant pour détecter les régressions entre versions.
  En prod : 50-100 cas annotés minimum.

- "Stratégie de rollout ?"
  → Shadow mode d'abord (agent analyse sans agir, comptable valide en parallèle).
  Puis 5% des dossiers. Si métriques stables 2 semaines → élargissement progressif.

---

## 18. CE QUE CE PROJET N'EST PAS

- Les tools appellent des fichiers JSON simulés, pas une vraie API Dougs
- L'intégration MCP est décrite dans le README mais pas implémentée dans le code
- Le RAG est statique (fichiers .md), pas vectoriel
- La ground truth de 9 cas est suffisante pour le dev, pas pour la prod
- Le feedback loop (client qui répond, comptable qui valide) n'est pas implémenté

**Comment le dire à l'oral :**
*"C'est un prototype fonctionnel de démonstration. En production les tools
seraient branchés sur le MCP Dougs, la ground truth serait enrichie à 50+ cas,
et un shadow mode précéderait tout déploiement."*

---

## 19. MCP — MODEL CONTEXT PROTOCOL

Protocole créé par Anthropic — "traducteur universel" entre le LLM et les APIs externes.

```
Sans MCP : agent → code custom → API Dougs (1 connecteur par système)
Avec MCP : agent → MCP Dougs  → API Dougs (même protocole pour tout)
```

Dans le projet : les tools lisent des JSON locaux.
En production : les tools appelleraient le serveur MCP Dougs → vraie base de données.
Le reste du code ne change pas.

---

## 20. ARGUMENTAIRE ORAL — APPROCHE PROJET

1. **Analyse du problème avant de coder** — cadrage métier, règles comptables, risques
2. **Pensé comme un projet ML** — baseline simple, identifier les limites, itérer
3. **Simple et modulaire** — 1 agent = 1 tâche, facile à débugger et remplacer
4. **Robuste** — checkpoint, retry backoff, fallback automatique
5. **Économe en ressources** — 2 LLM max, 2 workers, singletons
6. **Dynamique** — seuils, modèle, prompt version dans le YAML
7. **Traçable** — Neon DB pour chaque décision, chaque tool, chaque run
8. **Évaluable et surveillé** — pipeline eval + alerte Slack si dégradation
9. **Prompts versionnés** — rollback possible, comparaison entre versions
10. **RAG statique assumé** — règles stables, faible volume, pas de sur-ingénierie
11. **Tests ciblés** — uniquement sur le code déterministe

**Ce que tu ne peux pas faire mais que tu assumes :**
*"Je ne suis pas développeur Python de formation. J'ai utilisé Claude Code
comme outil d'implémentation. Les choix d'architecture sont les miens —
je peux défendre chaque décision, pas nécessairement écrire tout de zéro."*
