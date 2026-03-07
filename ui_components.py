"""
ui_components.py
----------------
Reusable helpers, thumbnail generators, file status checks,
metadata I/O, deleted-file tracking, sorting, and popup utilities
extracted from dashboard.py to keep the main file lean.
"""

import os
import json
import subprocess
import shutil as _shutil
from datetime import datetime

import customtkinter as ctk
from PIL import Image
import fitz  # PyMuPDF

from modules.hashing import generate_hash

# ── Extension sets ────────────────────────────────────────────────────────────
THUMB_SIZE       = (80, 80)
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".tiff"}
PDF_EXTENSIONS   = {".pdf"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".wmv"}


# ═══════════════════════════════════════════════════════════════════════════════
#  THUMBNAIL HELPERS
# ═══════════════════════════════════════════════════════════════════════════════

def get_thumbnail(file_path):
    ext = os.path.splitext(file_path)[1].lower()
    try:
        if ext in IMAGE_EXTENSIONS:
            img = Image.open(file_path).convert("RGBA")
            img.thumbnail(THUMB_SIZE)
            return ctk.CTkImage(img, size=THUMB_SIZE)
        if ext in PDF_EXTENSIONS:
            doc  = fitz.open(file_path)
            page = doc[0]
            pix  = page.get_pixmap(matrix=fitz.Matrix(0.5, 0.5))
            img  = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            img.thumbnail(THUMB_SIZE)
            return ctk.CTkImage(img, size=THUMB_SIZE)
        if ext in VIDEO_EXTENSIONS:
            try:
                import cv2
                cap = cv2.VideoCapture(file_path)
                if cap.isOpened():
                    total = cap.get(cv2.CAP_PROP_FRAME_COUNT)
                    if total > 0:
                        cap.set(cv2.CAP_PROP_POS_FRAMES, int(total * 0.1))
                    ret, frame = cap.read()
                    cap.release()
                    if ret:
                        img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                        img.thumbnail(THUMB_SIZE)
                        return ctk.CTkImage(img, size=THUMB_SIZE)
            except ImportError:
                pass
    except Exception:
        pass
    return None


def get_file_emoji(file_path):
    ext = os.path.splitext(file_path)[1].lower()
    if ext in VIDEO_EXTENSIONS:                return "🎬"
    if ext in {".mp3", ".wav", ".aac", ".flac"}: return "🎵"
    if ext in {".zip", ".rar", ".7z"}:         return "🗜️"
    if ext in {".doc", ".docx"}:               return "📝"
    if ext in {".xls", ".xlsx"}:               return "📊"
    return "📄"


# ═══════════════════════════════════════════════════════════════════════════════
#  FILE STATUS
# ═══════════════════════════════════════════════════════════════════════════════

def get_file_status(case_id, file_name, file_path, blockchain):
    if not os.path.isfile(file_path):
        return "missing", "gray"
    current_hash = generate_hash(file_path)
    record = blockchain.get_record(case_id, file_name)
    if record is None:
        return "unregistered", "orange"
    elif record["hash"] == current_hash:
        return "valid", "green"
    else:
        return "tampered", "red"


# ═══════════════════════════════════════════════════════════════════════════════
#  DELETED FILES TRACKER
# ═══════════════════════════════════════════════════════════════════════════════

def _deleted_path(vault_dir, case_id):
    return os.path.join(vault_dir, case_id, ".deleted.json")


def load_deleted(vault_dir, case_id):
    path = _deleted_path(vault_dir, case_id)
    try:
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def save_deleted(vault_dir, case_id, data):
    path = _deleted_path(vault_dir, case_id)
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass


def detect_deleted_files(vault_dir, case_id, blockchain):
    case_path = os.path.join(vault_dir, case_id)
    deleted   = load_deleted(vault_dir, case_id)
    records   = {}

    if hasattr(blockchain, "get_records_for_case"):
        records = blockchain.get_records_for_case(case_id) or {}

    if not records:
        try:
            for block in blockchain.chain:
                data   = block.get("data") if isinstance(block.get("data"), dict) else {}
                merged = {**block, **data}
                if merged.get("case_id") == case_id:
                    fname = merged.get("file_name", "")
                    if fname:
                        records[fname] = merged
        except Exception:
            pass

    changed = False
    for fname, record in records.items():
        if not os.path.isfile(os.path.join(case_path, fname)):
            if fname not in deleted:
                deleted[fname] = {
                    "detected_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "record": record,
                    "seen": False,
                }
                changed = True
    if changed:
        save_deleted(vault_dir, case_id, deleted)
    return deleted


