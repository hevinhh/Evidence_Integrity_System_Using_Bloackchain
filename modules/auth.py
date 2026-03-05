import os
import json
import hashlib
import secrets
from datetime import datetime
from config import AUTH_FILE, DATA_DIR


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
        # Migrate old single-account format: upgrade file on disk immediately
        # so subsequent create_user calls append correctly instead of overwriting.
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
            _save_accounts(migrated)   # write new format to disk right away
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
    Create a new account. Returns the plaintext recovery key (show once).
    First account ever gets role='admin'; all subsequent get role='user'.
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
    return recovery_key


def verify_login(username: str, password: str) -> bool:
    accounts = _load_accounts()
    account  = accounts.get(username)
    if not account:
        return False
    return hash_with_salt(password, account["salt"]) == account["password_hash"]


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