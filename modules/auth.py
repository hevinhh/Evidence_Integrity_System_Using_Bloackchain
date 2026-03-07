import os
import json
import hashlib
import secrets
from datetime import datetime
from config import AUTH_FILE, DATA_DIR


def _try_register_mongo(username: str):
    """
    Attempt to register/refresh username in MongoDB.
    Called immediately on create_user and verify_login.
    Errors are printed but never crash the app.
    """
    try:
        from modules.mongodb_client import register_user_online
        result = register_user_online(username)
        if result:
            print(f"[MongoDB] ✅ '{username}' synced to Atlas.")
        else:
            print(f"[MongoDB] ⚠  register_user_online returned False for '{username}'.")
    except Exception as e:
        print(f"[MongoDB] ⚠  Could not sync '{username}' to Atlas: {e}")


def hash_with_salt(password, salt):
    return hashlib.sha256((password + salt).encode()).hexdigest()


def setup_auth():
    os.makedirs(DATA_DIR, exist_ok=True)
    if os.path.exists(AUTH_FILE):
        return None
    return True


def _load_accounts() -> dict:
    if not os.path.exists(AUTH_FILE):
        return {}
    try:
        with open(AUTH_FILE, "r") as f:
            data = json.load(f)
        # Migrate old single-account format
        if "username" in data and "accounts" not in data:
            username = data["username"]
            migrated = {
                username: {
                    "salt":          data["salt"],
                    "password_hash": data["password_hash"],
                    "recovery_hash": data["recovery_hash"],
                    "created_at":    "migrated",
                    "role":          "admin",
                }
            }
            _save_accounts(migrated)
            return migrated
        return data.get("accounts", {})
    except Exception:
        return {}


def _save_accounts(accounts: dict) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(AUTH_FILE, "w") as f:
        json.dump({"accounts": accounts}, f, indent=4)


def list_usernames() -> list:
    return list(_load_accounts().keys())


def user_exists(username: str) -> bool:
    return username in _load_accounts()


def create_user(username: str, password: str) -> str:
    """
    Create a new local account AND immediately sync to MongoDB.
    Returns the plaintext recovery key (show once).
    First account gets role='admin'; all subsequent get role='user'.
    Raises ValueError if username already taken.
    """
    accounts = _load_accounts()
    if username in accounts:
        raise ValueError(f"Username '{username}' is already taken.")

    salt          = secrets.token_hex(16)
    password_hash = hash_with_salt(password, salt)
    recovery_key  = secrets.token_hex(16)
    recovery_hash = hashlib.sha256(recovery_key.encode()).hexdigest()
    role          = "admin" if not accounts else "user"

    accounts[username] = {
        "salt":          salt,
        "password_hash": password_hash,
        "recovery_hash": recovery_hash,
        "created_at":    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "role":          role,
    }
    _save_accounts(accounts)

    # ── Immediately sync new user to MongoDB Atlas ───────────────────────────
    _try_register_mongo(username)

    return recovery_key


def verify_login(username: str, password: str) -> bool:
    """
    Verify credentials. On success, refresh the user in MongoDB
    so accounts created before MongoDB was added get picked up automatically.
    """
    accounts = _load_accounts()
    account  = accounts.get(username)
    if not account:
        return False
    ok = hash_with_salt(password, account["salt"]) == account["password_hash"]
    if ok:
        # Refresh on every login — ensures even old accounts get synced
        _try_register_mongo(username)
    return ok


def get_account_info(username: str) -> dict:
    account = _load_accounts().get(username)
    if not account:
        return {}
    return {
        "username":   username,
        "created_at": account.get("created_at", "Unknown"),
        "role":       account.get("role", "user"),
    }


def reset_password_with_recovery(username: str, recovery_key: str, new_password: str) -> bool:
    accounts = _load_accounts()
    account  = accounts.get(username)
    if not account:
        return False
    if hashlib.sha256(recovery_key.encode()).hexdigest() != account["recovery_hash"]:
        return False
    account["salt"]          = secrets.token_hex(16)
    account["password_hash"] = hash_with_salt(new_password, account["salt"])
    _save_accounts(accounts)
    return True


def delete_user(username: str) -> bool:
    accounts = _load_accounts()
    if username not in accounts:
        return False
    del accounts[username]
    _save_accounts(accounts)
    return True