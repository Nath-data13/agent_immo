import os
import psycopg2
from dotenv import load_dotenv
from logger import init_db, import_source_data

load_dotenv()

try:
    conn = psycopg2.connect(os.getenv("DATABASE_URL"))
    cur = conn.cursor()
    
    print("1. Suppression totale des anciennes tables (runs, operations, etc)...")
    cur.execute("DROP TABLE IF EXISTS run_decisions, run_operations, runs, source_operations CASCADE;")
    conn.commit()
    cur.close()
    conn.close()
    
    print("2. Recréation des tables avec la nouvelle structure (sans les 3 colonnes)...")
    init_db()
    
    print("3. Réimportation des données comptables sources...")
    import_source_data()
    
    print("✅ Base de données NeonDB toute propre et prête (anciennes données effacées) !")
except Exception as e:
    print(f"❌ Erreur: {e}")
