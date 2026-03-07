"""
modules/mongodb_client.py
--------------------------
Handles all MongoDB operations for the ProEvidence Vault transfer system.

MongoDB now stores a POINTER to the blockchain, not the hash itself:
    tx_hash      → Sepolia transaction ID where the real hashes live
    block_number → which block it was mined in (for quick reference)

The actual zip_hash and file_manifest live on the Sepolia testnet.
MongoDB being compromised cannot fake or alter the hashes — those are
immutable on-chain.

Transfer record shape:
{
    transfer_id:     "8-byte hex",
    sender:          "alice",
    receiver:        "bob",
    case_id:         "Smith_2024-001",
    file_url:        "https://file.io/xxxxx",   ← zip location

    tx_hash:         "0xabc123...",             ← Sepolia tx (holds zip_hash + manifest)
    block_number:    5821043,                   ← which block it was mined in

    status:          "pending"|"hash_sent"|"confirmed"|"tampered",
    sent_at:         "2026-03-06 12:05:00",

    confirmed_hash:  null,   ← receiver's computed zip hash (filled after download)
    file_results:    null,   ← receiver's per-file results  (filled after extract)
    finalized_at:    null,
}
"""

import secrets
from datetime import datetime

from pymongo import MongoClient
from pymongo.errors import ConnectionFailure, ServerSelectionTimeoutError

try:
    from config import MONGO_URI
except ImportError:
    MONGO_URI = ""

try:
    from config import MONGO_DB_NAME
except ImportError:
    MONGO_DB_NAME = "proevidence"


def _get_db():
    client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
    client.admin.command("ping")
    return client[MONGO_DB_NAME]


# ═══════════════════════════════════════════════════════════════════════════════
#  CONNECTIVITY CHECK
# ═══════════════════════════════════════════════════════════════════════════════

def check_connection() -> tuple:
    """Returns (True, "Connected") or (False, error_message)."""
    try:
        _get_db()
        return True, "Connected"
    except ServerSelectionTimeoutError:
        return False, "MongoDB unreachable — check your connection or MONGO_URI"
    except ConnectionFailure as e:
        return False, f"Connection failed: {e}"
    except Exception as e:
        return False, str(e)


# ═══════════════════════════════════════════════════════════════════════════════
#  USER REGISTRY
# ═══════════════════════════════════════════════════════════════════════════════

def register_user_online(username: str) -> bool:
    """Register or refresh a username. Safe to call on every login."""
    try:
        db = _get_db()
        db.users.update_one(
            {"username": username},
            {
                "$set": {"last_seen": datetime.now().strftime("%Y-%m-%d %H:%M:%S")},
                "$setOnInsert": {
                    "username":          username,
                    "registered_at":     datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "pending_transfers": [],
                },
            },
            upsert=True,
        )
        return True
    except Exception as e:
        print(f"[MongoDB] register_user_online failed: {e}")
        return False


ensure_user_in_mongo = register_user_online


def get_all_online_usernames(exclude: str = "") -> list:
    try:
        db    = _get_db()
        query = {"username": {"$ne": exclude}} if exclude else {}
        return [d["username"] for d in db.users.find(query, {"username": 1, "_id": 0})]
    except Exception as e:
        print(f"[MongoDB] get_all_online_usernames failed: {e}")
        return []


def receiver_exists(username: str) -> bool:
    try:
        db = _get_db()
        return db.users.count_documents({"username": username}, limit=1) > 0
    except Exception:
        return False


# ═══════════════════════════════════════════════════════════════════════════════
#  SENDING
# ═══════════════════════════════════════════════════════════════════════════════

