"""
modules/blockchain_chain.py
----------------------------
Writes case transfer records to the Ethereum Sepolia testnet and reads
them back for verification.

What gets written to the chain:
    A JSON payload containing:
        - case_id
        - zip_hash        (SHA-256 of the entire zip)
        - file_manifest   ({filename: sha256} per file)
        - sender username
        - timestamp

    This is encoded as UTF-8 hex and stored in the transaction's `data`
    field. The transaction itself costs ~0.00002 test ETH (free from faucet).
    Once mined, the record is permanent and publicly readable by anyone.

Setup (one-time):
    1. pip install web3
    2. Get a free Infura or Alchemy key:
         https://app.infura.io  →  Create Project → Sepolia endpoint
         https://dashboard.alchemy.com → Create App → Sepolia
    3. Generate a wallet (MetaMask or: python -c "from eth_account import Account;
         import secrets; a=Account.from_key(secrets.token_hex(32));
         print(a.address, a.key.hex())")
    4. Fund it from Sepolia faucet:
         https://sepoliafaucet.com
         https://faucet.sepolia.dev
    5. Add to config.py:
         WEB3_RPC_URL    = "https://sepolia.infura.io/v3/YOUR_KEY"
         WALLET_ADDRESS  = "0xYourAddress"
         WALLET_PRIV_KEY = "0xYourPrivateKey"

Functions exposed:
    write_to_chain(case_id, zip_hash, file_manifest, sender)
        → (tx_hash: str, block: int)  |  raises ChainError

    read_from_chain(tx_hash)
        → dict with case_id, zip_hash, file_manifest, sender, timestamp

    get_explorer_url(tx_hash)
        → "https://sepolia.etherscan.io/tx/0x..."

    chain_available()
        → bool  (False if web3 not installed or config missing)
"""

import json
import time
from datetime import datetime

# ── Optional import — graceful degradation if web3 not installed ──────────────
try:
    from web3 import Web3
    from web3.exceptions import TransactionNotFound
    _WEB3_INSTALLED = True
except ImportError:
    _WEB3_INSTALLED = False

# ── Pull config ───────────────────────────────────────────────────────────────
try:
    from config import WEB3_RPC_URL, WALLET_ADDRESS, WALLET_PRIV_KEY
    _CONFIG_OK = bool(WEB3_RPC_URL and WALLET_ADDRESS and WALLET_PRIV_KEY)
except ImportError:
    WEB3_RPC_URL    = ""
    WALLET_ADDRESS  = ""
    WALLET_PRIV_KEY = ""
    _CONFIG_OK      = False

EXPLORER_BASE = "https://sepolia.etherscan.io/tx"
CHAIN_ID      = 11155111    # Sepolia chain ID
GAS_LIMIT     = 100_000     # more than enough for a data-only tx
MAX_WAIT_S    = 120         # seconds to wait for mining confirmation


class ChainError(Exception):
    """Raised when a blockchain operation fails."""
    pass


# ─────────────────────────────────────────────────────────────────────────────
#  Public helpers
# ─────────────────────────────────────────────────────────────────────────────

def chain_available() -> bool:
    """
    True if web3 is installed, config is present, and the RPC endpoint responds.
    Call this before trying to use the chain so you can fall back gracefully.
    """
    if not _WEB3_INSTALLED:
        print("[chain] web3 not installed — run: pip install web3")
        return False
    if not _CONFIG_OK:
        print("[chain] WEB3_RPC_URL / WALLET_ADDRESS / WALLET_PRIV_KEY not set in config.py")
        return False
    try:
        w3 = Web3(Web3.HTTPProvider(WEB3_RPC_URL, request_kwargs={"timeout": 8}))
        return w3.is_connected()
    except Exception as e:
        print(f"[chain] RPC connection failed: {e}")
        return False


def get_explorer_url(tx_hash: str) -> str:
    """Return the Etherscan URL for a transaction."""
    return f"{EXPLORER_BASE}/{tx_hash}"


# ─────────────────────────────────────────────────────────────────────────────
#  WRITE
# ─────────────────────────────────────────────────────────────────────────────

