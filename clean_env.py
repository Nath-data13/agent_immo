import os
from pathlib import Path

root = Path(__file__).parent

# Dossiers à vider
dossiers_a_vider = [
    root / "eval" / "outputs",
    root / "eval" / "results",
]

# Fichiers Mock des Outils (Tout ce que l'agent a "simulé")
fichiers_data_a_supprimer = [
    root / "data" / "alerte.json",
    root / "data" / "messages_sent.json",
    root / "data" / "operation_update.json",
    root / "data" / "split_file.json",
    root / "data" / "tache_completee.json",
]

print("--- NETTOYAGE DES ANCIENS RUNS ET EVALUATIONS ---")
for dossier in dossiers_a_vider:
    if dossier.exists():
        for fichier in dossier.glob("*.json"):
            fichier.unlink()
            print(f"🗑️ Supprimé : {fichier.relative_to(root)}")

print("\n--- NETTOYAGE DES FAUSSES ACTIONS ENREGISTRÉES DANS DATA ---")
for fichier in fichiers_data_a_supprimer:
    if fichier.exists():
        fichier.unlink()
        print(f"🗑️ Supprimé : {fichier.relative_to(root)}")

print("\n✅ Paille de fer passée ! L'environnement est prêt pour de nouveaux tests propres.")
