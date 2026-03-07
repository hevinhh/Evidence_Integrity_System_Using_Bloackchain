"""
modules/transfer.py
--------------------
Handles zip creation, SHA-256 hashing, Sepolia chain write, upload,
and download + extraction with two-level verification.

Flow (sender):
    create_case_zip()     → zip_path, zip_hash, file_manifest
    write_to_chain()      → tx_hash, block_number     (blockchain_chain.py)
    upload_to_fileio()    → file_url
    send_transfer()       → transfer_id               (mongodb_client.py)

Flow (receiver):
    download_and_verify() → reads zip_hash + manifest FROM CHAIN via tx_hash
                            Level 1: zip hash check
                            Level 2: per-file hash check

Two-level verification:
  Level 1 — zip hash    : was the zip corrupted/tampered in transit?
  Level 2 — file hashes : which specific file is corrupted/missing?

Functions exposed:
    create_case_zip(case_path, case_id)
        → (zip_path, zip_hash, file_manifest) | (None, None, None)

    upload_to_fileio(zip_path)
        → (url, error_log)

    cleanup_zip(zip_path)
        → None

    download_and_verify(file_url, tx_hash, vault, case_id, blockchain, progress_cb)
        → (zip_ok, file_results, computed_zip_hash, message)
"""

import os
import re
import zipfile
import hashlib
import tempfile
import shutil
import requests
from datetime import datetime


UPLOAD_TIMEOUT   = 180
DOWNLOAD_TIMEOUT = 180
CHUNK_SIZE       = 65536


# ═══════════════════════════════════════════════════════════════════════════════
#  ZIP + HASH  (Level 1 + Level 2 built here)
# ═══════════════════════════════════════════════════════════════════════════════

def create_case_zip(case_path: str, case_id: str) -> tuple:
    """
    Zip all evidence files and compute two levels of hashes:

      Level 1 — zip_hash      : SHA-256 of the entire zip file
      Level 2 — file_manifest : {filename: SHA-256} for every file BEFORE zipping

    The manifest is computed on the original files, not on the zipped versions,
    so the receiver can hash their extracted files and compare directly.

    Returns (zip_path, zip_hash, file_manifest) on success.
    Returns (None, None, None) on failure.
    """
    try:
        tmp_dir  = tempfile.mkdtemp()
        safe_id  = re.sub(r'[^\w\-]', '_', case_id)[:60]
        zip_path = os.path.join(tmp_dir, f"{safe_id}_share.zip")

        SKIP_EXTENSIONS = {".json"}
        SKIP_PREFIXES   = (".", "_")

        # ── Collect files and build manifest BEFORE zipping ───────────────────
        # We hash the original files so the receiver can hash their extracted
        # copies and compare — no zip overhead in the comparison.
        file_manifest = {}
        files_to_zip  = []

        for fname in os.listdir(case_path):
            if fname.startswith(SKIP_PREFIXES):
                continue
            if os.path.splitext(fname)[1].lower() in SKIP_EXTENSIONS:
                continue
            full = os.path.join(case_path, fname)
            if os.path.isfile(full):
                file_manifest[fname] = _hash_file(full)   # hash original file
                files_to_zip.append((full, fname))

        if not files_to_zip:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            return None, None, None

        # ── Build zip ─────────────────────────────────────────────────────────
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for full, fname in files_to_zip:
                zf.write(full, arcname=fname)

        # ── Hash the completed zip (Level 1) ──────────────────────────────────
        zip_hash = _hash_file(zip_path)
        size     = os.path.getsize(zip_path)

        print(f"[transfer] Zipped {len(files_to_zip)} file(s) → {_fmt_size(size)}")
        print(f"[transfer] Zip hash: {zip_hash[:16]}…")
        print(f"[transfer] Manifest: {list(file_manifest.keys())}")

        return zip_path, zip_hash, file_manifest

    except Exception as e:
        print(f"[transfer] create_case_zip failed: {e}")
        return None, None, None