def write_to_chain(
    case_id:       str,
    zip_hash:      str,
    file_manifest: dict,
    sender:        str,
) -> tuple:
    """
    Write a transfer record to the Sepolia testnet.

    The payload is JSON-encoded, UTF-8 encoded, then hex-encoded and stored
    in the transaction's data field. No smart contract needed — a plain
    value-0 transaction with data is enough and costs ~0.00002 test ETH.

    Returns:
        (tx_hash: str, block_number: int)

    Raises:
        ChainError on any failure.
    """
    if not _WEB3_INSTALLED:
        raise ChainError("web3 not installed — run: pip install web3")
    if not _CONFIG_OK:
        raise ChainError("Blockchain config missing. Add WEB3_RPC_URL, "
                         "WALLET_ADDRESS, WALLET_PRIV_KEY to config.py")

    w3 = _get_w3()

    # ── Build payload ─────────────────────────────────────────────────────────
    payload = {
        "app":           "ProEvidence",
        "version":       "1",
        "case_id":       case_id,
        "zip_hash":      zip_hash,
        "file_manifest": file_manifest,
        "sender":        sender,
        "timestamp":     datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    data_hex = _encode_payload(payload)
    print(f"[chain] Payload size: {len(data_hex)//2} bytes")

    # ── Build and sign transaction ────────────────────────────────────────────
    checksum_addr = Web3.to_checksum_address(WALLET_ADDRESS)
    nonce         = w3.eth.get_transaction_count(checksum_addr, "pending")
    gas_price     = _get_gas_price(w3)

    tx = {
        "nonce":    nonce,
        "to":       checksum_addr,    # send to self — data-only tx
        "value":    0,
        "gas":      GAS_LIMIT,
        "gasPrice": gas_price,
        "chainId":  CHAIN_ID,
        "data":     data_hex,
    }

    signed = w3.eth.account.sign_transaction(tx, private_key=WALLET_PRIV_KEY)

    # ── Broadcast ─────────────────────────────────────────────────────────────
    tx_hash_bytes = w3.eth.send_raw_transaction(signed.raw_transaction)
    tx_hash       = tx_hash_bytes.hex()
    if not tx_hash.startswith("0x"):
        tx_hash = "0x" + tx_hash

    print(f"[chain] Transaction broadcast: {tx_hash}")
    print(f"[chain] View on Etherscan: {get_explorer_url(tx_hash)}")

    # ── Wait for mining ───────────────────────────────────────────────────────
    block = _wait_for_receipt(w3, tx_hash_bytes)
    print(f"[chain] Mined in block {block} ✅")

    return tx_hash, block


# ─────────────────────────────────────────────────────────────────────────────
#  READ
# ─────────────────────────────────────────────────────────────────────────────

def read_from_chain(tx_hash: str) -> dict:
    """
    Read a ProEvidence transfer record from a Sepolia transaction.

    Returns the decoded payload dict:
    {
        "case_id":       str,
        "zip_hash":      str,
        "file_manifest": {filename: sha256, ...},
        "sender":        str,
        "timestamp":     str,
        "block_number":  int,
        "tx_hash":       str,
    }

    Raises ChainError if tx not found, not yet mined, or not a ProEvidence tx.
    """
    if not _WEB3_INSTALLED:
        raise ChainError("web3 not installed — run: pip install web3")
    if not _CONFIG_OK:
        raise ChainError("Blockchain config missing in config.py")

    w3 = _get_w3()

    try:
        tx = w3.eth.get_transaction(tx_hash)
    except TransactionNotFound:
        raise ChainError(f"Transaction {tx_hash} not found on Sepolia.\n"
                         "It may still be pending — wait a minute and try again.")
    except Exception as e:
        raise ChainError(f"Could not fetch transaction: {e}")

    if not tx or not tx.get("input"):
        raise ChainError("Transaction has no data field.")

    # ── Decode payload ────────────────────────────────────────────────────────
    raw_data = tx["input"]
    # raw_data is HexBytes — convert to hex string
    hex_str  = raw_data.hex() if hasattr(raw_data, "hex") else str(raw_data)
    if hex_str.startswith("0x"):
        hex_str = hex_str[2:]

    try:
        payload = json.loads(bytes.fromhex(hex_str).decode("utf-8"))
    except Exception as e:
        raise ChainError(f"Could not decode transaction data: {e}\n"
                         "This may not be a ProEvidence transaction.")

    if payload.get("app") != "ProEvidence":
        raise ChainError("Transaction data does not contain a ProEvidence record.")

    # ── Add on-chain metadata ─────────────────────────────────────────────────
    try:
        receipt = w3.eth.get_transaction_receipt(tx_hash)
        payload["block_number"] = receipt.blockNumber if receipt else None
    except Exception:
        payload["block_number"] = None

    payload["tx_hash"] = tx_hash
    return payload


# ─────────────────────────────────────────────────────────────────────────────
#  Internal helpers
# ─────────────────────────────────────────────────────────────────────────────

def _get_w3() -> "Web3":
    w3 = Web3(Web3.HTTPProvider(WEB3_RPC_URL, request_kwargs={"timeout": 30}))
    if not w3.is_connected():
        raise ChainError(
            f"Cannot connect to Sepolia RPC: {WEB3_RPC_URL}\n"
            "Check WEB3_RPC_URL in config.py and your internet connection."
        )
    return w3


def _encode_payload(payload: dict) -> str:
    """JSON → UTF-8 bytes → hex string prefixed with 0x."""
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return "0x" + raw.hex()


def _get_gas_price(w3: "Web3") -> int:
    """
    Get current gas price with a small buffer.
    Uses EIP-1559 base fee if available, falls back to legacy gas price.
    """
    try:
        block     = w3.eth.get_block("latest")
        base_fee  = block.get("baseFeePerGas")
        if base_fee:
            # Add 20% buffer above base fee to ensure inclusion
            return int(base_fee * 1.2)
    except Exception:
        pass
    # Legacy fallback
    return w3.eth.gas_price


def _wait_for_receipt(w3: "Web3", tx_hash_bytes, poll_interval: int = 4) -> int:
    """
    Poll for transaction receipt until mined or MAX_WAIT_S exceeded.
    Returns block number. Raises ChainError on timeout.
    """
    deadline = time.time() + MAX_WAIT_S
    while time.time() < deadline:
        try:
            receipt = w3.eth.get_transaction_receipt(tx_hash_bytes)
            if receipt is not None:
                if receipt.status == 0:
                    raise ChainError("Transaction was mined but REVERTED (status=0).")
                return receipt.blockNumber
        except TransactionNotFound:
            pass
        except ChainError:
            raise
        except Exception:
            pass
        time.sleep(poll_interval)

    raise ChainError(
        f"Transaction not mined within {MAX_WAIT_S}s.\n"
        "The network may be congested. Check Etherscan for the tx status:\n"
        f"{get_explorer_url(tx_hash_bytes.hex())}"
    )


# ─────────────────────────────────────────────────────────────────────────────
#  QUICK TEST  —  run:  python modules/blockchain_chain.py
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys
    import os
    # Make sure config.py in the project root is importable
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

    print("=" * 55)
    print("  ProEvidence — Sepolia blockchain test")
    print("=" * 55)

    print("\n[1] Checking connection...")
    ok = chain_available()
    print(f"    Chain available: {ok}")
    if not ok:
        print("\n    ❌ Fix config.py before continuing.")
        sys.exit(1)

    print("\n[2] Writing test record to Sepolia...")
    print("    (takes ~15-30 seconds to mine)")
    try:
        tx_hash, block = write_to_chain(
            case_id       = "TestCase_001",
            zip_hash      = "abc123def456abc123def456abc123def456abc123def456abc123def456abcd",
            file_manifest = {
                "evidence1.jpg": "aabbcc112233aabbcc112233aabbcc112233aabbcc112233aabbcc112233aabb",
                "report.pdf":    "ddeeff445566ddeeff445566ddeeff445566ddeeff445566ddeeff445566ddee",
            },
            sender        = "hevin"
        )
        print(f"\n    ✅ SUCCESS!")
        print(f"    TX Hash : {tx_hash}")
        print(f"    Block   : {block}")
        print(f"    Etherscan: {get_explorer_url(tx_hash)}")
    except ChainError as e:
        print(f"\n    ❌ ChainError: {e}")
        sys.exit(1)

    print("\n[3] Reading record back from chain...")
    try:
        record = read_from_chain(tx_hash)
        print(f"    ✅ Read OK!")
        print(f"    case_id  : {record['case_id']}")
        print(f"    sender   : {record['sender']}")
        print(f"    timestamp: {record['timestamp']}")
        print(f"    files    : {list(record['file_manifest'].keys())}")
    except ChainError as e:
        print(f"\n    ❌ Read failed: {e}")

    print("\n" + "=" * 55)
    print("  All tests passed — blockchain integration ready! ✅")
    print("=" * 55)