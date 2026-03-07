# config.py
# Add the two MongoDB lines below to your existing config.py.
# Everything else stays exactly as it was.

import os

# ── Existing settings (keep yours) ───────────────────────────────────────────
BASE_DIR  = os.path.dirname(os.path.abspath(__file__))
DATA_DIR  = os.path.join(BASE_DIR, "data")
VAULT_DIR = os.path.join(DATA_DIR, "vault")
AUTH_FILE = os.path.join(DATA_DIR, "accounts.json")

# ── ADD THESE TWO LINES ───────────────────────────────────────────────────────
# Paste your full Atlas connection string here.
# Format:  mongodb+srv://<user>:<password>@<cluster>.mongodb.net/?retryWrites=true&w=majority
MONGO_URI     = "mongodb+srv://YOUR_USER:YOUR_PASSWORD@YOUR_CLUSTER.mongodb.net/?retryWrites=true&w=majority"
MONGO_DB_NAME = "proevidence"