def _hash_file(path: str) -> str:
    """Return SHA-256 hex digest of a file."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(CHUNK_SIZE), b""):
            h.update(chunk)
    return h.hexdigest()


def _fmt_size(b: int) -> str:
    if b >= 1_073_741_824: return f"{b/1_073_741_824:.1f} GB"
    if b >= 1_048_576:     return f"{b/1_048_576:.1f} MB"
    if b >= 1024:          return f"{b/1024:.0f} KB"
    return f"{b} B"


# ═══════════════════════════════════════════════════════════════════════════════
#  UPLOAD  (file.io → 0x0.st → tmpfiles.org)
# ═══════════════════════════════════════════════════════════════════════════════

def upload_to_fileio(zip_path: str) -> tuple:
    """
    Try three upload providers in order. Returns (url, error_log).
      - On success: (url_string, "")
      - On failure: (None, detailed_error_string)
    """
    log = []

    # ── 1. file.io ────────────────────────────────────────────────────────────
    try:
        fname = os.path.basename(zip_path)
        size  = os.path.getsize(zip_path)
        log.append(f"file.io — uploading {_fmt_size(size)}…")

        with open(zip_path, "rb") as f:
            resp = requests.post(
                "https://file.io",
                files={"file": (fname, f, "application/zip")},
                data={"expires": "7d", "maxDownloads": "1", "autoDelete": "true"},
                timeout=UPLOAD_TIMEOUT,
                headers={"Accept": "application/json"},
            )

        log.append(f"file.io HTTP {resp.status_code}: {resp.text[:200]}")

        if resp.status_code in (200, 201):
            try:
                data = resp.json()
                link = data.get("link") or data.get("url") or data.get("key")
                if data.get("success") and link:
                    if not link.startswith("http"):
                        link = f"https://file.io/{link}"
                    print(f"[transfer] file.io OK → {link}")
                    return link, ""
                log.append(f"file.io success=false or no link: {data}")
            except Exception as je:
                log.append(f"file.io JSON parse error: {je}")

    except requests.exceptions.ConnectionError as e:
        log.append(f"file.io ConnectionError: {e}")
    except requests.exceptions.Timeout:
        log.append("file.io timed out after 180s")
    except Exception as e:
        log.append(f"file.io error: {type(e).__name__}: {e}")

    # ── 2. 0x0.st ─────────────────────────────────────────────────────────────
    try:
        fname = os.path.basename(zip_path)
        log.append("0x0.st — uploading…")

        with open(zip_path, "rb") as f:
            resp = requests.post(
                "https://0x0.st",
                files={"file": (fname, f, "application/zip")},
                timeout=UPLOAD_TIMEOUT,
            )

        log.append(f"0x0.st HTTP {resp.status_code}: {resp.text[:200]}")

        if resp.status_code == 200:
            url = resp.text.strip()
            if url.startswith("http"):
                print(f"[transfer] 0x0.st OK → {url}")
                return url, ""
            log.append(f"0x0.st 200 but no URL: '{url}'")

    except requests.exceptions.ConnectionError as e:
        log.append(f"0x0.st ConnectionError: {e}")
    except requests.exceptions.Timeout:
        log.append("0x0.st timed out")
    except Exception as e:
        log.append(f"0x0.st error: {type(e).__name__}: {e}")

    # ── 3. tmpfiles.org ───────────────────────────────────────────────────────
    try:
        fname = os.path.basename(zip_path)
        log.append("tmpfiles.org — uploading…")

        with open(zip_path, "rb") as f:
            resp = requests.post(
                "https://tmpfiles.org/api/v1/upload",
                files={"file": (fname, f, "application/zip")},
                timeout=UPLOAD_TIMEOUT,
            )

        log.append(f"tmpfiles.org HTTP {resp.status_code}: {resp.text[:200]}")

        if resp.status_code == 200:
            try:
                data   = resp.json()
                url    = data.get("data", {}).get("url", "")
                if url:
                    direct = url.replace("tmpfiles.org/", "tmpfiles.org/dl/")
                    if not direct.startswith("http"):
                        direct = "https://" + direct
                    print(f"[transfer] tmpfiles.org OK → {direct}")
                    return direct, ""
                log.append(f"tmpfiles.org no URL: {data}")
            except Exception as je:
                log.append(f"tmpfiles.org JSON error: {je}")

    except requests.exceptions.ConnectionError as e:
        log.append(f"tmpfiles.org ConnectionError: {e}")
    except requests.exceptions.Timeout:
        log.append("tmpfiles.org timed out")
    except Exception as e:
        log.append(f"tmpfiles.org error: {type(e).__name__}: {e}")

    error_detail = "\n".join(f"  {i+1}. {l}" for i, l in enumerate(log))
    print(f"[transfer] All providers failed:\n{error_detail}")
    return None, error_detail


# ═══════════════════════════════════════════════════════════════════════════════
#  CLEANUP
# ═══════════════════════════════════════════════════════════════════════════════

def cleanup_zip(zip_path: str) -> None:
    try:
        if zip_path:
            shutil.rmtree(os.path.dirname(zip_path), ignore_errors=True)
    except Exception:
        pass


# ═══════════════════════════════════════════════════════════════════════════════
#  DOWNLOAD + VERIFY + EXTRACT  (two-level check)
# ═══════════════════════════════════════════════════════════════════════════════

def download_and_verify(
    file_url:         str,
    tx_hash:          str,      # Sepolia tx — zip_hash + manifest read from here
    dest_vault_dir:   str,
    case_id:          str,
    blockchain,
    progress_callback = None,
) -> tuple:
    """
    Download zip from file_url, read expected hashes FROM THE BLOCKCHAIN
    (not from MongoDB), verify at two levels, extract, register in blockchain.

    Level 1 — Zip hash:
        Hash the downloaded zip and compare with zip_hash stored on chain.
        Mismatch = zip was corrupted or tampered in transit. Stop here.

    Level 2 — Per-file hash:
        After extraction, hash each file and compare with file_manifest on chain.
        Identifies exactly which file(s) are bad.

    Returns:
        (zip_ok, file_results, computed_zip_hash, message)

        zip_ok            : bool — did the zip hash match the chain record?
        file_results      : dict — {filename: "ok"|"corrupted"|"missing"|"unexpected"}
                            empty dict if zip check failed
        computed_zip_hash : str  — always returned for MongoDB write-back
        message           : str  — human-readable summary
    """
    from modules.blockchain_chain import read_from_chain, get_explorer_url, ChainError

    tmp_dir  = tempfile.mkdtemp()
    safe_id  = re.sub(r'[^\w\-]', '_', case_id)[:60]
    zip_path = os.path.join(tmp_dir, f"{safe_id}_received.zip")

    try:
        # ── Read expected hashes from Sepolia ─────────────────────────────────
        print(f"[transfer] Reading chain record from {tx_hash}")
        try:
            chain_record   = read_from_chain(tx_hash)
            expected_zip_hash = chain_record["zip_hash"]
            file_manifest     = chain_record.get("file_manifest", {})
            print(f"[transfer] Chain record OK — {len(file_manifest)} file(s) in manifest")
            print(f"[transfer] Explorer: {get_explorer_url(tx_hash)}")
        except ChainError as ce:
            return False, {}, "", f"Could not read blockchain record:\n{ce}"

        # ── Download ──────────────────────────────────────────────────────────
        print(f"[transfer] Downloading from {file_url}")
        response = requests.get(
            file_url, stream=True, timeout=DOWNLOAD_TIMEOUT,
            headers={"User-Agent": "ProEvidence/1.0"},
        )
        response.raise_for_status()

        total = int(response.headers.get("content-length", 0))
        done  = 0

        with open(zip_path, "wb") as f:
            for chunk in response.iter_content(chunk_size=CHUNK_SIZE):
                if chunk:
                    f.write(chunk)
                    done += len(chunk)
                    if progress_callback and total:
                        try:
                            progress_callback(done, total)
                        except Exception:
                            pass

        print(f"[transfer] Downloaded {_fmt_size(done)}")

        # ── Level 1: Zip hash vs chain ────────────────────────────────────────
        computed_zip_hash = _hash_file(zip_path)
        print(f"[transfer] L1 chain zip hash:    {expected_zip_hash}")
        print(f"[transfer] L1 computed zip hash: {computed_zip_hash}")

        if computed_zip_hash != expected_zip_hash:
            # Return a non-empty file_results so sender can finalize as tampered
            tamper_results = {"__zip__": "corrupted"}
            return (
                False, tamper_results, computed_zip_hash,
                "❌  Level 1 FAILED — zip hash does not match blockchain record.\n"
                "The zip was corrupted or tampered in transit.\n"
                f"Chain record:  {expected_zip_hash}\n"
                f"Downloaded:    {computed_zip_hash}\n"
                f"Verify on Etherscan: {get_explorer_url(tx_hash)}"
            )

        print("[transfer] L1 PASSED — zip matches blockchain record ✅")

        # ── Extract ───────────────────────────────────────────────────────────
        case_path = os.path.join(dest_vault_dir, case_id)
        os.makedirs(case_path, exist_ok=True)

        with zipfile.ZipFile(zip_path, "r") as zf:
            for member in zf.infolist():
                member_path = os.path.realpath(
                    os.path.join(case_path, member.filename))
                if not member_path.startswith(os.path.realpath(case_path)):
                    print(f"[transfer] Skipping unsafe path: {member.filename}")
                    continue
                zf.extract(member, case_path)

        print(f"[transfer] Extracted to {case_path}")

        # ── Level 2: Per-file hash vs chain manifest ──────────────────────────
        file_results  = {}
        any_corrupted = False

        for fname, expected_file_hash in file_manifest.items():
            fp = os.path.join(case_path, fname)
            if not os.path.isfile(fp):
                file_results[fname] = "missing"
                any_corrupted = True
                print(f"[transfer] L2 MISSING:  {fname}")
            else:
                actual_hash = _hash_file(fp)
                if actual_hash == expected_file_hash:
                    file_results[fname] = "ok"
                    print(f"[transfer] L2 OK:       {fname}")
                else:
                    file_results[fname] = "corrupted"
                    any_corrupted = True
                    print(f"[transfer] L2 CORRUPT:  {fname}")
                    print(f"  chain expected: {expected_file_hash}")
                    print(f"  got:            {actual_hash}")

        # Flag any extra files not in the chain manifest
        for fname in os.listdir(case_path):
            if fname not in file_manifest:
                file_results[fname] = "unexpected"
                print(f"[transfer] L2 UNEXPECTED: {fname}")

        if any_corrupted:
            bad     = [f for f, s in file_results.items() if s != "ok"]
            message = (
                "✅  Level 1 PASSED — zip matches blockchain.\n"
                f"⚠️  Level 2 WARNING — {len(bad)} file(s) have issues:\n"
                + "\n".join(f"  • {f}: {file_results[f]}" for f in bad)
                + f"\n\nBlockchain record: {get_explorer_url(tx_hash)}"
            )
        else:
            message = (
                "✅  Level 1 PASSED — zip matches blockchain record.\n"
                f"✅  Level 2 PASSED — all {len(file_results)} file(s) match "
                f"blockchain manifest.\n\n"
                f"Blockchain record: {get_explorer_url(tx_hash)}"
            )

        # ── Register verified files in local blockchain ───────────────────────
        try:
            from modules.hashing   import generate_hash
            from modules.signature import sign_hash

            for fname, status in file_results.items():
                if status == "ok":
                    fp  = os.path.join(case_path, fname)
                    fh  = generate_hash(fp)
                    sig = sign_hash(fh)
                    blockchain.add_record(
                        case_id=case_id, file_name=fname,
                        file_hash=fh, signature=sig,
                        timestamp=str(datetime.now()),
                    )
        except Exception as e:
            print(f"[transfer] local blockchain registration error: {e}")

        return True, file_results, computed_zip_hash, message

    except requests.HTTPError as e:
        return False, {}, "", f"Download failed (HTTP {e.response.status_code}): {e}"
    except requests.exceptions.Timeout:
        return False, {}, "", "Download timed out. Try again."
    except requests.exceptions.ConnectionError:
        return False, {}, "", "No internet connection."
    except zipfile.BadZipFile:
        return False, {}, "", "Downloaded file is not a valid zip archive."
    except Exception as e:
        return False, {}, "", f"Unexpected error: {e}"
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)