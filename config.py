import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DATA_DIR = os.path.join(BASE_DIR, "data")
KEY_DIR = os.path.join(DATA_DIR, "keys")
BLOCKCHAIN_FILE = os.path.join(DATA_DIR, "blockchain.json")
AUTH_FILE = os.path.join(DATA_DIR, "auth.json")
VAULT_DIR = os.path.join(BASE_DIR, "vault")