def send_transfer(
    sender:       str,
    receiver:     str,
    case_id:      str,
    file_url:     str,
    tx_hash:      str,      # Sepolia transaction hash (holds zip_hash + manifest)
    block_number: int,      # block it was mined in
) -> str | None:
    """
    Push a transfer record into the receiver's pending_transfers array.
    Returns transfer_id on success, None on failure.

    tx_hash points to the Sepolia transaction where zip_hash and
    file_manifest are permanently stored. The receiver reads those
    values from the chain, not from this MongoDB record.
    """
    if not receiver_exists(receiver):
        print(f"[MongoDB] Receiver '{receiver}' not found.")
        return None
    try:
        db          = _get_db()
        transfer_id = secrets.token_hex(8)
        record      = {
            "transfer_id":    transfer_id,
            "sender":         sender,
            "case_id":        case_id,
            "file_url":       file_url,

            # Blockchain pointer — hashes live here, not in MongoDB
            "tx_hash":        tx_hash,
            "block_number":   block_number,

            "status":         "pending",
            "sent_at":        datetime.now().strftime("%Y-%m-%d %H:%M:%S"),

            # Filled by receiver after download + extraction
            "confirmed_hash": None,
            "file_results":   None,
            "finalized_at":   None,
        }
        result = db.users.update_one(
            {"username": receiver},
            {"$push": {"pending_transfers": record}},
        )
        if result.modified_count == 0:
            print(f"[MongoDB] send_transfer: receiver '{receiver}' not found.")
            return None
        return transfer_id
    except Exception as e:
        print(f"[MongoDB] send_transfer failed: {e}")
        return None


# ═══════════════════════════════════════════════════════════════════════════════
#  RECEIVING
# ═══════════════════════════════════════════════════════════════════════════════

def get_pending_transfers(username: str) -> list:
    """Return all pending transfers for this user."""
    try:
        db  = _get_db()
        doc = db.users.find_one({"username": username}, {"pending_transfers": 1})
        if not doc:
            return []
        return [t for t in doc.get("pending_transfers", [])
                if t.get("status") in ("pending", "hash_sent", "confirmed", "tampered")]
    except Exception as e:
        print(f"[MongoDB] get_pending_transfers failed: {e}")
        return []


def mark_transfer_accepted(
    receiver:       str,
    transfer_id:    str,
    confirmed_hash: str,    # receiver's computed zip hash
    file_results:   dict,   # {filename: "ok"|"corrupted"|"missing"}
) -> bool:
    """
    Receiver writes back their computed zip hash and per-file results.
    Status advances to 'hash_sent' so sender can poll and finalize.
    """
    try:
        db = _get_db()
        db.users.update_one(
            {
                "username":                          receiver,
                "pending_transfers.transfer_id":     transfer_id,
            },
            {
                "$set": {
                    "pending_transfers.$.status":         "hash_sent",
                    "pending_transfers.$.confirmed_hash": confirmed_hash,
                    "pending_transfers.$.file_results":   file_results,
                    "pending_transfers.$.accepted_at":    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                }
            },
        )
        return True
    except Exception as e:
        print(f"[MongoDB] mark_transfer_accepted failed: {e}")
        return False


# ═══════════════════════════════════════════════════════════════════════════════
#  SENDER CONFIRMATION POLLING
# ═══════════════════════════════════════════════════════════════════════════════

def get_sent_transfers(sender: str) -> list:
    """Return all transfers sent by this user, with 'receiver' key added."""
    try:
        db      = _get_db()
        results = []
        for doc in db.users.find(
            {"pending_transfers.sender": sender},
            {"username": 1, "pending_transfers": 1},
        ):
            for t in doc.get("pending_transfers", []):
                if t.get("sender") == sender:
                    results.append({**t, "receiver": doc["username"]})
        return results
    except Exception as e:
        print(f"[MongoDB] get_sent_transfers failed: {e}")
        return []


def get_transfers_awaiting_confirm(sender: str) -> list:
    all_sent = get_sent_transfers(sender)
    return [t for t in all_sent if t.get("status") == "hash_sent"]


def finalize_transfer(
    receiver:    str,
    transfer_id: str,
    status:      str,   # "confirmed" or "tampered"
) -> bool:
    if status not in ("confirmed", "tampered"):
        raise ValueError("status must be 'confirmed' or 'tampered'")
    try:
        db = _get_db()
        db.users.update_one(
            {
                "username":                          receiver,
                "pending_transfers.transfer_id":     transfer_id,
            },
            {
                "$set": {
                    "pending_transfers.$.status":       status,
                    "pending_transfers.$.finalized_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                }
            },
        )
        return True
    except Exception as e:
        print(f"[MongoDB] finalize_transfer failed: {e}")
        return False