def get_unseen_deleted_count(vault_dir, case_id, blockchain):
    return sum(
        1 for v in detect_deleted_files(vault_dir, case_id, blockchain).values()
        if not v.get("seen", True)
    )


def mark_deleted_seen(vault_dir, case_id):
    deleted = load_deleted(vault_dir, case_id)
    for fname in deleted:
        deleted[fname]["seen"] = True
    save_deleted(vault_dir, case_id, deleted)


def restore_deleted_entry(vault_dir, case_id, fname):
    deleted = load_deleted(vault_dir, case_id)
    if fname in deleted:
        del deleted[fname]
        save_deleted(vault_dir, case_id, deleted)


# ═══════════════════════════════════════════════════════════════════════════════
#  FILE DETAILS
# ═══════════════════════════════════════════════════════════════════════════════

def get_file_details(file_path):
    details = {}
    ext     = os.path.splitext(file_path)[1].lower()

    # ── Basic stat ────────────────────────────────────────────────────────────
    try:
        stat = os.stat(file_path)
        sb   = stat.st_size
        details["Size"]     = (f"{sb/1_073_741_824:.2f} GB" if sb >= 1_073_741_824 else
                               f"{sb/1_048_576:.2f} MB"     if sb >= 1_048_576     else
                               f"{sb/1024:.2f} KB"          if sb >= 1024           else f"{sb} B")
        details["Created"]  = datetime.fromtimestamp(stat.st_ctime).strftime("%Y-%m-%d %H:%M:%S")
        details["Modified"] = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        pass

    details["Format"] = ext.lstrip(".").upper() if ext else "Unknown"

    # ── Image ─────────────────────────────────────────────────────────────────
    if ext in IMAGE_EXTENSIONS:
        try:
            img = Image.open(file_path)
            details["Resolution"] = f"{img.width} × {img.height} px"
        except Exception:
            details["Resolution"] = "N/A"
        details.update({"Duration": "—", "FPS": "—", "Codec": "—"})

    # ── PDF ───────────────────────────────────────────────────────────────────
    elif ext in PDF_EXTENSIONS:
        try:
            doc  = fitz.open(file_path)
            rect = doc[0].rect
            details["Resolution"] = f"{int(rect.width)} × {int(rect.height)} pt"
            details["Duration"]   = f"{len(doc)} page(s)"
        except Exception:
            details["Resolution"] = "N/A"
            details["Duration"]   = "—"
        details.update({"FPS": "—", "Codec": "—"})

    # ── Video ─────────────────────────────────────────────────────────────────
    elif ext in VIDEO_EXTENSIONS:
        details.update({"Resolution": "N/A", "Duration": "—", "FPS": "—", "Codec": "—"})

        # Try ffprobe first
        ffprobe = _shutil.which("ffprobe") or _shutil.which("ffprobe.exe")
        if not ffprobe:
            for candidate in [r"C:\ffmpeg\bin\ffprobe.exe", "/usr/bin/ffprobe",
                               "/usr/local/bin/ffprobe", "/opt/homebrew/bin/ffprobe"]:
                if os.path.isfile(candidate):
                    ffprobe = candidate
                    break

        if ffprobe:
            try:
                res = subprocess.run(
                    [ffprobe, "-v", "error", "-select_streams", "v:0",
                     "-show_entries", "stream=width,height,r_frame_rate,codec_name:format=duration",
                     "-of", "default=noprint_wrappers=1", file_path],
                    capture_output=True, text=True, timeout=10)
                w = "?"
                for line in res.stdout.splitlines():
                    if "=" not in line: continue
                    k, v = line.split("=", 1); v = v.strip()
                    if k == "width":          w = v
                    elif k == "height":       details["Resolution"] = f"{w} × {v} px"
                    elif k == "r_frame_rate":
                        try:
                            n, d = v.split("/")
                            details["FPS"] = str(round(int(n) / int(d), 2))
                        except Exception:
                            details["FPS"] = v
                    elif k == "codec_name":  details["Codec"] = v.upper()
                    elif k == "duration":
                        try:
                            secs = float(v)
                            if secs > 0:
                                m, s = divmod(int(secs), 60)
                                h2, m = divmod(m, 60)
                                details["Duration"] = f"{h2:02d}:{m:02d}:{s:02d}"
                        except Exception:
                            details["Duration"] = v
            except Exception:
                pass
        else:
            # Fallback: OpenCV
            try:
                import cv2
                cap = cv2.VideoCapture(file_path)
                if cap.isOpened():
                    w   = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                    h   = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                    fps = cap.get(cv2.CAP_PROP_FPS)
                    fc  = cap.get(cv2.CAP_PROP_FRAME_COUNT)
                    cap.release()
                    if w and h: details["Resolution"] = f"{w} × {h} px"
                    if fps and fps > 0:
                        details["FPS"] = str(round(fps, 2))
                        if fc and fc > 0:
                            secs = fc / fps
                            m, s = divmod(int(secs), 60)
                            h2, m = divmod(m, 60)
                            details["Duration"] = f"{h2:02d}:{m:02d}:{s:02d}"
                    details["Codec"] = "N/A (install ffprobe)"
            except ImportError:
                details["Duration"] = "Install ffprobe for video details"
            except Exception:
                pass
    else:
        details.update({"Resolution": "—", "Duration": "—", "FPS": "—", "Codec": "—"})

    return details


