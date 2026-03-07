import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DATA_DIR        = os.path.join(BASE_DIR, "data")
KEY_DIR         = os.path.join(DATA_DIR, "keys")
BLOCKCHAIN_FILE = os.path.join(DATA_DIR, "blockchain.json")
AUTH_FILE       = os.path.join(DATA_DIR, "auth.json")
VAULT_DIR       = os.path.join(BASE_DIR, "vault")

# ── MongoDB (used for cross-machine case sharing) ─────────────────────────────
MONGO_URI     = "mongodb+srv://hevin23cs:Hevin2487@cluster0.jxvov.mongodb.net/?retryWrites=true&w=majority&appName=Cluster0"
MONGO_DB_NAME = "proevidence"

# ── Sepolia testnet (used for on-chain hash verification) ─────────────────────
WEB3_RPC_URL    = "https://eth-sepolia.g.alchemy.com/v2/9DXx4jZ_9gjugs2MqKQnn"
WALLET_ADDRESS  = "0xa1EaCb2025619076b8745CEd36a37B1D21B1ee20"   # ← fill in after Part 2
WALLET_PRIV_KEY = "0x3ba036ecfe746b0a383595e44428d3da9c301a7999b094794c19273c7a1fd2c3"   # ← fill in after Part 2