# ═══════════════════════════════════════════════════════════════════════════════
#  SORT HELPER
# ═══════════════════════════════════════════════════════════════════════════════

def sort_files(files, case_path, sort_mode, vault_dir=None, case_id=None):
    def _stat(f, attr):
        try: return getattr(os.stat(os.path.join(case_path, f)), attr)
        except: return 0

    def _meta(f, key):
        if vault_dir and case_id:
            return get_file_meta(vault_dir, case_id, f).get(key, "")
        return ""

    if sort_mode == "name_az":        return sorted(files, key=lambda f: f.lower())
    elif sort_mode == "name_za":      return sorted(files, key=lambda f: f.lower(), reverse=True)
    elif sort_mode == "date_new":     return sorted(files, key=lambda f: _stat(f, "st_mtime"), reverse=True)
    elif sort_mode == "date_old":     return sorted(files, key=lambda f: _stat(f, "st_mtime"))
    elif sort_mode == "size_big":     return sorted(files, key=lambda f: _stat(f, "st_size"), reverse=True)
    elif sort_mode == "size_small":   return sorted(files, key=lambda f: _stat(f, "st_size"))
    elif sort_mode == "type":         return sorted(files, key=lambda f: os.path.splitext(f)[1].lower())
    elif sort_mode == "occurred_new": return sorted(files, key=lambda f: _meta(f, "occurred_date"), reverse=True)
    elif sort_mode == "occurred_old": return sorted(files, key=lambda f: _meta(f, "occurred_date"))
    elif sort_mode == "uploaded_new": return sorted(files, key=lambda f: _meta(f, "uploaded_date"), reverse=True)
    elif sort_mode == "uploaded_old": return sorted(files, key=lambda f: _meta(f, "uploaded_date"))
    return sorted(files, key=lambda f: f.lower())


# ═══════════════════════════════════════════════════════════════════════════════
#  FILE METADATA
# ═══════════════════════════════════════════════════════════════════════════════

def _meta_path(vault_dir, case_id):
    return os.path.join(vault_dir, case_id, ".meta.json")


def load_meta(vault_dir, case_id):
    path = _meta_path(vault_dir, case_id)
    try:
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def save_meta(vault_dir, case_id, meta):
    path = _meta_path(vault_dir, case_id)
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2)
    except Exception:
        pass


def get_file_meta(vault_dir, case_id, file_name):
    return load_meta(vault_dir, case_id).get(file_name, {})


def set_file_meta(vault_dir, case_id, file_name, description="", tags="",
                  occurred_date="", uploaded_date=""):
    meta = load_meta(vault_dir, case_id)
    meta[file_name] = {
        "description":   description,
        "tags":          tags,
        "occurred_date": occurred_date,
        "uploaded_date": uploaded_date,
    }
    save_meta(vault_dir, case_id, meta)


# ═══════════════════════════════════════════════════════════════════════════════
#  POPUP UTILITY
# ═══════════════════════════════════════════════════════════════════════════════

def center_popup(win, pw, ph):
    win.geometry(f"{pw}x{ph}")
    win.update_idletasks()
    sx = (win.winfo_screenwidth()  - pw) // 2
    sy = (win.winfo_screenheight() - ph) // 2
    win.geometry(f"{pw}x{ph}+{sx}+{sy}")
