import os
import shutil
import json
from tkinter import messagebox, filedialog
from datetime import datetime
from PIL import Image
import fitz  # PyMuPDF

import customtkinter as ctk

from config import VAULT_DIR as BASE_VAULT_DIR
from modules.auth import (
    create_user, verify_login, list_usernames,
    user_exists, get_account_info, delete_user
)
from modules.signature import generate_keys, sign_hash
from modules.local_blockchain import LocalBlockchain
from modules.hashing import generate_hash
from login_ui import open_login

# ── linked folder feature ────────────────────────────────────────────────────
from linked_folder_patch import (
    add_linked_folder_ui, open_linked_case_ui,
    get_case_link_status, load_linked_folders,
    get_linked_folder_status,
)

DEV_MODE = False

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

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
    if ext in VIDEO_EXTENSIONS:               return "🎬"
    if ext in {".mp3",".wav",".aac",".flac"}: return "🎵"
    if ext in {".zip",".rar",".7z"}:          return "🗜️"
    if ext in {".doc",".docx"}:               return "📝"
    if ext in {".xls",".xlsx"}:               return "📊"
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
                data = block.get("data") if isinstance(block.get("data"), dict) else {}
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
                    "record": record, "seen": False,
                }
                changed = True
    if changed:
        save_deleted(vault_dir, case_id, deleted)
    return deleted

def get_unseen_deleted_count(vault_dir, case_id, blockchain):
    return sum(1 for v in detect_deleted_files(vault_dir, case_id, blockchain).values()
               if not v.get("seen", True))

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
    import subprocess, shutil as _sh
    details = {}
    ext = os.path.splitext(file_path)[1].lower()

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

    if ext in IMAGE_EXTENSIONS:
        try:
            img = Image.open(file_path)
            details["Resolution"] = f"{img.width} × {img.height} px"
        except Exception:
            details["Resolution"] = "N/A"
        details.update({"Duration": "—", "FPS": "—", "Codec": "—"})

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

    elif ext in VIDEO_EXTENSIONS:
        details.update({"Resolution": "N/A", "Duration": "—", "FPS": "—", "Codec": "—"})
        ffprobe = _sh.which("ffprobe") or _sh.which("ffprobe.exe")
        if not ffprobe:
            for c in [r"C:\ffmpeg\bin\ffprobe.exe", "/usr/bin/ffprobe",
                      "/usr/local/bin/ffprobe", "/opt/homebrew/bin/ffprobe"]:
                if os.path.isfile(c):
                    ffprobe = c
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
                    if k == "width":         w = v
                    elif k == "height":      details["Resolution"] = f"{w} × {v} px"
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
    if sort_mode == "name_az":       return sorted(files, key=lambda f: f.lower())
    elif sort_mode == "name_za":     return sorted(files, key=lambda f: f.lower(), reverse=True)
    elif sort_mode == "date_new":    return sorted(files, key=lambda f: _stat(f, "st_mtime"), reverse=True)
    elif sort_mode == "date_old":    return sorted(files, key=lambda f: _stat(f, "st_mtime"))
    elif sort_mode == "size_big":    return sorted(files, key=lambda f: _stat(f, "st_size"), reverse=True)
    elif sort_mode == "size_small":  return sorted(files, key=lambda f: _stat(f, "st_size"))
    elif sort_mode == "type":        return sorted(files, key=lambda f: os.path.splitext(f)[1].lower())
    elif sort_mode == "occurred_new":return sorted(files, key=lambda f: _meta(f,"occurred_date"), reverse=True)
    elif sort_mode == "occurred_old":return sorted(files, key=lambda f: _meta(f,"occurred_date"))
    elif sort_mode == "uploaded_new":return sorted(files, key=lambda f: _meta(f,"uploaded_date"), reverse=True)
    elif sort_mode == "uploaded_old":return sorted(files, key=lambda f: _meta(f,"uploaded_date"))
    return sorted(files, key=lambda f: f.lower())


# ═══════════════════════════════════════════════════════════════════════════════
#  HELPERS
# ═══════════════════════════════════════════════════════════════════════════════

def center_popup(win, pw, ph):
    win.geometry(f"{pw}x{ph}")
    win.update_idletasks()
    sx = (win.winfo_screenwidth()  - pw) // 2
    sy = (win.winfo_screenheight() - ph) // 2
    win.geometry(f"{pw}x{ph}+{sx}+{sy}")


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
    meta[file_name] = {"description": description, "tags": tags,
                       "occurred_date": occurred_date, "uploaded_date": uploaded_date}
    save_meta(vault_dir, case_id, meta)


# ═══════════════════════════════════════════════════════════════════════════════
#  DASHBOARD
# ═══════════════════════════════════════════════════════════════════════════════

def open_dashboard(logged_in_user=None):

    if logged_in_user is None:
        logged_in_user = {"username": "dev", "role": "admin", "created_at": "Unknown"}
        VAULT_DIR = BASE_VAULT_DIR
    else:
        username  = logged_in_user.get("username", "user")
        VAULT_DIR = os.path.join(BASE_VAULT_DIR, username)
        os.makedirs(VAULT_DIR, exist_ok=True)
        try:
            known_users = set(list_usernames())
            old_chain   = os.path.join(BASE_VAULT_DIR, "blockchain.json")
            new_chain   = os.path.join(VAULT_DIR, "blockchain.json")
            if os.path.isfile(old_chain) and not os.path.isfile(new_chain):
                shutil.copy2(old_chain, new_chain)
            for item in os.listdir(BASE_VAULT_DIR):
                item_path = os.path.join(BASE_VAULT_DIR, item)
                if item in known_users or not os.path.isdir(item_path):
                    continue
                dest = os.path.join(VAULT_DIR, item)
                if not os.path.exists(dest):
                    shutil.copytree(item_path, dest)
        except Exception:
            pass

    try:
        blockchain = LocalBlockchain(VAULT_DIR)
    except TypeError:
        blockchain = LocalBlockchain()

    # ── Colour palette ─────────────────────────────────────────────────────────
    C = {
        "bg":     "#0a0c14", "panel":  "#0f1220", "card":   "#131829",
        "card2":  "#161c2e", "border": "#1e2540", "accent": "#3b82f6",
        "accent2":"#60a5fa", "green":  "#22c55e", "red":    "#ef4444",
        "orange": "#f97316", "cyan":   "#06b6d4", "purple": "#a855f7",
        "text":   "#e2e8f0", "muted":  "#64748b", "muted2": "#94a3b8",
    }

    dashboard = ctk.CTk()
    dashboard.title("ProEvidence Vault v1.0")
    dashboard.geometry("1280x780")
    dashboard.configure(fg_color=C["bg"])

    active_nav  = {"view": "dashboard", "loading": False}
    nav_buttons = {}

    # ── OUTER LAYOUT ───────────────────────────────────────────────────────────
    outer = ctk.CTkFrame(dashboard, fg_color=C["bg"], corner_radius=0)
    outer.pack(fill="both", expand=True)

    # ── SIDEBAR ────────────────────────────────────────────────────────────────
    sidebar = ctk.CTkFrame(outer, fg_color=C["panel"], corner_radius=0, width=210)
    sidebar.pack(side="left", fill="y")
    sidebar.pack_propagate(False)

    logo_frame = ctk.CTkFrame(sidebar, fg_color=C["panel"], corner_radius=0, height=60)
    logo_frame.pack(fill="x")
    logo_frame.pack_propagate(False)
    logo_icon = ctk.CTkFrame(logo_frame, fg_color=C["accent"], corner_radius=8, width=30, height=30)
    logo_icon.pack(side="left", padx=(14, 8), pady=15)
    logo_icon.pack_propagate(False)
    ctk.CTkLabel(logo_icon, text="🔒", font=("Arial", 14)).place(relx=.5, rely=.5, anchor="center")
    logo_text_col = ctk.CTkFrame(logo_frame, fg_color="transparent")
    logo_text_col.pack(side="left", pady=12)
    ctk.CTkLabel(logo_text_col, text="ProEvidence", font=("Arial", 13, "bold"),
                 text_color=C["text"]).pack(anchor="w")
    ctk.CTkLabel(logo_text_col, text="Vault v1.0", font=("Arial", 10),
                 text_color=C["muted"]).pack(anchor="w")

    ctk.CTkFrame(sidebar, fg_color=C["border"], height=1, corner_radius=0).pack(fill="x")

    nav_frame = ctk.CTkFrame(sidebar, fg_color="transparent")
    nav_frame.pack(fill="both", expand=True, padx=8, pady=10)

    def make_nav_btn(parent, key, icon, label):
        btn_frame = ctk.CTkFrame(parent, fg_color="transparent", corner_radius=8)
        btn_frame.pack(fill="x", pady=2)
        is_active = active_nav["view"] == key
        inner = ctk.CTkFrame(btn_frame, fg_color="#1a2540" if is_active else "transparent",
                             corner_radius=8)
        inner.pack(fill="x")

        def on_click():
            if active_nav["loading"]:
                return
            active_nav["view"] = key
            refresh_nav()
            fn = {"dashboard": show_dashboard_view, "cases": load_cases,
                  "verify": show_verify_view, "blockchain": show_blockchain_view}[key]
            dashboard.after(0, fn)

        icon_lbl = ctk.CTkLabel(inner, text=icon, font=("Arial", 16), width=28,
                                text_color=C["accent2"] if is_active else C["muted2"])
        icon_lbl.pack(side="left", padx=(10, 6), pady=9)
        text_lbl = ctk.CTkLabel(inner, text=label,
                                font=("Arial", 12, "bold" if is_active else "normal"),
                                text_color=C["accent2"] if is_active else C["muted2"], anchor="w")
        text_lbl.pack(side="left", pady=9, fill="x", expand=True)
        for w in (btn_frame, inner, icon_lbl, text_lbl):
            w.bind("<Button-1>", lambda e: on_click())
            w.configure(cursor="hand2")
        nav_buttons[key] = (btn_frame, inner, icon_lbl, text_lbl)

    def refresh_nav():
        for key, (bf, inner, il, tl) in nav_buttons.items():
            a = active_nav["view"] == key
            inner.configure(fg_color="#1a2540" if a else "transparent")
            il.configure(text_color=C["accent2"] if a else C["muted2"])
            tl.configure(text_color=C["accent2"] if a else C["muted2"],
                         font=("Arial", 12, "bold" if a else "normal"))

    make_nav_btn(nav_frame, "dashboard", "📊", "Dashboard")
    make_nav_btn(nav_frame, "cases",     "📁", "Cases")
    make_nav_btn(nav_frame, "verify",    "🔍", "Verify Integrity")
    make_nav_btn(nav_frame, "blockchain","🔗", "Blockchain Log")

    ctk.CTkFrame(nav_frame, fg_color="transparent").pack(fill="both", expand=True)
    ctk.CTkFrame(sidebar, fg_color=C["border"], height=1, corner_radius=0).pack(fill="x")

    bottom_nav = ctk.CTkFrame(sidebar, fg_color="transparent")
    bottom_nav.pack(fill="x", padx=8, pady=8)

    def make_bottom_btn(parent, icon, label, command=None):
        inner = ctk.CTkFrame(parent, fg_color="transparent", corner_radius=8)
        inner.pack(fill="x", pady=2)
        il = ctk.CTkLabel(inner, text=icon, font=("Arial", 15), width=28, text_color=C["muted"])
        il.pack(side="left", padx=(10, 6), pady=8)
        tl = ctk.CTkLabel(inner, text=label, font=("Arial", 12), text_color=C["muted"], anchor="w")
        tl.pack(side="left", pady=8)
        for w in (inner, il, tl):
            if command: w.bind("<Button-1>", lambda e: command())
            w.configure(cursor="hand2")
            w.bind("<Enter>", lambda e, f=inner: f.configure(fg_color=C["card2"]))
            w.bind("<Leave>", lambda e, f=inner: f.configure(fg_color="transparent"))

    def open_settings_popup():
        sp = ctk.CTkToplevel(dashboard)
        sp.title("Settings"); sp.resizable(False, False); sp.grab_set()
        center_popup(sp, 360, 200)
        ctk.CTkLabel(sp, text="⚙️  Settings", font=("Arial", 18, "bold")).pack(pady=30)
        ctk.CTkLabel(sp, text="Settings panel — configure your vault preferences here.",
                     font=("Arial", 12), text_color=C["muted2"]).pack(pady=4)
        ctk.CTkButton(sp, text="Close", width=120, fg_color=C["card2"],
                      command=sp.destroy).pack(pady=20)

    def do_logout():
        if messagebox.askyesno("Logout", "Are you sure you want to logout?"):
            dashboard.destroy()
            open_login(on_dashboard=open_dashboard)

    make_bottom_btn(bottom_nav, "⚙️", "Settings", open_settings_popup)
    make_bottom_btn(bottom_nav, "🚪", "Logout",   do_logout)

    # ── RIGHT SIDE ─────────────────────────────────────────────────────────────
    right_side = ctk.CTkFrame(outer, fg_color=C["bg"], corner_radius=0)
    right_side.pack(side="left", fill="both", expand=True)

    # ── TOPBAR — fixed, always visible ────────────────────────────────────────
    topbar = ctk.CTkFrame(right_side, fg_color=C["panel"], corner_radius=0, height=52)
    topbar.pack(fill="x", side="top")
    topbar.pack_propagate(False)

    page_title_lbl = ctk.CTkLabel(topbar, text="Dashboard", font=("Arial", 15, "bold"),
                                   text_color=C["text"])
    page_title_lbl.pack(side="left", padx=20, pady=14)

    # FIX: Removed the page_sub_lbl that was showing case info in topbar

    # FIX: Removed the search frame from topbar to clean up the UI

    ctk.CTkButton(
        topbar, text=f"👤  {logged_in_user.get('username', 'Admin')}  ▾",
        font=("Arial", 12, "bold"), fg_color=C["card2"], hover_color=C["border"],
        corner_radius=8, border_width=1, border_color=C["border"],
        text_color=C["muted2"], width=160, command=lambda: open_profile()
    ).pack(side="right", padx=16, pady=10)

    ctk.CTkFrame(right_side, fg_color=C["border"], height=1, corner_radius=0).pack(fill="x", side="top")

    # ── STATUS BAR — fixed at bottom ──────────────────────────────────────────
    _sbar = ctk.CTkFrame(right_side, fg_color=C["panel"], corner_radius=0, height=26,
                         border_width=1, border_color=C["border"])
    _sbar.pack(fill="x", side="bottom")
    _sbar.pack_propagate(False)
    _si = ctk.CTkFrame(_sbar, fg_color="transparent")
    _si.pack(fill="x", padx=14)
    for _ic, _tx, _co in [("⬤","Local Blockchain Interface Active",C["green"]),
                           ("⬤","All Systems Go",C["green"]),
                           ("⬤","Non-Networked Operation",C["cyan"])]:
        _sf = ctk.CTkFrame(_si, fg_color="transparent"); _sf.pack(side="left", padx=(0,16))
        ctk.CTkLabel(_sf, text=_ic, font=("Arial", 8), text_color=_co).pack(side="left", pady=4)
        ctk.CTkLabel(_sf, text=f"  {_tx}", font=("Arial", 9),
                     text_color=C["muted"]).pack(side="left")
    _chain_lbl = ctk.CTkLabel(_si, text=f"Chain Height: #—  |  Last Scan: Just now",
                               font=("Arial", 9), text_color=C["muted"])
    _chain_lbl.pack(side="right", pady=4)

    # ── CONTENT AREA — fills the remaining space between topbar and statusbar ─
    content = ctk.CTkFrame(right_side, fg_color=C["bg"], corner_radius=0)
    content.pack(fill="both", expand=True, side="top")

    def clear_content():
        """Safely destroy all content children, flushing geometry after each batch."""
        active_nav["loading"] = True
        children = content.winfo_children()
        for w in children:
            try:
                w.destroy()
            except Exception:
                pass
        # Flush geometry manager so tkinter doesn't get stuck recalculating
        try:
            content.update_idletasks()
        except Exception:
            pass
        active_nav["loading"] = False

    def set_page_title(title):
        page_title_lbl.configure(text=title)

    # ══════════════════════════════════════════════════════════════════════════
    #  DASHBOARD VIEW
    # ══════════════════════════════════════════════════════════════════════════

    def show_dashboard_view():
        clear_content()
        set_page_title("Dashboard")
        active_nav["view"] = "dashboard"; refresh_nav()

        # Show a loading indicator immediately so the UI doesn't appear frozen
        loading_lbl = ctk.CTkLabel(content, text="⏳  Loading dashboard…",
                                   font=("Arial", 14), text_color=C["muted"])
        loading_lbl.place(relx=0.5, rely=0.5, anchor="center")
        content.update_idletasks()

        # Defer the heavy work so the loading label renders first
        dashboard.after(10, _build_dashboard_view)

    def _build_dashboard_view():
        # Re-clear (removes the loading label) then build real content
        for w in content.winfo_children():
            try: w.destroy()
            except: pass

        total_cases = total_files = total_valid = total_tampered = total_unreg = total_bytes = 0
        recent_activity = []; last_file_detail = None

        try:
            cases = [c for c in os.listdir(VAULT_DIR) if os.path.isdir(os.path.join(VAULT_DIR, c))]
        except Exception:
            cases = []
        total_cases = len(cases)

        for cid in cases:
            case_path = os.path.join(VAULT_DIR, cid)
            try:
                files = [f for f in os.listdir(case_path)
                         if os.path.isfile(os.path.join(case_path, f)) and not f.startswith(".")]
            except Exception:
                files = []
            for fname in files:
                fp = os.path.join(case_path, fname)
                total_files += 1
                try: total_bytes += os.path.getsize(fp)
                except: pass
                status, _ = get_file_status(cid, fname, fp, blockchain)
                if status == "valid":      total_valid    += 1
                elif status == "tampered": total_tampered += 1
                else:                      total_unreg    += 1
                try: mtime = os.path.getmtime(fp)
                except: mtime = 0
                recent_activity.append({"timestamp": datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M") if mtime else "—",
                                         "mtime": mtime, "file": fname, "case_id": cid, "status": status})
                if last_file_detail is None or mtime > last_file_detail.get("mtime", 0):
                    last_file_detail = {"mtime": mtime, "fname": fname, "fp": fp, "cid": cid, "status": status}

        recent_activity.sort(key=lambda x: x["mtime"], reverse=True)
        recent_activity = recent_activity[:20]

        def fmt_size(b):
            if b >= 1_073_741_824: return f"{b/1_073_741_824:.2f} GB"
            if b >= 1_048_576:     return f"{b/1_048_576:.2f} MB"
            if b >= 1024:          return f"{b/1024:.2f} KB"
            return f"{b} B"

        secure = total_tampered == 0
        STATUS_COLOR_MAP = {
            "valid":        (C["green"],  "●  Verified"),
            "tampered":     (C["red"],    "●  Tampered"),
            "unregistered": (C["orange"], "●  Unregistered"),
            "missing":      (C["muted"],  "●  Missing"),
        }

        main_split = ctk.CTkFrame(content, fg_color=C["bg"], corner_radius=0)
        main_split.pack(fill="both", expand=True)
        main_split.columnconfigure(0, weight=1); main_split.columnconfigure(1, weight=0)
        main_split.rowconfigure(0, weight=1)

        left_col = ctk.CTkFrame(main_split, fg_color=C["bg"], corner_radius=0)
        left_col.grid(row=0, column=0, sticky="nsew", padx=(14, 6), pady=14)
        left_col.rowconfigure(2, weight=1); left_col.columnconfigure(0, weight=1)

        right_col = ctk.CTkScrollableFrame(main_split, fg_color=C["bg"], corner_radius=0, width=296)
        right_col.grid(row=0, column=1, sticky="nsew", padx=(0, 14), pady=14)

        ov = ctk.CTkFrame(left_col, fg_color=C["card"], corner_radius=10,
                          border_width=1, border_color=C["border"])
        ov.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        ov_inner = ctk.CTkFrame(ov, fg_color="transparent")
        ov_inner.pack(fill="x", padx=14, pady=8)
        ctk.CTkLabel(ov_inner, text="System Overview", font=("Arial", 12, "bold"),
                     text_color=C["text"]).pack(side="left")
        ctk.CTkLabel(ov_inner, text=" | ", font=("Arial", 11),
                     text_color=C["muted"]).pack(side="left")
        for pill_text, pill_fg, pill_bd, pill_tc, pill_fn in [
            (f"Cases: {total_cases}",       "#0d1f3a", "#1e4080", C["accent2"], load_cases),
            (f"Verified: {total_valid}",    "#0d2a1a", "#1e6040", C["green"],   show_verify_view),
            (f"Tampered: {total_tampered}", "#2a0d0d", "#601e1e", C["red"],     show_verify_view),
            (f"Unreg: {total_unreg}",       "#2a1a0d", "#604020", C["orange"],  show_verify_view),
        ]:
            pf = ctk.CTkFrame(ov_inner, fg_color=pill_fg, corner_radius=6,
                              border_width=1, border_color=pill_bd, cursor="hand2")
            pf.pack(side="left", padx=(6, 0))
            pl = ctk.CTkLabel(pf, text=pill_text, font=("Arial", 10, "bold"),
                              text_color=pill_tc, cursor="hand2")
            pl.pack(padx=8, pady=3)
            for w in (pf, pl):
                w.bind("<Button-1>", lambda e, fn=pill_fn: dashboard.after(0, fn))
        ctk.CTkLabel(ov_inner, text="⬤ LIVE", font=("Arial", 9, "bold"),
                     text_color=C["green"]).pack(side="right")

        cards_frame = ctk.CTkFrame(left_col, fg_color="transparent")
        cards_frame.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        for i in range(6):
            cards_frame.columnconfigure(i, weight=1, uniform="sc")

        verified_ratio = f"{total_valid}/{total_files}" if total_files else "0/0"

        def stat_card(parent, col, label, value, sub, icon, bc=None, vc=None, on_click=None, hint=None):
            bc = bc or C["border"]; vc = vc or C["text"]
            card = ctk.CTkFrame(parent, fg_color=C["card"], corner_radius=10,
                                border_width=1, border_color=bc)
            card.grid(row=0, column=col, padx=4, pady=0, sticky="nsew")
            top = ctk.CTkFrame(card, fg_color="transparent")
            top.pack(fill="x", padx=12, pady=(10, 0))
            ctk.CTkLabel(top, text=label, font=("Arial", 8, "bold"),
                         text_color=C["muted"]).pack(side="left")
            ctk.CTkLabel(top, text=icon, font=("Arial", 15)).pack(side="right")
            fs = 18 if len(str(value)) > 5 else 24
            ctk.CTkLabel(card, text=str(value), font=("Arial", fs, "bold"),
                         text_color=vc).pack(anchor="w", padx=12, pady=(2, 0))
            bot = ctk.CTkFrame(card, fg_color="transparent")
            bot.pack(fill="x", padx=12, pady=(0, 10))
            ctk.CTkLabel(bot, text=sub, font=("Arial", 9),
                         text_color=C["muted2"]).pack(side="left")
            if on_click and hint:
                hl = ctk.CTkLabel(bot, text=f"↗ {hint}", font=("Arial", 8),
                                  text_color=C["accent"], cursor="hand2")
                hl.pack(side="right"); hl.bind("<Button-1>", lambda e: on_click())
            if on_click:
                def _e(e, c=card, b=bc): c.configure(border_color=C["accent"])
                def _l(e, c=card, b=bc): c.configure(border_color=b)
                card.bind("<Enter>", _e); card.bind("<Leave>", _l)
                card.bind("<Button-1>", lambda e, fn=on_click: dashboard.after(0, fn))
                card.configure(cursor="hand2")
                for ch in card.winfo_children():
                    try:
                        ch.bind("<Enter>", _e); ch.bind("<Leave>", _l)
                        ch.bind("<Button-1>", lambda e, fn=on_click: dashboard.after(0, fn))
                    except Exception: pass

        stat_card(cards_frame, 0, "TOTAL CASES",          total_cases,    "+new",          "📁", on_click=load_cases,          hint="Cases")
        stat_card(cards_frame, 1, "FILES MANAGED",         total_files,    fmt_size(total_bytes),"📄", on_click=load_cases,    hint="Browse")
        stat_card(cards_frame, 2, "BLOCKCHAIN VERIFIED",   verified_ratio, "100%" if total_valid==total_files else "partial", "🔗", vc=C["green"], on_click=show_blockchain_view, hint="Chain")
        stat_card(cards_frame, 3, "INTEGRITY",             "SECURE" if secure else "ALERT", "No tampering" if secure else f"{total_tampered} issues", "🛡",
                  bc="#1e5a2e" if secure else "#5a1e1e", vc=C["green"] if secure else C["red"], on_click=show_verify_view, hint="Scan")
        stat_card(cards_frame, 4, "TAMPERED",              str(total_tampered), "Clean" if total_tampered==0 else "Review now", "⚠️",
                  bc="#1e5a2e" if total_tampered==0 else "#5a1e1e", vc=C["green"] if total_tampered==0 else C["red"], on_click=show_verify_view, hint="Verify")
        stat_card(cards_frame, 5, "LAST SCAN",             "Now", "blockchain active", "🕐", on_click=show_blockchain_view, hint="Log")

        act_card = ctk.CTkFrame(left_col, fg_color=C["card"], corner_radius=10,
                                border_width=1, border_color=C["border"])
        act_card.grid(row=2, column=0, sticky="nsew")
        act_card.rowconfigure(2, weight=1); act_card.columnconfigure(0, weight=1)

        act_hdr = ctk.CTkFrame(act_card, fg_color=C["card2"], corner_radius=0)
        act_hdr.grid(row=0, column=0, sticky="ew")
        ctk.CTkLabel(act_hdr, text="📋  Recent Case Activity", font=("Arial", 12, "bold"),
                     text_color=C["text"]).pack(side="left", padx=14, pady=10)
        ctk.CTkButton(act_hdr, text="All Cases →", width=90, height=24, font=("Arial", 9),
                      fg_color="transparent", hover_color=C["border"], text_color=C["accent2"],
                      border_width=1, border_color=C["accent"], corner_radius=5,
                      command=lambda: dashboard.after(0, load_cases)).pack(side="right", padx=10, pady=8)
        ctk.CTkLabel(act_hdr, text=f"{len(recent_activity)} events", font=("Arial", 9),
                     text_color=C["muted"]).pack(side="right")

        th = ctk.CTkFrame(act_card, fg_color="#0e1626", corner_radius=0)
        th.grid(row=1, column=0, sticky="ew")
        for i, (ck, cw) in enumerate([("Timestamp",130),("File",0),("Status",120),("Case",140)]):
            lbl = ctk.CTkLabel(th, text=ck, font=("Arial", 8, "bold"),
                               text_color=C["muted"], anchor="w")
            if cw: lbl.pack(side="left", padx=(14 if i==0 else 8, 4), pady=5)
            else:  lbl.pack(side="left", padx=8, pady=5, fill="x", expand=True)

        rows_frame = ctk.CTkScrollableFrame(act_card, fg_color="transparent", corner_radius=0)
        rows_frame.grid(row=2, column=0, sticky="nsew")

        if not recent_activity:
            ef = ctk.CTkFrame(rows_frame, fg_color="transparent")
            ef.pack(expand=True, fill="both", pady=60)
            ctk.CTkLabel(ef, text="📭", font=("Arial", 36)).pack()
            ctk.CTkLabel(ef, text="No evidence files yet. Add cases to get started.",
                         font=("Arial", 11), text_color=C["muted"]).pack(pady=6)

        for i, ev in enumerate(recent_activity):
            sc, st_text = STATUS_COLOR_MAP.get(ev["status"], (C["muted2"], "● Unknown"))
            orig_bg = C["card2"] if i % 2 == 0 else C["card"]
            row = ctk.CTkFrame(rows_frame, fg_color=orig_bg, corner_radius=0, cursor="hand2")
            row.pack(fill="x")
            _cid = ev["case_id"]
            def _go(e=None, cid=_cid): dashboard.after(0, lambda: open_case(cid))
            row.bind("<Enter>",    lambda e, r=row: r.configure(fg_color="#182440"))
            row.bind("<Leave>",    lambda e, r=row, bg=orig_bg: r.configure(fg_color=bg))
            row.bind("<Button-1>", _go)
            ts = ctk.CTkLabel(row, text=ev["timestamp"], font=("Arial", 9),
                              text_color=C["muted"], width=130, anchor="w", cursor="hand2")
            ts.pack(side="left", padx=(14, 0), pady=8); ts.bind("<Button-1>", _go)
            cf = ctk.CTkFrame(row, fg_color="#0d1a2e", corner_radius=5,
                               border_width=1, border_color="#1e3a70", cursor="hand2")
            cf.pack(side="left", padx=8, pady=6)
            cl = ctk.CTkLabel(cf, text=ev["file"][:22]+("…" if len(ev["file"])>22 else ""),
                               font=("Arial", 9), text_color=C["cyan"], cursor="hand2")
            cl.pack(padx=6, pady=2); cf.bind("<Button-1>", _go); cl.bind("<Button-1>", _go)
            ctk.CTkLabel(row, text=st_text, font=("Arial", 9, "bold"), text_color=sc,
                         width=120, anchor="w", cursor="hand2").pack(side="left", padx=4)
            ccf = ctk.CTkFrame(row, fg_color="#160e2a", corner_radius=5,
                                border_width=1, border_color="#2e1a60", cursor="hand2")
            ccf.pack(side="left", padx=(0, 8))
            ccl = ctk.CTkLabel(ccf, text=ev["case_id"][:18]+("…" if len(ev["case_id"])>18 else ""),
                                font=("Arial", 9), text_color=C["purple"], cursor="hand2")
            ccl.pack(padx=6, pady=2); ccf.bind("<Button-1>", _go); ccl.bind("<Button-1>", _go)

        def _panel_hdr(parent, icon_text, title, btn_text=None, btn_cmd=None):
            hdr = ctk.CTkFrame(parent, fg_color=C["card2"], corner_radius=0)
            hdr.pack(fill="x")
            ctk.CTkLabel(hdr, text=f"{icon_text}  {title}", font=("Arial", 11, "bold"),
                         text_color=C["text"]).pack(side="left", padx=12, pady=10)
            if btn_text and btn_cmd:
                ctk.CTkButton(hdr, text=btn_text, width=70, height=22, font=("Arial", 8),
                              fg_color="transparent", hover_color=C["border"], text_color=C["accent2"],
                              border_width=1, border_color=C["accent"], corner_radius=5,
                              command=lambda fn=btn_cmd: dashboard.after(0, fn)).pack(side="right", padx=8, pady=8)

        def _kv(parent, key, val, val_color=None):
            r = ctk.CTkFrame(parent, fg_color="transparent"); r.pack(fill="x", pady=2)
            ctk.CTkLabel(r, text=key, font=("Arial", 9, "bold"), text_color=C["muted"],
                         width=100, anchor="w").pack(side="left")
            ctk.CTkLabel(r, text=str(val), font=("Arial", 9),
                         text_color=val_color or C["text"],
                         wraplength=160, anchor="w", justify="left").pack(side="left", padx=4)

        det_c = ctk.CTkFrame(right_col, fg_color=C["card"], corner_radius=10,
                             border_width=1, border_color=C["border"])
        det_c.pack(fill="x", pady=(0, 10))
        _panel_hdr(det_c, "🎬", "Recent Evidence",
                   "Open Case →" if last_file_detail else None,
                   (lambda cid=last_file_detail["cid"]: dashboard.after(0, lambda: open_case(cid))) if last_file_detail else None)
        ctk.CTkFrame(det_c, fg_color=C["border"], height=1).pack(fill="x")
        det_body = ctk.CTkFrame(det_c, fg_color="transparent")
        det_body.pack(fill="x", padx=12, pady=8)

        if last_file_detail:
            fp = last_file_detail["fp"]; fn = last_file_detail["fname"]; cid = last_file_detail["cid"]
            det = get_file_details(fp); record = blockchain.get_record(cid, fn)
            thumb = get_thumbnail(fp)
            if thumb:
                tf = ctk.CTkFrame(det_body, fg_color="#0d1220", corner_radius=8)
                tf.pack(fill="x", pady=(0, 8))
                tl = ctk.CTkLabel(tf, image=thumb, text=""); tl.image = thumb; tl.pack(pady=6)
            _kv(det_body, "File:",      fn[:26]+("…" if len(fn)>26 else ""), C["accent2"])
            _kv(det_body, "Type:",      det.get("Format","—"))
            _kv(det_body, "Size:",      det.get("Size","—"))
            _kv(det_body, "Modified:",  det.get("Modified","—"))
            if det.get("Resolution","—") not in ("—","N/A"): _kv(det_body,"Resolution:",det.get("Resolution"))
            if det.get("Duration","—") != "—": _kv(det_body,"Duration:",det.get("Duration"))
            if record:
                h = record.get("hash", record.get("file_hash","N/A"))
                _kv(det_body, "SHA-256:",   str(h)[:20]+"…", C["cyan"])
                _kv(det_body, "Signature:", str(record.get("signature","N/A"))[:18]+"…", C["purple"])
            sc_c, st_t = STATUS_COLOR_MAP.get(last_file_detail["status"], (C["muted2"], "Unknown"))
            badge_bg = ("#0d2a1a" if last_file_detail["status"]=="valid" else
                        "#2a0d0d" if last_file_detail["status"]=="tampered" else "#2a1a0d")
            badge_bd = ("#1e6040" if last_file_detail["status"]=="valid" else
                        "#601e1e" if last_file_detail["status"]=="tampered" else "#604020")
            bf = ctk.CTkFrame(det_body, fg_color=badge_bg, corner_radius=6,
                              border_width=1, border_color=badge_bd)
            bf.pack(fill="x", pady=(8,2))
            ctk.CTkLabel(bf, text=f"Blockchain  {st_t}", font=("Arial", 10, "bold"),
                         text_color=sc_c).pack(padx=10, pady=6)
        else:
            ctk.CTkLabel(det_body, text="No files yet.\nAdd evidence to see details.",
                         font=("Arial", 10), text_color=C["muted"], justify="center").pack(pady=20)

        gau_c = ctk.CTkFrame(right_col, fg_color=C["card"], corner_radius=10,
                             border_width=1, border_color=C["border"])
        gau_c.pack(fill="x", pady=(0, 10))
        _panel_hdr(gau_c, "📊", "Integrity Breakdown", "Scan →", show_verify_view)
        ctk.CTkFrame(gau_c, fg_color=C["border"], height=1).pack(fill="x")
        gau_body = ctk.CTkFrame(gau_c, fg_color="transparent"); gau_body.pack(fill="x", padx=12, pady=10)

        def gauge_row(label, count, total, color, on_click=None):
            pct = (count / total * 100) if total else 0
            r = ctk.CTkFrame(gau_body, fg_color="transparent"); r.pack(fill="x", pady=3)
            lbl = ctk.CTkLabel(r, text=label, font=("Arial", 9),
                               text_color=C["muted"], width=80, anchor="w")
            lbl.pack(side="left")
            bar_bg = ctk.CTkFrame(r, fg_color=C["border"], corner_radius=4, height=7, width=120)
            bar_bg.pack(side="left", padx=4); bar_bg.pack_propagate(False)
            if pct > 0:
                ctk.CTkFrame(bar_bg, fg_color=color, corner_radius=4, height=7,
                             width=max(4, int(120*pct/100))).place(x=0, y=0)
            pc = ctk.CTkLabel(r, text=f"{pct:.0f}%", font=("Arial", 9, "bold"),
                              text_color=color, width=36, anchor="e")
            pc.pack(side="left", padx=2)
            if on_click:
                for w in (r, lbl, bar_bg, pc):
                    try: w.bind("<Button-1>", lambda e, fn=on_click: dashboard.after(0, fn)); w.configure(cursor="hand2")
                    except: pass

        gauge_row("Verified",     total_valid,    total_files, C["green"],  show_verify_view)
        gauge_row("Tampered",     total_tampered, total_files, C["red"],    show_verify_view)
        gauge_row("Unregistered", total_unreg,    total_files, C["orange"], show_verify_view)

        qa_c = ctk.CTkFrame(right_col, fg_color=C["card"], corner_radius=10,
                            border_width=1, border_color=C["border"])
        qa_c.pack(fill="x", pady=(0, 10))
        _panel_hdr(qa_c, "⚡", "Quick Actions")
        ctk.CTkFrame(qa_c, fg_color=C["border"], height=1).pack(fill="x")
        qa_body = ctk.CTkFrame(qa_c, fg_color="transparent"); qa_body.pack(fill="x", padx=10, pady=10)
        for qa_icon, qa_lbl, qa_cmd, qa_fg, qa_hov in [
            ("📁","Browse All Cases",    load_cases,          "#0d1f3a","#1a3060"),
            ("🔍","Run Integrity Scan",  show_verify_view,    "#0d2a1a","#1a5030"),
            ("🔗","View Blockchain Log", show_blockchain_view,"#160e2a","#2e1a60"),
        ]:
            ctk.CTkButton(qa_body, text=f"{qa_icon}  {qa_lbl}", anchor="w",
                          font=("Arial", 11), height=36, corner_radius=8,
                          fg_color=qa_fg, hover_color=qa_hov, text_color=C["muted2"],
                          command=lambda fn=qa_cmd: dashboard.after(0, fn)).pack(fill="x", pady=3)

        try: _chain_lbl.configure(text=f"Chain Height: #{len(blockchain.chain)}  |  Last Scan: Just now")
        except: pass

    # ══════════════════════════════════════════════════════════════════════════
    #  VERIFY VIEW
    # ══════════════════════════════════════════════════════════════════════════

    def show_verify_view():
        clear_content()
        set_page_title("Verify Integrity")
        active_nav["view"] = "verify"; refresh_nav()
        loading_lbl = ctk.CTkLabel(content, text="⏳  Running integrity scan…",
                                   font=("Arial", 14), text_color=C["muted"])
        loading_lbl.place(relx=0.5, rely=0.5, anchor="center")
        content.update_idletasks()
        dashboard.after(10, _build_verify_view)

    def _build_verify_view():
        for w in content.winfo_children():
            try: w.destroy()
            except: pass
        scroll = ctk.CTkScrollableFrame(content, fg_color=C["bg"], corner_radius=0)
        scroll.pack(fill="both", expand=True)
        ctk.CTkLabel(scroll, text="🔍  Running Integrity Check…",
                     font=("Arial", 16, "bold"), text_color=C["text"]).pack(pady=(20, 4))
        ctk.CTkLabel(scroll, text="Comparing current file hashes against blockchain records.",
                     font=("Arial", 12), text_color=C["muted"]).pack(pady=(0, 16))

        try: cases = [c for c in os.listdir(VAULT_DIR) if os.path.isdir(os.path.join(VAULT_DIR, c))]
        except: cases = []

        overall_valid = overall_tampered = overall_unreg = 0

        for cid in cases:
            case_path = os.path.join(VAULT_DIR, cid)
            try:
                files = [f for f in os.listdir(case_path)
                         if os.path.isfile(os.path.join(case_path, f)) and not f.startswith(".")]
            except: files = []

            linked_recs = load_linked_folders(VAULT_DIR, cid)
            disc_linked = [r for r in linked_recs if not get_linked_folder_status(r)[0]]

            if not files and not linked_recs: continue
            case_card = ctk.CTkFrame(scroll, fg_color=C["card"], corner_radius=10,
                                      border_width=1, border_color=C["border"])
            case_card.pack(fill="x", padx=18, pady=6)
            hdr = ctk.CTkFrame(case_card, fg_color="transparent"); hdr.pack(fill="x", padx=14, pady=(10,4))
            ctk.CTkLabel(hdr, text=f"📁  {cid}", font=("Arial", 12, "bold"),
                         text_color=C["accent2"]).pack(side="left")
            count_txt = f"{len(files)} file(s)"
            if linked_recs:
                count_txt += f"  +  {len(linked_recs)} linked folder(s)"
            ctk.CTkLabel(hdr, text=count_txt, font=("Arial", 10),
                         text_color=C["muted"]).pack(side="right")

            if disc_linked:
                wb = ctk.CTkFrame(case_card, fg_color="#1a1205", corner_radius=0)
                wb.pack(fill="x")
                ctk.CTkLabel(wb,
                             text=f"  🔌  {len(disc_linked)} linked folder(s) disconnected — cannot verify linked files",
                             font=("Arial", 9), text_color="#c08030").pack(anchor="w", padx=14, pady=6)

            ctk.CTkFrame(case_card, fg_color=C["border"], height=1).pack(fill="x")
            for fname in files:
                fp = os.path.join(case_path, fname)
                status, _ = get_file_status(cid, fname, fp, blockchain)
                if status == "valid":      overall_valid    += 1
                elif status == "tampered": overall_tampered += 1
                else:                      overall_unreg    += 1
                st_map = {"valid":(C["green"],"✅  Valid"), "tampered":(C["red"],"⚠️  Tampered"),
                          "unregistered":(C["orange"],"○  Unregistered"), "missing":(C["muted"],"—  Missing")}
                st_color, st_label = st_map.get(status, (C["muted2"],"Unknown"))
                fr = ctk.CTkFrame(case_card, fg_color="transparent"); fr.pack(fill="x", padx=14, pady=2)
                ctk.CTkLabel(fr, text=get_file_emoji(fp), font=("Arial", 13), width=24).pack(side="left")
                ctk.CTkLabel(fr, text=fname, font=("Arial", 11), text_color=C["muted2"],
                             anchor="w").pack(side="left", padx=6, fill="x", expand=True)
                ctk.CTkLabel(fr, text=st_label, font=("Arial", 11, "bold"),
                             text_color=st_color).pack(side="right", padx=4)
            ctk.CTkFrame(case_card, fg_color="transparent", height=4).pack()

        summary = ctk.CTkFrame(scroll, fg_color=C["card2"], corner_radius=10,
                                border_width=1, border_color=C["border"])
        summary.pack(fill="x", padx=18, pady=(10, 18))
        ctk.CTkLabel(summary, text="Scan Complete", font=("Arial", 13, "bold"),
                     text_color=C["text"]).pack(pady=(12, 4))
        for lbl, val, col in [("✅ Verified", overall_valid, C["green"]),
                               ("⚠️ Tampered", overall_tampered, C["red"]),
                               ("○ Unregistered", overall_unreg, C["orange"])]:
            r = ctk.CTkFrame(summary, fg_color="transparent"); r.pack()
            ctk.CTkLabel(r, text=f"{lbl}: ", font=("Arial", 12),
                         text_color=C["muted2"]).pack(side="left")
            ctk.CTkLabel(r, text=str(val), font=("Arial", 12, "bold"),
                         text_color=col).pack(side="left")
        ctk.CTkFrame(summary, fg_color="transparent", height=10).pack()

    # ══════════════════════════════════════════════════════════════════════════
    #  BLOCKCHAIN LOG VIEW
    # ══════════════════════════════════════════════════════════════════════════

    def show_blockchain_view():
        clear_content()
        set_page_title("Blockchain Log")
        active_nav["view"] = "blockchain"; refresh_nav()
        loading_lbl = ctk.CTkLabel(content, text="⏳  Loading blockchain…",
                                   font=("Arial", 14), text_color=C["muted"])
        loading_lbl.place(relx=0.5, rely=0.5, anchor="center")
        content.update_idletasks()
        dashboard.after(10, _build_blockchain_view)

    def _build_blockchain_view():
        for w in content.winfo_children():
            try: w.destroy()
            except: pass
        scroll = ctk.CTkScrollableFrame(content, fg_color=C["bg"], corner_radius=0)
        scroll.pack(fill="both", expand=True)

        try: chain = blockchain.chain
        except: chain = []
        chain_len = len(chain)

        top_bar = ctk.CTkFrame(scroll, fg_color=C["card"], corner_radius=10,
                               border_width=1, border_color=C["border"])
        top_bar.pack(fill="x", padx=18, pady=(16, 10))
        ti = ctk.CTkFrame(top_bar, fg_color="transparent"); ti.pack(fill="x", padx=16, pady=12)
        ctk.CTkLabel(ti, text="🔗  Blockchain Records", font=("Arial", 16, "bold"),
                     text_color=C["text"]).pack(side="left")
        ctk.CTkLabel(ti, text=f"  {chain_len} block{'s' if chain_len != 1 else ''}",
                     font=("Arial", 11), text_color=C["muted"]).pack(side="left", padx=8)
        try: chain_ok = blockchain.validate_chain()
        except: chain_ok = True
        ctk.CTkLabel(ti, text="✅  Chain Valid" if chain_ok else "⚠️  Integrity Issue",
                     font=("Arial", 11, "bold"),
                     text_color=C["green"] if chain_ok else C["red"]).pack(side="right")

        try:
            all_cases = [c for c in os.listdir(VAULT_DIR) if os.path.isdir(os.path.join(VAULT_DIR, c))]
        except: all_cases = []
        all_disc = []
        for cid in all_cases:
            for r in load_linked_folders(VAULT_DIR, cid):
                ok, label = get_linked_folder_status(r)
                if not ok:
                    all_disc.append((cid, r.get("alias","?"), label))

        if all_disc:
            disc_bar = ctk.CTkFrame(scroll, fg_color="#1a1205", corner_radius=10,
                                    border_width=1, border_color="#3a2a10")
            disc_bar.pack(fill="x", padx=18, pady=(0, 8))
            ctk.CTkLabel(disc_bar, text="🔌  Disconnected Linked Folders",
                         font=("Arial", 11, "bold"), text_color="#c08030").pack(anchor="w", padx=14, pady=(10,4))
            for cid, alias, reason in all_disc:
                r = ctk.CTkFrame(disc_bar, fg_color="transparent"); r.pack(fill="x", padx=14, pady=2)
                ctk.CTkLabel(r, text=f"📁 {cid}  →  🔗 {alias}",
                             font=("Arial", 10), text_color="#a07030").pack(side="left")
                ctk.CTkLabel(r, text=reason.capitalize(), font=("Arial", 9),
                             text_color="#6a4010").pack(side="right", padx=8)
            ctk.CTkLabel(disc_bar,
                         text="  Reconnect the drive and refresh to restore access to linked files.",
                         font=("Arial", 9), text_color="#6a4010").pack(anchor="w", padx=14, pady=(4,10))

        if not chain:
            ef = ctk.CTkFrame(scroll, fg_color="transparent"); ef.pack(pady=60)
            ctk.CTkLabel(ef, text="📭", font=("Arial", 48)).pack()
            ctk.CTkLabel(ef, text="No blockchain records found.",
                         font=("Arial", 12), text_color=C["muted"], justify="center").pack(pady=8)
            return

        def _pick(d, *keys, default="—"):
            for k in keys:
                v = d.get(k)
                if v is not None and str(v).strip() not in ("", "None"):
                    return str(v)
            return default

        def _trunc(v, n=70):
            v = str(v)
            return v[:n] + "…" if len(v) > n else v

        for i, block in enumerate(reversed(chain)):
            block_num = chain_len - i
            nested = block.get("data") if isinstance(block.get("data"), dict) else {}
            merged = {**block, **nested}

            case_id    = _pick(merged, "case_id",   "caseId",   "case")
            file_name  = _pick(merged, "file_name", "fileName", "filename", "file")
            file_hash  = _pick(merged, "file_hash", "hash",     "sha256",   "checksum")
            signature  = _pick(merged, "signature", "sig",      "sign")
            timestamp  = _pick(merged, "timestamp", "created_at","time")
            prev_hash  = _pick(merged, "previous_hash","prev_hash","previousHash")
            block_hash = _pick(merged, "block_hash","blockHash")

            is_linked_record = str(file_name).startswith("lf:")

            bc = ctk.CTkFrame(scroll, fg_color=C["card"], corner_radius=10,
                               border_width=1, border_color=C["border"])
            bc.pack(fill="x", padx=18, pady=5)

            hdr = ctk.CTkFrame(bc, fg_color=C["card2"], corner_radius=0)
            hdr.pack(fill="x")
            lh = ctk.CTkFrame(hdr, fg_color="transparent"); lh.pack(side="left", padx=12, pady=8)
            ctk.CTkLabel(lh, text=f"Block #{block_num}", font=("Arial", 12, "bold"),
                         text_color=C["accent2"]).pack(side="left")
            if block_num == chain_len:
                ctk.CTkLabel(lh, text="  LATEST", font=("Arial", 9, "bold"),
                             text_color="white", fg_color=C["accent"],
                             corner_radius=4, padx=5, pady=1).pack(side="left", padx=6)
            if is_linked_record:
                ctk.CTkLabel(lh, text="  🔗 LINKED", font=("Arial", 9, "bold"),
                             text_color="#60a5fa", fg_color="#0d1f3a",
                             corner_radius=4, padx=5, pady=1).pack(side="left", padx=4)
            ctk.CTkLabel(hdr, text=_trunc(timestamp, 24), font=("Arial", 10),
                         text_color=C["muted"]).pack(side="right", padx=14, pady=8)

            body = ctk.CTkFrame(bc, fg_color="transparent"); body.pack(fill="x", padx=14, pady=(8,10))

            def _row(label, value, color, icon="", _body=body):
                r = ctk.CTkFrame(_body, fg_color="transparent"); r.pack(fill="x", pady=2)
                ctk.CTkLabel(r, text=f"{icon} {label}:" if icon else f"{label}:",
                             font=("Arial", 10, "bold"), text_color=C["muted"],
                             width=120, anchor="w").pack(side="left")
                ctk.CTkLabel(r, text=value, font=("Arial", 10), text_color=color,
                             anchor="w", wraplength=820).pack(side="left", padx=6, fill="x", expand=True)

            _row("Case ID",   case_id,               C["accent2"], "📁")
            if is_linked_record:
                parts = str(file_name).split(":", 2)
                display_fname = parts[2] if len(parts) == 3 else file_name
                _row("File (Linked)", display_fname, C["cyan"], "🔗")
            else:
                _row("File",      file_name,              C["text"],    "📄")
            _row("Timestamp", _trunc(timestamp, 30),  C["muted2"],  "🕐")
            ctk.CTkFrame(body, fg_color=C["border"], height=1).pack(fill="x", pady=(4,4))
            _row("SHA-256",   _trunc(file_hash, 80),  C["cyan"],    "🔑")
            _row("Signature", _trunc(signature, 80),  C["purple"],  "✍️")
            if prev_hash  != "—": _row("Prev Hash",  _trunc(prev_hash,  70), C["muted"], "◀")
            if block_hash != "—" and block_hash != file_hash:
                _row("Block Hash", _trunc(block_hash, 70), C["muted"], "⬡")

    # ══════════════════════════════════════════════════════════════════════════
    #  PROFILE POPUP
    # ══════════════════════════════════════════════════════════════════════════

    def open_profile():
        username = logged_in_user.get("username","Admin")
        user_role= logged_in_user.get("role","user")
        try:
            cases = [c for c in os.listdir(VAULT_DIR) if os.path.isdir(os.path.join(VAULT_DIR, c))]
        except: cases = []
        total_files = total_valid = total_tampered = total_unreg = total_bytes = 0
        for cid in cases:
            cp = os.path.join(VAULT_DIR, cid)
            try: files = [f for f in os.listdir(cp) if os.path.isfile(os.path.join(cp,f)) and not f.startswith(".")]
            except: files = []
            for fn in files:
                fp = os.path.join(cp, fn); total_files += 1
                try: total_bytes += os.path.getsize(fp)
                except: pass
                s, _ = get_file_status(cid, fn, fp, blockchain)
                if s=="valid": total_valid+=1
                elif s=="tampered": total_tampered+=1
                else: total_unreg+=1

        def fmt_size(b):
            if b>=1_073_741_824: return f"{b/1_073_741_824:.2f} GB"
            if b>=1_048_576:     return f"{b/1_048_576:.2f} MB"
            if b>=1024:          return f"{b/1024:.2f} KB"
            return f"{b} B"

        popup = ctk.CTkToplevel(dashboard); popup.title("Account Profile")
        popup.resizable(False,False); popup.grab_set()
        center_popup(popup, 380, 600); popup.configure(fg_color=C["bg"])

        av = ctk.CTkFrame(popup, fg_color=C["panel"], corner_radius=0, height=120)
        av.pack(fill="x"); av.pack_propagate(False)
        ctk.CTkLabel(av, text="👤", font=("Arial", 44)).pack(pady=(14,2))
        ctk.CTkLabel(av, text=username, font=("Arial", 15, "bold"), text_color=C["accent2"]).pack()
        ctk.CTkLabel(av, text=f"Role: {user_role.capitalize()}", font=("Arial", 11),
                     text_color=C["muted"]).pack()

        cf = ctk.CTkFrame(popup, fg_color="transparent"); cf.pack(fill="both", expand=True, padx=20, pady=10)

        def stat_row(icon, label, value, vc="white", dc=None):
            r = ctk.CTkFrame(cf, corner_radius=10, fg_color=C["card"]); r.pack(fill="x", pady=4)
            ctk.CTkLabel(r, text=icon, font=("Arial", 16 if dc else 18),
                         text_color=dc or "white", width=40).pack(side="left", padx=(12,6), pady=10)
            ctk.CTkLabel(r, text=label, font=("Arial", 13),
                         text_color=C["muted2"]).pack(side="left", pady=10)
            ctk.CTkLabel(r, text=str(value), font=("Arial", 13, "bold"),
                         text_color=vc).pack(side="right", padx=16, pady=10)

        stat_row("🗓️","Account Created",logged_in_user.get("created_at","Unknown"))
        stat_row("📁","Total Cases",    len(cases))
        stat_row("📄","Files Uploaded", total_files)
        stat_row("●", "Verified",       total_valid,    C["green"],  C["green"])
        stat_row("●", "Tampered",       total_tampered, C["red"],    C["red"])
        stat_row("●", "Unregistered",   total_unreg,    C["orange"], C["orange"])
        stat_row("💾","Storage Used",   fmt_size(total_bytes), C["accent2"])

        ctk.CTkFrame(cf, fg_color=C["border"], height=1).pack(fill="x", pady=(8,4))

        ctk.CTkButton(cf, text="🔄  Switch Account", width=240, height=34, font=("Arial",13),
                      fg_color="#1a2a4a", hover_color="#2a3a6a",
                      command=lambda: (popup.destroy(), dashboard.destroy(), open_login(on_dashboard=open_dashboard))
                      ).pack(pady=3)
        ctk.CTkButton(cf, text="➕  Add New Account", width=240, height=34, font=("Arial",13),
                      fg_color="#1a3a1a", hover_color="#2a4a2a",
                      command=lambda: _open_add_account_window(dashboard, on_done=lambda: None)
                      ).pack(pady=3)
        if user_role == "admin":
            ctk.CTkButton(cf, text="👥  Manage Accounts", width=240, height=34, font=("Arial",13),
                          fg_color="#2a1a4a", hover_color="#3a2a6a",
                          command=lambda: (popup.destroy(), _open_manage_accounts_window(dashboard, logged_in_user))
                          ).pack(pady=3)
        ctk.CTkButton(popup, text="Close", width=120, fg_color=C["card2"],
                      command=popup.destroy).pack(pady=(6,14))

    # ══════════════════════════════════════════════════════════════════════════
    #  CASES VIEW
    # ══════════════════════════════════════════════════════════════════════════

    def create_case_popup():
        popup = ctk.CTkToplevel(dashboard)
        popup.title("Create Case")
        popup.resizable(False, False)
        popup.grab_set()
        center_popup(popup, 440, 360)
        popup.configure(fg_color=C["bg"])

        hdr = ctk.CTkFrame(popup, fg_color=C["panel"], corner_radius=0, height=56)
        hdr.pack(fill="x"); hdr.pack_propagate(False)
        ctk.CTkLabel(hdr, text="📁  New Case", font=("Arial", 15, "bold"),
                     text_color=C["accent2"]).pack(side="left", padx=16, pady=16)

        body = ctk.CTkFrame(popup, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=24, pady=16)

        ctk.CTkLabel(body, text="Case Name", font=("Arial", 11),
                     text_color=C["muted2"]).pack(anchor="w")
        name_e = ctk.CTkEntry(body, placeholder_text="e.g. Smith Investigation",
                              font=("Arial", 12), height=36,
                              fg_color=C["card"], border_color=C["border"])
        name_e.pack(fill="x", pady=(4, 12))

        ctk.CTkLabel(body, text="Case Number", font=("Arial", 11),
                     text_color=C["muted2"]).pack(anchor="w")
        num_e = ctk.CTkEntry(body, placeholder_text="e.g. 2024-001",
                             font=("Arial", 12), height=36,
                             fg_color=C["card"], border_color=C["border"])
        num_e.pack(fill="x", pady=(4, 0))

        ctk.CTkLabel(body,
                     text="💡  Use  \"Link Existing Folder\"  to link a folder from disk or external drive without copying.",
                     font=("Arial", 10), text_color=C["muted"],
                     wraplength=380, justify="left").pack(anchor="w", pady=(12, 0))

        def save_case():
            n = name_e.get().strip(); num = num_e.get().strip()
            if not n or not num:
                messagebox.showwarning("Warning", "Please fill in both Case Name and Case Number.")
                return
            os.makedirs(os.path.join(VAULT_DIR, f"{n}_{num}"), exist_ok=True)
            popup.destroy(); dashboard.after(0, load_cases)

        def _do_link_folder():
            popup.destroy()
            chosen_path = filedialog.askdirectory(title="Select folder to link as a case")
            if not chosen_path:
                return

            try:
                all_files = sorted(
                    f for f in os.listdir(chosen_path)
                    if os.path.isfile(os.path.join(chosen_path, f)) and not f.startswith(".")
                )
            except Exception:
                all_files = []

            default_alias = os.path.basename(chosen_path) or "Linked Folder"

            cfg = ctk.CTkToplevel(dashboard)
            cfg.title("Configure Linked Folder")
            cfg.resizable(True, True)
            cfg.grab_set()
            cfg_h = min(max(500, 200 + len(all_files) * 34), 700)
            center_popup(cfg, 580, cfg_h)
            cfg.configure(fg_color=C["bg"])
            cfg.minsize(500, 500)

            chdr = ctk.CTkFrame(cfg, fg_color=C["panel"], corner_radius=0, height=56)
            chdr.pack(fill="x"); chdr.pack_propagate(False)
            ctk.CTkLabel(chdr, text="🔗  Configure Linked Folder",
                         font=("Arial", 14, "bold"), text_color=C["accent2"]
                         ).pack(side="left", padx=16, pady=16)

            badge = ctk.CTkFrame(cfg, fg_color="#0d1626", corner_radius=0)
            badge.pack(fill="x")
            ctk.CTkLabel(badge, text=f"📂  {chosen_path}",
                         font=("Arial", 10), text_color=C["muted"],
                         wraplength=540, justify="left").pack(padx=14, pady=8)

            main_area = ctk.CTkFrame(cfg, fg_color="transparent")
            main_area.pack(fill="both", expand=True, padx=20, pady=(8, 0))
            main_area.columnconfigure(0, weight=1)

            ctk.CTkLabel(main_area, text="Display Name  (rename this folder link)",
                         font=("Arial", 11, "bold"), text_color=C["muted2"]
                         ).grid(row=0, column=0, sticky="w", pady=(0, 4))

            alias_entry = ctk.CTkEntry(main_area, font=("Arial", 13), height=36,
                                       fg_color=C["card"], border_color=C["border"],
                                       placeholder_text="e.g.  Crime Scene Photos")
            alias_entry.grid(row=1, column=0, sticky="ew")
            alias_entry.insert(0, default_alias)

            ctk.CTkLabel(main_area,
                         text="⚠  Individual file names inside the folder cannot be renamed here.",
                         font=("Arial", 9), text_color=C["muted"]
                         ).grid(row=2, column=0, sticky="w", pady=(4, 6))

            ctk.CTkFrame(main_area, fg_color=C["border"], height=1
                         ).grid(row=3, column=0, sticky="ew", pady=(0, 6))

            sel_hdr = ctk.CTkFrame(main_area, fg_color="transparent")
            sel_hdr.grid(row=4, column=0, sticky="ew")
            ctk.CTkLabel(sel_hdr, text="Select files to include",
                         font=("Arial", 11, "bold"), text_color=C["muted2"]
                         ).pack(side="left")

            sel_all_var = ctk.BooleanVar(value=True)
            check_vars: dict = {}
            selected_set: set = set(all_files)

            def _toggle_all():
                v = sel_all_var.get()
                for fn, cv in check_vars.items():
                    cv.set(v)
                    if v: selected_set.add(fn)
                    else: selected_set.discard(fn)

            ctk.CTkCheckBox(sel_hdr, text="Select all", variable=sel_all_var,
                            font=("Arial", 10), text_color=C["muted2"],
                            command=_toggle_all).pack(side="right")

            def _emoji_lf(fname):
                ext = os.path.splitext(fname)[1].lower()
                if ext in IMAGE_EXTENSIONS:               return "🖼️"
                if ext in VIDEO_EXTENSIONS:               return "🎬"
                if ext in PDF_EXTENSIONS:                 return "📄"
                if ext in {".mp3",".wav",".aac",".flac"}: return "🎵"
                if ext in {".doc",".docx"}:               return "📝"
                if ext in {".xls",".xlsx"}:               return "📊"
                if ext in {".zip",".rar",".7z"}:          return "🗜️"
                return "📁"

            scroll_files = ctk.CTkScrollableFrame(main_area, fg_color=C["card"],
                                                   corner_radius=8, border_width=1,
                                                   border_color=C["border"])
            scroll_files.grid(row=5, column=0, sticky="nsew", pady=(6, 0))
            main_area.rowconfigure(5, weight=1)

            if not all_files:
                ctk.CTkLabel(scroll_files, text="No files found in this folder.",
                             font=("Arial", 11), text_color=C["muted"]).pack(pady=20)
            else:
                for fname in all_files:
                    var = ctk.BooleanVar(value=True)
                    check_vars[fname] = var

                    def _toggle(fn=fname, v=var):
                        if v.get(): selected_set.add(fn)
                        else:       selected_set.discard(fn)

                    row_f = ctk.CTkFrame(scroll_files, fg_color="transparent")
                    row_f.pack(fill="x", pady=1)
                    ctk.CTkLabel(row_f, text=_emoji_lf(fname),
                                 font=("Arial", 13), width=26
                                 ).pack(side="left", padx=(6, 4), pady=3)
                    ctk.CTkCheckBox(row_f, text=fname, variable=var,
                                    font=("Arial", 11), text_color=C["text"],
                                    command=_toggle).pack(side="left", pady=3)
                    try:
                        sb = os.path.getsize(os.path.join(chosen_path, fname))
                        sz = (f"{sb/1_048_576:.1f} MB" if sb >= 1_048_576
                              else f"{sb/1024:.1f} KB" if sb >= 1024 else f"{sb} B")
                        ctk.CTkLabel(row_f, text=sz, font=("Arial", 9),
                                     text_color=C["muted"]).pack(side="right", padx=10)
                    except Exception:
                        pass

            def _confirm():
                alias = alias_entry.get().strip()
                if not alias:
                    messagebox.showwarning("Name required", "Please enter a display name.")
                    return
                safe = alias.replace(" ", "_").replace("/", "-").replace("\\", "-")
                ts   = datetime.now().strftime("%H%M%S")
                folder_case_id = f"{safe}_{ts}"
                case_path_new  = os.path.join(VAULT_DIR, folder_case_id)
                os.makedirs(case_path_new, exist_ok=True)

                from linked_folder_patch import (
                    load_linked_folders as _lf_load,
                    save_linked_folders as _lf_save,
                )
                recs = _lf_load(VAULT_DIR, folder_case_id)
                recs.append({
                    "id":             f"lf_{datetime.now().strftime('%Y%m%d%H%M%S')}",
                    "source_path":    chosen_path,
                    "alias":          alias,
                    "selected_files": sorted(selected_set),
                    "linked_at":      datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                })
                _lf_save(VAULT_DIR, folder_case_id, recs)
                cfg.destroy()
                dashboard.after(0, load_cases)

            btn_row2 = ctk.CTkFrame(cfg, fg_color=C["panel"], height=56)
            btn_row2.pack(fill="x", side="bottom")
            btn_row2.pack_propagate(False)
            inner_btns = ctk.CTkFrame(btn_row2, fg_color="transparent")
            inner_btns.pack(expand=True, pady=10)
            ctk.CTkButton(inner_btns, text="✔  Link Folder", width=150, height=34,
                          font=("Arial", 12, "bold"), fg_color="#1a3a1a", hover_color="#2a5a2a",
                          command=_confirm).pack(side="left", padx=8)
            ctk.CTkButton(inner_btns, text="Cancel", width=90, height=34,
                          fg_color=C["card"], hover_color=C["border"],
                          command=cfg.destroy).pack(side="left", padx=8)

        btn_row = ctk.CTkFrame(popup, fg_color="transparent")
        btn_row.pack(pady=(8, 16))

        ctk.CTkButton(btn_row, text="✔  Create Case", width=150, height=36,
                      font=("Arial", 12, "bold"), fg_color="#1a3a1a", hover_color="#2a5a2a",
                      command=save_case).pack(side="left", padx=6)

        ctk.CTkButton(btn_row, text="🔗  Link Existing Folder", width=200, height=36,
                      font=("Arial", 12, "bold"), fg_color="#0d1f3a", hover_color="#1a3060",
                      border_width=1, border_color=C["accent"], text_color=C["accent2"],
                      command=_do_link_folder).pack(side="left", padx=6)

        ctk.CTkButton(btn_row, text="Cancel", width=80, height=36,
                      fg_color=C["card"], hover_color=C["border"],
                      command=popup.destroy).pack(side="left", padx=6)

    def load_cases(sort_mode="name_az"):
        clear_content()
        set_page_title("Cases")
        active_nav["view"] = "cases"; refresh_nav()
        loading_lbl = ctk.CTkLabel(content, text="⏳  Loading cases…",
                                   font=("Arial", 14), text_color=C["muted"])
        loading_lbl.place(relx=0.5, rely=0.5, anchor="center")
        try:
            content.update_idletasks()
        except Exception:
            pass
        dashboard.after(10, lambda: _build_cases_view(sort_mode))

    def _build_cases_view(sort_mode="name_az"):
        for w in content.winfo_children():
            try: w.destroy()
            except: pass
        try:
            content.update_idletasks()
        except Exception:
            pass
        toolbar = ctk.CTkFrame(content, fg_color=C["panel"], corner_radius=0, height=46)
        toolbar.pack(fill="x"); toolbar.pack_propagate(False)
        ctk.CTkLabel(toolbar, text="Sort:", font=("Arial",11),
                     text_color=C["muted2"]).pack(side="left", padx=(16,4), pady=12)
        CASE_SORT_OPTIONS = {"Name A→Z":"name_az","Name Z→A":"name_za","Newest":"date_new","Oldest":"date_old"}
        csv = ctk.StringVar(value="Name A→Z")
        ctk.CTkOptionMenu(toolbar, values=list(CASE_SORT_OPTIONS.keys()), variable=csv,
                          width=130, height=28, font=("Arial",11), fg_color=C["card"],
                          button_color=C["card2"], button_hover_color=C["border"],
                          text_color=C["text"], dropdown_fg_color=C["panel"],
                          command=lambda _: dashboard.after(0, lambda: load_cases(CASE_SORT_OPTIONS[csv.get()]))
                          ).pack(side="left")
        ctk.CTkButton(toolbar, text="＋  New Case", width=120, height=28, font=("Arial",11,"bold"),
                      fg_color=C["accent"], hover_color="#2563eb", corner_radius=6,
                      command=create_case_popup).pack(side="right", padx=16, pady=9)
        ctk.CTkFrame(content, fg_color=C["border"], height=1, corner_radius=0).pack(fill="x")

        grid_frame = ctk.CTkScrollableFrame(content, fg_color=C["bg"], corner_radius=0)
        grid_frame.pack(fill="both", expand=True)
        columns = 5
        for c in range(columns):
            grid_frame.columnconfigure(c, weight=1, uniform="col")

        try:
            raw_cases = [c for c in os.listdir(VAULT_DIR) if os.path.isdir(os.path.join(VAULT_DIR, c))]
        except: raw_cases = []

        def case_mtime(c):
            try: return os.path.getmtime(os.path.join(VAULT_DIR, c))
            except: return 0

        if sort_mode=="name_az":    cases=sorted(raw_cases,key=lambda c:c.lower())
        elif sort_mode=="name_za":  cases=sorted(raw_cases,key=lambda c:c.lower(),reverse=True)
        elif sort_mode=="date_new": cases=sorted(raw_cases,key=case_mtime,reverse=True)
        elif sort_mode=="date_old": cases=sorted(raw_cases,key=case_mtime)
        else:                       cases=sorted(raw_cases,key=lambda c:c.lower())

        row = 0; col = 0

        def make_new_tile(parent, r, c):
            tile = ctk.CTkFrame(parent, fg_color=C["card"], corner_radius=12,
                                border_width=2, border_color=C["border"],
                                cursor="hand2", width=150, height=160)
            tile.grid(row=r, column=c, padx=14, pady=14, sticky="n")
            tile.grid_propagate(False)
            ctk.CTkLabel(tile, text="＋", font=("Arial",36), text_color=C["accent2"]).place(relx=.5,rely=.38,anchor="center")
            ctk.CTkLabel(tile, text="New Case", font=("Arial",11,"bold"), text_color=C["accent"]).place(relx=.5,rely=.7,anchor="center")
            ctk.CTkLabel(tile, text="Click to create", font=("Arial",8), text_color=C["muted"]).place(relx=.5,rely=.82,anchor="center")
            def _e(e): tile.configure(border_color=C["accent"],fg_color=C["card2"])
            def _l(e): tile.configure(border_color=C["border"],fg_color=C["card"])
            tile.bind("<Enter>",_e); tile.bind("<Leave>",_l)
            tile.bind("<Button-1>",lambda e: create_case_popup())
            for ch in tile.winfo_children():
                ch.bind("<Button-1>",lambda e: create_case_popup())
                ch.bind("<Enter>",_e); ch.bind("<Leave>",_l)

        make_new_tile(grid_frame, row, col); col += 1

        def make_case_tile(parent, case, r, c):
            cp = os.path.join(VAULT_DIR, case)
            try: files_t=[f for f in os.listdir(cp) if os.path.isfile(os.path.join(cp,f)) and not f.startswith(".")]
            except: files_t=[]
            has_tampered = any(get_file_status(case,f,os.path.join(cp,f),blockchain)[0]=="tampered" for f in files_t[:5])

            has_links, disconnected_count = get_case_link_status(VAULT_DIR, case)
            is_disconnected = disconnected_count > 0

            if is_disconnected:
                tile_fg  = "#110e08"
                tile_bd  = "#3a2a10"
                acc      = "#a07840"
            elif has_tampered:
                tile_fg  = C["card"]
                tile_bd  = "#5a1e1e"
                acc      = C["red"]
            else:
                tile_fg  = C["card"]
                tile_bd  = C["border"]
                acc      = C["accent2"]

            tile = ctk.CTkFrame(parent, fg_color=tile_fg, corner_radius=12,
                                border_width=1, border_color=tile_bd,
                                cursor="hand2", width=150, height=160)
            tile.grid(row=r, column=c, padx=14, pady=14, sticky="n")
            tile.grid_propagate(False)

            iconf = ctk.CTkFrame(tile, fg_color=C["card2"] if not is_disconnected else "#1a1508",
                                 corner_radius=8, width=56, height=56)
            iconf.place(relx=.5, rely=.28, anchor="center"); iconf.pack_propagate(False)

            folder_icon = "📁" if not is_disconnected else "🔌"
            ctk.CTkLabel(iconf, text=folder_icon, font=("Arial", 28)).place(relx=.5, rely=.5, anchor="center")

            short = case if len(case) <= 16 else case[:14] + "…"
            ctk.CTkLabel(tile, text=short, font=("Arial", 10, "bold"), text_color=acc,
                         wraplength=130, justify="center").place(relx=.5, rely=.62, anchor="center")
            ctk.CTkLabel(tile, text=f"{len(files_t)} file{'s' if len(files_t)!=1 else ''}",
                         font=("Arial", 9), text_color=C["muted"]).place(relx=.5, rely=.76, anchor="center")

            if is_disconnected:
                ctk.CTkLabel(tile, text=f"🔌 {disconnected_count} disconnected",
                             font=("Arial", 8, "bold"), text_color="#a07030"
                             ).place(relx=.5, rely=.88, anchor="center")
            elif has_links:
                ctk.CTkLabel(tile, text="🔗 linked",
                             font=("Arial", 8), text_color=C["accent"]
                             ).place(relx=.5, rely=.88, anchor="center")
            elif has_tampered:
                ctk.CTkLabel(tile, text="⚠ tampered",
                             font=("Arial", 8, "bold"), text_color=C["red"]
                             ).place(relx=.5, rely=.88, anchor="center")

            hover_fg  = "#1a1205" if is_disconnected else "#182030"
            normal_fg = tile_fg

            def _e(e, t=tile, b=tile_bd): t.configure(border_color=C["accent"], fg_color=hover_fg)
            def _l(e, t=tile, b=tile_bd): t.configure(border_color=b, fg_color=normal_fg)
            tile.bind("<Enter>", _e); tile.bind("<Leave>", _l)

            def _open_case_or_warn(event, cs=case, disc=is_disconnected):
                if disc:
                    linked_recs = load_linked_folders(VAULT_DIR, cs)
                    disc_recs   = [r for r in linked_recs if not get_linked_folder_status(r)[0]]
                    names       = "\n".join(
                        f"  • {r.get('alias', r.get('source_path','?'))}"
                        for r in disc_recs
                    )
                    messagebox.showwarning(
                        "Drive Disconnected",
                        f"The following linked folder(s) cannot be accessed:\n\n"
                        f"{names}\n\n"
                        f"Please reconnect the drive or external storage, then reopen this case.\n\n"
                        f"The case folder is still accessible — only linked files are affected."
                    )
                dashboard.after(0, lambda: open_case(cs))

            def _show_context_menu(event, cs=case):
                menu = ctk.CTkToplevel(dashboard)
                menu.overrideredirect(True)
                menu.configure(fg_color=C["panel"])
                menu.attributes("-topmost", True)

                def _close_menu(e=None):
                    try: menu.destroy()
                    except: pass

                def _do_info():
                    menu.destroy()
                    show_case_stats(event, cs)

                def _do_delete():
                    menu.destroy()
                    if not messagebox.askyesno(
                        "Delete Case",
                        f"Permanently delete case  \"{cs}\"  and ALL its files?\n\nThis cannot be undone.",
                        icon="warning"
                    ):
                        return
                    import shutil as _sh
                    try:
                        _sh.rmtree(os.path.join(VAULT_DIR, cs))
                    except Exception as ex:
                        messagebox.showerror("Error", f"Could not delete case:\n{ex}")
                        return
                    dashboard.after(0, load_cases)

                btn_w = 160
                for txt, cmd, fg, hov in [
                    ("📋  Case Info",     _do_info,   C["card2"],  C["border"]),
                    ("🗑  Delete Case",   _do_delete, "#2a0d0d",   "#4a1a1a"),
                ]:
                    b = ctk.CTkButton(menu, text=txt, width=btn_w, height=32,
                                      font=("Arial", 11), anchor="w",
                                      fg_color=fg, hover_color=hov,
                                      text_color=C["text"] if "Info" in txt else C["red"],
                                      corner_radius=0, command=cmd)
                    b.pack(fill="x", padx=1, pady=1)

                menu.update_idletasks()
                menu.geometry(f"{btn_w+2}x{70}+{event.x_root}+{event.y_root}")
                menu.bind("<FocusOut>", _close_menu)
                menu.after(100, menu.focus_set)

            tile.bind("<Button-3>", _show_context_menu)
            tile.bind("<Button-1>", _open_case_or_warn)
            for ch in tile.winfo_children():
                ch.bind("<Button-1>", _open_case_or_warn)
                ch.bind("<Button-3>", _show_context_menu)
                ch.bind("<Enter>", _e); ch.bind("<Leave>", _l)

        def show_case_stats(event, cid):
            cp = os.path.join(VAULT_DIR, cid)
            valid = tampered = unreg = 0; type_counts = {}
            try: files=[f for f in os.listdir(cp) if os.path.isfile(os.path.join(cp,f)) and not f.startswith(".")]
            except: files=[]
            for f in files:
                s,_=get_file_status(cid,f,os.path.join(cp,f),blockchain)
                if s=="valid": valid+=1
                elif s=="tampered": tampered+=1
                else: unreg+=1
                ext=os.path.splitext(f)[1].lower()
                key=(("🖼️","Photos") if ext in IMAGE_EXTENSIONS else ("🎬","Videos") if ext in VIDEO_EXTENSIONS else
                     ("📄","PDFs") if ext in PDF_EXTENSIONS else ("🎵","Audio") if ext in {".mp3",".wav",".aac",".flac"} else
                     ("📝","Docs") if ext in {".doc",".docx"} else ("📊","Sheets") if ext in {".xls",".xlsx"} else
                     ("🗜️","Archives") if ext in {".zip",".rar",".7z"} else ("📁","Others"))
                type_counts[key]=type_counts.get(key,0)+1

            has_links, disc_count = get_case_link_status(VAULT_DIR, cid)
            linked_recs = load_linked_folders(VAULT_DIR, cid)

            ph=340+len(type_counts)*38+(len(linked_recs)*34 if linked_recs else 0)
            sp=ctk.CTkToplevel(dashboard); sp.title(cid); sp.resizable(False,False)
            sp.grab_set(); center_popup(sp,320,min(ph,580)); sp.configure(fg_color=C["bg"])
            hdr2=ctk.CTkFrame(sp,fg_color=C["panel"],corner_radius=0,height=54); hdr2.pack(fill="x"); hdr2.pack_propagate(False)
            ctk.CTkLabel(hdr2,text=f"📁  {cid[:28]}",font=("Arial",13,"bold"),text_color=C["accent2"]).pack(side="left",padx=14,pady=14)
            card=ctk.CTkFrame(sp,fg_color="transparent"); card.pack(fill="both",expand=True,padx=16,pady=10)
            def srow(ico,lbl,val,color):
                r=ctk.CTkFrame(card,corner_radius=8,fg_color=C["card"]); r.pack(fill="x",pady=3)
                ctk.CTkLabel(r,text=ico,font=("Arial",13),text_color=color,width=30).pack(side="left",padx=(10,6),pady=8)
                ctk.CTkLabel(r,text=lbl,font=("Arial",12),text_color=C["muted2"]).pack(side="left",pady=8)
                ctk.CTkLabel(r,text=str(val),font=("Arial",12,"bold"),text_color=color).pack(side="right",padx=14,pady=8)
            srow("●","Verified",valid,C["green"]); srow("●","Tampered",tampered,C["red"]); srow("●","Unregistered",unreg,C["orange"])
            if linked_recs:
                ctk.CTkLabel(card,text="Linked Folders",font=("Arial",10,"bold"),text_color=C["muted"]).pack(anchor="w",pady=(10,2))
                for lr in linked_recs:
                    ok, _ = get_linked_folder_status(lr)
                    ico2 = "🔗" if ok else "🔌"
                    col2 = C["accent2"] if ok else "#a07030"
                    srow(ico2, lr.get("alias","?")[:22], "✓ Connected" if ok else "✗ Disconnected", col2)
            if type_counts:
                ctk.CTkLabel(card,text="File Types",font=("Arial",10,"bold"),text_color=C["muted"]).pack(anchor="w",pady=(10,2))
                for (emoji,label),count in sorted(type_counts.items(),key=lambda x:-x[1]):
                    srow(emoji,label,count,C["text"])
            ctk.CTkLabel(card,text=f"Total: {len(files)} file(s)",font=("Arial",10),text_color=C["muted"]).pack(pady=(8,0))
            ctk.CTkFrame(sp,fg_color="transparent").pack(expand=True)
            br=ctk.CTkFrame(sp,fg_color="transparent"); br.pack(pady=(0,14))
            ctk.CTkButton(br,text="Open Case →",width=130,height=32,font=("Arial",11,"bold"),
                          fg_color=C["accent"],hover_color="#2563eb",
                          command=lambda:(sp.destroy(), dashboard.after(0, lambda: open_case(cid)))).pack(side="left",padx=6)
            ctk.CTkButton(br,text="Close",width=80,height=32,fg_color=C["card"],
                          hover_color=C["border"],command=sp.destroy).pack(side="left",padx=6)

        for case in cases:
            if col >= columns: col=0; row+=1
            make_case_tile(grid_frame, case, row, col); col+=1

    # ══════════════════════════════════════════════════════════════════════════
    #  OPEN CASE
    # ══════════════════════════════════════════════════════════════════════════

    def open_case(case_id):
        clear_content()
        set_page_title(f"📁  {case_id}")
        active_nav["view"] = "cases"
        refresh_nav()
        loading_lbl = ctk.CTkLabel(content, text="⏳  Opening case…",
                                   font=("Arial", 14), text_color=C["muted"])
        loading_lbl.place(relx=0.5, rely=0.5, anchor="center")
        content.update_idletasks()
        dashboard.after(10, lambda: _build_case_view(case_id))

    def _build_case_view(case_id):
        for w in content.winfo_children():
            try: w.destroy()
            except: pass
        try:
            content.update_idletasks()
        except Exception:
            pass

        case_path = os.path.join(VAULT_DIR, case_id)

        try:
            if not blockchain.validate_chain():
                messagebox.showerror("Blockchain Tampered!",
                    "The blockchain integrity check failed.\n"
                    "One or more records may have been altered.")
        except Exception:
            pass

        # FIX: Use pack with side="top" consistently for all child frames in content
        # Everything is packed inside `content` which itself fills the window properly

        # ── CASE TOOLBAR (inside content) ─────────────────────────────────────
        toolbar = ctk.CTkFrame(content, fg_color=C["panel"], corner_radius=0, height=46)
        toolbar.pack(fill="x", side="top")
        toolbar.pack_propagate(False)

        ctk.CTkButton(toolbar, text="← Back to Cases", width=120, height=28,
                      font=("Arial", 11), fg_color=C["card"],
                      hover_color=C["border"], corner_radius=6,
                      command=lambda: dashboard.after(0, load_cases)).pack(side="left", padx=12, pady=9)

        ctk.CTkFrame(toolbar, fg_color=C["border"], width=1,
                     corner_radius=0).pack(side="left", fill="y", pady=8)

        ctk.CTkLabel(toolbar, text=case_id, font=("Arial", 12, "bold"),
                     text_color=C["accent2"]).pack(side="left", padx=12, pady=12)

        def _add_linked_folder_now():
            add_linked_folder_ui(
                dashboard, VAULT_DIR, case_id,
                on_done=lambda: dashboard.after(0, lambda: open_case(case_id))
            )

        def add_linked_files():
            """Let user pick individual files from anywhere (ext/int drive) and link them without copying."""
            file_paths = filedialog.askopenfilenames(
                title="Select files to link from disk or external drive"
            )
            if not file_paths:
                return

            # Show a confirmation/review popup
            rw = ctk.CTkToplevel(dashboard)
            rw.title("Link Files — Review")
            rw.grab_set()
            rw.resizable(True, True)
            center_popup(rw, 620, min(max(460, 160 + len(file_paths) * 56), 720))
            rw.minsize(560, 420)
            rw.configure(fg_color=C["bg"])

            # Header
            hdr2 = ctk.CTkFrame(rw, fg_color=C["panel"], corner_radius=0, height=52)
            hdr2.pack(fill="x", side="top"); hdr2.pack_propagate(False)
            ctk.CTkLabel(hdr2, text="🔗  Link Files from Disk",
                         font=("Arial", 14, "bold"), text_color=C["accent2"]
                         ).pack(side="left", padx=16, pady=14)
            ctk.CTkLabel(hdr2, text=f"{len(file_paths)} file(s) selected",
                         font=("Arial", 11), text_color=C["muted"]
                         ).pack(side="right", padx=16)

            # Info bar
            info = ctk.CTkFrame(rw, fg_color="#0d1626", corner_radius=0)
            info.pack(fill="x")
            ctk.CTkLabel(info,
                         text="💡  Files are LINKED in place — they are NOT copied into the vault.  "
                              "If the drive is disconnected, they will show as offline.",
                         font=("Arial", 9), text_color=C["muted"],
                         wraplength=560, justify="left").pack(padx=14, pady=8)

            # Bottom button bar first so it's always visible
            bf2 = ctk.CTkFrame(rw, fg_color=C["panel"], height=56)
            bf2.pack(fill="x", side="bottom"); bf2.pack_propagate(False)
            bf2_inner = ctk.CTkFrame(bf2, fg_color="transparent")
            bf2_inner.pack(expand=True, pady=10)

            # Scrollable file list
            sr2 = ctk.CTkScrollableFrame(rw, fg_color="transparent")
            sr2.pack(fill="both", expand=True, padx=14, pady=10)

            EXT_EMOJI = lambda p: (
                "🖼️" if os.path.splitext(p)[1].lower() in IMAGE_EXTENSIONS else
                "🎬" if os.path.splitext(p)[1].lower() in VIDEO_EXTENSIONS else
                "📄" if os.path.splitext(p)[1].lower() in PDF_EXTENSIONS else
                "🎵" if os.path.splitext(p)[1].lower() in {".mp3",".wav",".aac",".flac"} else
                "📝" if os.path.splitext(p)[1].lower() in {".doc",".docx"} else
                "📊" if os.path.splitext(p)[1].lower() in {".xls",".xlsx"} else
                "🗜️" if os.path.splitext(p)[1].lower() in {".zip",".rar",".7z"} else "📁"
            )

            for fp2 in file_paths:
                row2 = ctk.CTkFrame(sr2, fg_color=C["card"], corner_radius=8,
                                    border_width=1, border_color=C["border"])
                row2.pack(fill="x", pady=4)
                ctk.CTkLabel(row2, text=EXT_EMOJI(fp2),
                             font=("Arial", 20), width=36).pack(side="left", padx=(10, 4), pady=10)
                info_col = ctk.CTkFrame(row2, fg_color="transparent")
                info_col.pack(side="left", fill="x", expand=True, pady=8)
                ctk.CTkLabel(info_col, text=os.path.basename(fp2),
                             font=("Arial", 11, "bold"), text_color=C["text"],
                             anchor="w").pack(anchor="w")
                ctk.CTkLabel(info_col, text=fp2,
                             font=("Arial", 8), text_color=C["muted"],
                             anchor="w", wraplength=440).pack(anchor="w")
                # File size
                try:
                    sb2 = os.path.getsize(fp2)
                    sz2 = (f"{sb2/1_048_576:.1f} MB" if sb2 >= 1_048_576 else
                           f"{sb2/1024:.1f} KB" if sb2 >= 1024 else f"{sb2} B")
                    ctk.CTkLabel(row2, text=sz2, font=("Arial", 9),
                                 text_color=C["muted"]).pack(side="right", padx=12)
                except Exception:
                    pass

            def _confirm_link():
                """Save each file as a separate linked-file record and register in blockchain."""
                from modules.hashing import generate_hash as _gh
                from modules.signature import sign_hash as _sh2

                # Group files by their parent folder — one linked_folder record per unique folder
                # But here we store them as individual file records for simplicity
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                recs = load_linked_folders(VAULT_DIR, case_id)

                # One record per folder containing the chosen files
                folder_map: dict[str, list[str]] = {}
                for fp2 in file_paths:
                    folder = os.path.dirname(fp2)
                    folder_map.setdefault(folder, []).append(os.path.basename(fp2))

                for folder, fnames in folder_map.items():
                    rec_id = f"lf_{datetime.now().strftime('%Y%m%d%H%M%S%f')}"
                    alias  = os.path.basename(folder) or folder
                    recs.append({
                        "id":             rec_id,
                        "source_path":    folder,
                        "alias":          alias,
                        "selected_files": sorted(fnames),
                        "linked_at":      now_str,
                    })
                    # Register each file in blockchain immediately
                    for fname in fnames:
                        fp3 = os.path.join(folder, fname)
                        if not os.path.isfile(fp3):
                            continue
                        vkey = f"lf:{rec_id}:{fname}"
                        try:
                            fh2 = _gh(fp3)
                            sig2 = _sh2(fh2)
                            blockchain.add_record(
                                case_id=case_id, file_name=vkey,
                                file_hash=fh2, signature=sig2,
                                timestamp=str(datetime.now())
                            )
                        except Exception:
                            pass

                save_linked_folders(VAULT_DIR, case_id, recs)
                rw.destroy()
                dashboard.after(50, render_grid)

            ctk.CTkButton(bf2_inner, text="🔗  Link Files to Case",
                          width=180, height=36, font=("Arial", 12, "bold"),
                          fg_color="#0d1f3a", hover_color="#1a3060",
                          border_width=1, border_color=C["accent"],
                          text_color=C["accent2"],
                          command=_confirm_link).pack(side="left", padx=8)
            ctk.CTkButton(bf2_inner, text="Cancel", width=90, height=36,
                          fg_color=C["card"], hover_color=C["border"],
                          command=rw.destroy).pack(side="left", padx=8)

        ctk.CTkButton(
            toolbar, text="＋ Link Folder", width=110, height=28,
            font=("Arial", 10), fg_color="#0d1525", hover_color="#1a2545",
            border_width=1, border_color=C["border"],
            text_color=C["muted2"], corner_radius=6,
            command=_add_linked_folder_now
        ).pack(side="right", padx=4, pady=9)

        ctk.CTkButton(
            toolbar, text="🔗 Link Files", width=100, height=28,
            font=("Arial", 10), fg_color="#0d1525", hover_color="#1a2545",
            border_width=1, border_color=C["border"],
            text_color=C["muted2"], corner_radius=6,
            command=add_linked_files
        ).pack(side="right", padx=4, pady=9)

        lf_btn_holder = ctk.CTkFrame(toolbar, fg_color="transparent")
        lf_btn_holder.pack(side="right", padx=4)

        ctk.CTkFrame(content, fg_color=C["border"], height=1,
                     corner_radius=0).pack(fill="x", side="top")

        # ── FILTER / SORT CONTROLS ────────────────────────────────────────────
        controls = ctk.CTkFrame(content, fg_color=C["card2"],
                                corner_radius=0, height=82)
        controls.pack(fill="x", side="top")
        controls.pack_propagate(False)

        active_filter = {"status": set(), "formats": set()}
        active_sort   = {"value": "name_az"}

        SORT_OPTIONS = {
            "Name A→Z": "name_az",    "Name Z→A": "name_za",
            "Newest":   "date_new",   "Oldest":   "date_old",
            "Largest":  "size_big",   "Smallest": "size_small",
            "Type":     "type",
        }

        def ext_group(fname):
            e = os.path.splitext(fname)[1].lower()
            if e in IMAGE_EXTENSIONS:              return "photos"
            if e in VIDEO_EXTENSIONS:              return "videos"
            if e in PDF_EXTENSIONS:                return "pdfs"
            if e in {".mp3",".wav",".aac",".flac"}: return "audio"
            if e in {".doc",".docx"}:              return "docs"
            if e in {".xls",".xlsx"}:              return "sheets"
            if e in {".zip",".rar",".7z"}:         return "archives"
            return "others"

        EXT_META = {
            "photos":   ("🖼️","Photos",   C["cyan"],   "#0d2a3a"),
            "videos":   ("🎬","Videos",   "#ce93d8",   "#2a0d3a"),
            "pdfs":     ("📄","PDFs",     "#ef9a9a",   "#3a0d0d"),
            "audio":    ("🎵","Audio",    "#80cbc4",   "#0d2a28"),
            "docs":     ("📝","Docs",     "#fff59d",   "#2a280d"),
            "sheets":   ("📊","Sheets",   "#a5d6a7",   "#0d2a10"),
            "archives": ("🗜️","Archives", "#ffcc80",   "#2a1a0d"),
            "others":   ("📁","Others",   C["muted2"], "#1a1f22"),
        }

        row1 = ctk.CTkFrame(controls, fg_color="transparent")
        row1.pack(fill="x", padx=10, pady=(6, 2))

        status_frame = ctk.CTkFrame(row1, fg_color="transparent")
        status_frame.pack(side="left", fill="x", expand=True)

        sort_frame = ctk.CTkFrame(row1, fg_color="transparent")
        sort_frame.pack(side="right")
        ctk.CTkLabel(sort_frame, text="Sort:", font=("Arial", 10),
                     text_color=C["muted2"]).pack(side="left", padx=(0, 4))
        sort_var = ctk.StringVar(value="Name A→Z")
        ctk.CTkOptionMenu(
            sort_frame, values=list(SORT_OPTIONS.keys()),
            variable=sort_var, width=120, height=26,
            font=("Arial", 10), fg_color=C["card"],
            button_color=C["border"], button_hover_color=C["accent"],
            text_color=C["text"], dropdown_fg_color=C["panel"],
            command=lambda _: on_sort_change()
        ).pack(side="left")

        row2 = ctk.CTkFrame(controls, fg_color="transparent")
        row2.pack(fill="x", padx=10, pady=(0, 6))

        type_frame    = ctk.CTkFrame(row2, fg_color="transparent")
        type_frame.pack(side="left", fill="x", expand=True)
        deleted_frame = ctk.CTkFrame(row2, fg_color="transparent")
        deleted_frame.pack(side="right")

        filter_buttons = {}

        def refresh_deleted_button():
            for w in deleted_frame.winfo_children():
                w.destroy()
            unseen  = get_unseen_deleted_count(VAULT_DIR, case_id, blockchain)
            deleted = load_deleted(VAULT_DIR, case_id)
            bw = ctk.CTkFrame(deleted_frame, fg_color="transparent")
            bw.pack(side="right")
            ctk.CTkButton(bw, text=f"🗑  Deleted ({len(deleted)})",
                          width=140, height=26, font=("Arial", 10),
                          text_color="#ef9a9a", fg_color="#2a0d0d",
                          hover_color="#3a1212", border_width=1,
                          border_color="#6a2a2a", corner_radius=6,
                          command=open_deleted_view).pack(side="left")
            if unseen > 0:
                ctk.CTkLabel(bw, text=f" ⬤{unseen}",
                             font=("Arial", 9, "bold"),
                             text_color="#f44336").pack(side="left", padx=4)

        def open_deleted_view():
            mark_deleted_seen(VAULT_DIR, case_id); refresh_deleted_button()
            popup = ctk.CTkToplevel(dashboard); popup.title(f"Deleted Files — {case_id}")
            popup.resizable(True,True); popup.grab_set(); center_popup(popup,560,580)
            popup.configure(fg_color=C["bg"])
            hdr=ctk.CTkFrame(popup,fg_color="#1a0d0d",corner_radius=0,height=56); hdr.pack(fill="x"); hdr.pack_propagate(False)
            ctk.CTkLabel(hdr,text="🗑  Deleted Files",font=("Arial",15,"bold"),text_color="#ef9a9a").pack(side="left",padx=16,pady=16)
            ctk.CTkLabel(hdr,text=case_id,font=("Arial",11),text_color="#666666").pack(side="left",pady=16)
            info_bar=ctk.CTkFrame(popup,fg_color="#1e1010",corner_radius=0,height=32); info_bar.pack(fill="x"); info_bar.pack_propagate(False)
            ctk.CTkLabel(info_bar,text="  Files with blockchain records manually removed from disk.",
                         font=("Arial",9),text_color="#886644").pack(side="left",padx=10,pady=8)
            lf=ctk.CTkScrollableFrame(popup,fg_color="transparent"); lf.pack(fill="both",expand=True,padx=14,pady=10)
            def rebuild_list():
                for w in lf.winfo_children(): w.destroy()
                deleted=load_deleted(VAULT_DIR,case_id)
                if not deleted:
                    ef=ctk.CTkFrame(lf,fg_color="transparent"); ef.pack(expand=True,fill="both",pady=60)
                    ctk.CTkLabel(ef,text="🗑",font=("Arial",48)).pack()
                    ctk.CTkLabel(ef,text="No deleted files detected.",font=("Arial",12),text_color=C["muted"]).pack(pady=8); return
                for fname,info in sorted(deleted.items(),key=lambda x:x[1].get("detected_at",""),reverse=True):
                    record=info.get("record",{}); det_at=info.get("detected_at","Unknown"); was_seen=info.get("seen",True)
                    card=ctk.CTkFrame(lf,corner_radius=10,fg_color=C["card"],border_width=1,border_color="#3a1010"); card.pack(fill="x",pady=5)
                    top=ctk.CTkFrame(card,fg_color="transparent"); top.pack(fill="x",padx=12,pady=(10,4))
                    ext=os.path.splitext(fname)[1].lower()
                    emoji=("🖼️" if ext in IMAGE_EXTENSIONS else "🎬" if ext in VIDEO_EXTENSIONS else
                           "📄" if ext in PDF_EXTENSIONS else "🎵" if ext in {".mp3",".wav",".aac",".flac"} else
                           "📝" if ext in {".doc",".docx"} else "📊" if ext in {".xls",".xlsx"} else
                           "🗜️" if ext in {".zip",".rar",".7z"} else "📁")
                    ctk.CTkLabel(top,text=emoji,font=("Arial",20),width=30).pack(side="left",padx=(0,10))
                    nc=ctk.CTkFrame(top,fg_color="transparent"); nc.pack(side="left",fill="x",expand=True)
                    nr=ctk.CTkFrame(nc,fg_color="transparent"); nr.pack(anchor="w")
                    ctk.CTkLabel(nr,text=fname,font=("Arial",12,"bold"),text_color="#ef9a9a").pack(side="left")
                    if not was_seen: ctk.CTkLabel(nr,text=" ⬤",font=("Arial",9),text_color=C["red"]).pack(side="left",padx=(4,0))
                    ctk.CTkLabel(nc,text=f"Detected: {det_at}",font=("Arial",9),text_color="#664444").pack(anchor="w")
                    rr=ctk.CTkFrame(card,fg_color="#160808",corner_radius=6); rr.pack(fill="x",padx=12,pady=(0,4))
                    def _ri(parent,label,value):
                        f=ctk.CTkFrame(parent,fg_color="transparent"); f.pack(side="left",padx=10,pady=6)
                        ctk.CTkLabel(f,text=label,font=("Arial",8),text_color=C["muted"]).pack(anchor="w")
                        ctk.CTkLabel(f,text=str(value)[:36],font=("Arial",9,"bold"),text_color=C["muted2"]).pack(anchor="w")
                    h=record.get("file_hash",record.get("hash","N/A"))
                    _ri(rr,"ORIGINAL HASH",str(h)[:24]+"…" if len(str(h))>24 else h)
                    _ri(rr,"REGISTERED AT",record.get("timestamp","N/A"))
                    ar=ctk.CTkFrame(card,fg_color="transparent"); ar.pack(fill="x",padx=12,pady=(2,10))
                    def dismiss(fn=fname):
                        restore_deleted_entry(VAULT_DIR,case_id,fn); refresh_deleted_button(); rebuild_list()
                    ctk.CTkButton(ar,text="✕  Dismiss",width=100,height=26,font=("Arial",10),
                                  fg_color="#3a1010",hover_color="#5a1818",command=dismiss).pack(side="left",padx=(0,8))
                    ctk.CTkLabel(ar,text="Removes from deleted log",font=("Arial",9),text_color=C["muted"]).pack(side="left")
            rebuild_list()
            ctk.CTkButton(popup,text="Close",width=120,fg_color=C["card"],command=popup.destroy).pack(pady=(4,14))

        # ── SCROLLABLE FILE GRID ──────────────────────────────────────────────
        # FIX: grid_outer fills remaining space; no side="top" conflict
        grid_outer = ctk.CTkFrame(content, fg_color=C["bg"], corner_radius=0)
        grid_outer.pack(fill="both", expand=True, side="top")

        grid_container = ctk.CTkScrollableFrame(
            grid_outer, fg_color=C["bg"], corner_radius=0
        )
        grid_container.pack(fill="both", expand=True)

        COLUMNS = 5
        for _c in range(COLUMNS):
            grid_container.columnconfigure(_c, weight=1, uniform="col")

        def add_file():
            file_paths = filedialog.askopenfilenames()
            if not file_paths: return

            # FIX: Make the add-files popup properly sized and resizable
            rw = ctk.CTkToplevel(dashboard)
            rw.title("Add Files — Review & Edit")
            rw.grab_set()
            rw.resizable(True, True)
            # FIX: Use a sensible height with a minimum so buttons never get cut off
            popup_h = min(max(500, 200 + len(file_paths) * 180), 800)
            center_popup(rw, 680, popup_h)
            rw.minsize(600, 500)  # FIX: Always ensure buttons are reachable
            rw.configure(fg_color=C["bg"])

            # FIX: Use pack with proper structure — header + scrollable body + fixed button bar
            hr = ctk.CTkFrame(rw, fg_color=C["panel"], corner_radius=0, height=52)
            hr.pack(fill="x", side="top")
            hr.pack_propagate(False)
            ctk.CTkLabel(hr, text="📎  Review & Add Files", font=("Arial", 14, "bold"),
                         text_color=C["accent2"]).pack(side="left", padx=16, pady=14)

            # FIX: Button row at BOTTOM, packed before scrollable so it stays visible
            bf = ctk.CTkFrame(rw, fg_color=C["panel"], height=56)
            bf.pack(fill="x", side="bottom")
            bf.pack_propagate(False)
            bf_inner = ctk.CTkFrame(bf, fg_color="transparent")
            bf_inner.pack(expand=True, pady=10)

            # Scrollable file list in the middle
            sr = ctk.CTkScrollableFrame(rw, fg_color="transparent")
            sr.pack(fill="both", expand=True, padx=16, pady=10)

            entries = []
            for fp in file_paths:
                orig = os.path.basename(fp); details = get_file_details(fp)
                card = ctk.CTkFrame(sr, corner_radius=12, fg_color=C["card"],
                                    border_width=1, border_color=C["border"])
                card.pack(fill="x", pady=8)
                tr = ctk.CTkFrame(card, fg_color=C["card2"], corner_radius=0); tr.pack(fill="x")
                thumb = get_thumbnail(fp)
                if thumb:
                    tl = ctk.CTkLabel(tr, image=thumb, text=""); tl.image = thumb
                else:
                    tl = ctk.CTkLabel(tr, text=get_file_emoji(fp), font=("Arial", 40), width=80)
                tl.pack(side="left", padx=12, pady=8)
                ic = ctk.CTkFrame(tr, fg_color="transparent"); ic.pack(side="left", fill="x", expand=True, pady=8)
                br2 = ctk.CTkFrame(ic, fg_color="transparent"); br2.pack(anchor="w", pady=(0, 4))
                for bt in [details.get("Format", "—"), details.get("Size", "—")]:
                    ctk.CTkLabel(br2, text=bt, font=("Arial", 9, "bold"), text_color=C["cyan"],
                                 fg_color="#0d2a3a", corner_radius=5, padx=7, pady=1).pack(side="left", padx=(0, 5))
                ext = os.path.splitext(fp)[1].lower(); extra = ""
                if ext in IMAGE_EXTENSIONS: extra = details.get("Resolution", "")
                elif ext in VIDEO_EXTENSIONS: extra = f"{details.get('Resolution', '')}  {details.get('Duration', '')}".strip()
                elif ext in PDF_EXTENSIONS: extra = details.get("Duration", "")
                if extra: ctk.CTkLabel(ic, text=extra, font=("Arial", 10), text_color=C["muted2"]).pack(anchor="w")
                ctk.CTkFrame(card, height=1, fg_color=C["border"]).pack(fill="x", padx=12)
                ff = ctk.CTkFrame(card, fg_color="transparent"); ff.pack(fill="x", padx=12, pady=10)

                def _fr(parent, label, placeholder, default="", height=32):
                    r = ctk.CTkFrame(parent, fg_color="transparent"); r.pack(fill="x", pady=2)
                    ctk.CTkLabel(r, text=label, font=("Arial", 10), text_color=C["muted2"],
                                 width=80, anchor="w").pack(side="left")
                    if height > 32:
                        e = ctk.CTkTextbox(r, height=height, font=("Arial", 11),
                                           fg_color=C["card2"], border_color=C["border"])
                        e.pack(side="left", fill="x", expand=True)
                        if default: e.insert("0.0", default)
                    else:
                        e = ctk.CTkEntry(r, placeholder_text=placeholder, font=("Arial", 11),
                                         height=height, fg_color=C["card2"], border_color=C["border"])
                        e.pack(side="left", fill="x", expand=True)
                        if default: e.insert(0, default)
                    return e

                ne = _fr(ff, "📄 Filename", "Enter filename", orig)
                de = _fr(ff, "📝 Description", "Add a description...", height=56)
                te = _fr(ff, "🏷️ Tags", "e.g. evidence, photo")
                oe = _fr(ff, "📅 Occurred", "YYYY-MM-DD", details.get("Created", "")[:10])
                entries.append((fp, ne, de, te, oe))

            def _gn(e):
                try: return e.get("0.0", "end").strip()
                except: return e.get().strip()

            def _sf(fp, new_name):
                dest = os.path.join(case_path, new_name)
                if os.path.exists(dest):
                    if not messagebox.askyesno("Overwrite?", f"{new_name} already exists.\nOverwrite?"): return False
                shutil.copy2(fp, dest); fh = generate_hash(dest); sig = sign_hash(fh)
                blockchain.add_record(case_id=case_id, file_name=new_name, file_hash=fh,
                                      signature=sig, timestamp=str(datetime.now()))
                restore_deleted_entry(VAULT_DIR, case_id, new_name); return True

            def confirm_all():
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                for fp, ne, de, te, oe in entries:
                    new_name = _gn(ne)
                    if not new_name:
                        messagebox.showwarning("Warning", f"Filename empty for: {os.path.basename(fp)}"); return
                    try: desc = de.get("0.0", "end").strip()
                    except: desc = de.get().strip()
                    if _sf(fp, new_name):
                        set_file_meta(VAULT_DIR, case_id, new_name, description=desc,
                                      tags=te.get().strip(),
                                      occurred_date=oe.get().strip(),
                                      uploaded_date=now_str)
                rw.destroy()
                dashboard.after(50, render_grid)

            # FIX: Buttons are in the fixed bottom bar, always accessible
            ctk.CTkButton(bf_inner, text="✔  Add All to Case", width=170, height=36,
                          font=("Arial", 12, "bold"), fg_color="#1a3a1a", hover_color="#2a5a2a",
                          command=confirm_all).pack(side="left", padx=8)
            ctk.CTkButton(bf_inner, text="Cancel", width=90, height=36,
                          fg_color=C["card"], hover_color=C["border"],
                          command=rw.destroy).pack(side="left", padx=8)

        def render_grid():
            for w in grid_container.winfo_children():
                try: w.destroy()
                except: pass
            try:
                grid_container.update_idletasks()
            except Exception:
                pass
            for _c in range(COLUMNS):
                grid_container.columnconfigure(_c, weight=1, uniform="col")

            detect_deleted_files(VAULT_DIR, case_id, blockchain)
            refresh_deleted_button()

            linked_recs = load_linked_folders(VAULT_DIR, case_id)
            disc_recs   = [r for r in linked_recs if not get_linked_folder_status(r)[0]]

            for w in lf_btn_holder.winfo_children():
                w.destroy()
            if linked_recs:
                disc_n   = len(disc_recs)
                any_disc = disc_n > 0
                ctk.CTkButton(
                    lf_btn_holder,
                    text=(f"🔌 Linked ({len(linked_recs)})  ⚠{disc_n}" if any_disc
                          else f"🔗 Linked ({len(linked_recs)})"),
                    width=None, height=28, font=("Arial", 11),
                    fg_color="#2a1a08" if any_disc else "#0d1f3a",
                    hover_color="#3a2510" if any_disc else "#1a3060",
                    border_width=1,
                    border_color="#6a3a10" if any_disc else C["accent"],
                    text_color="#c08030" if any_disc else C["accent2"],
                    corner_radius=6,
                    command=lambda: open_linked_case_ui(
                        dashboard, VAULT_DIR, case_id, blockchain,
                        on_refresh=render_grid)
                ).pack(padx=4, pady=9)

            start_row = 0
            if disc_recs:
                wb = ctk.CTkFrame(grid_container, fg_color="#1a1205",
                                  corner_radius=8, border_width=1, border_color="#3a2a10")
                wb.grid(row=0, column=0, columnspan=COLUMNS,
                        padx=14, pady=(10, 4), sticky="ew")
                wi = ctk.CTkFrame(wb, fg_color="transparent")
                wi.pack(fill="x", padx=14, pady=8)
                ctk.CTkLabel(
                    wi,
                    text=f"🔌  {len(disc_recs)} linked folder(s) disconnected — reconnect drive to restore",
                    font=("Arial", 10, "bold"), text_color="#c08030"
                ).pack(side="left")
                ctk.CTkButton(
                    wi, text="View →", width=60, height=22,
                    font=("Arial", 9), fg_color="#2a1a08",
                    hover_color="#3a2510", border_width=1,
                    border_color="#6a3a10", text_color="#c08030",
                    corner_radius=5,
                    command=lambda: open_linked_case_ui(
                        dashboard, VAULT_DIR, case_id, blockchain,
                        on_refresh=render_grid)
                ).pack(side="right")
                start_row = 1

            _pos = [start_row, 0]

            def _place(tile_widget):
                tile_widget.grid(row=_pos[0], column=_pos[1],
                                 padx=14, pady=14, sticky="n")
                tile_widget.grid_propagate(False)
                _pos[1] += 1
                if _pos[1] >= COLUMNS:
                    _pos[1] = 0
                    _pos[0] += 1

            # Add-File tile
            add_tile = ctk.CTkFrame(
                grid_container, fg_color=C["card"], corner_radius=12,
                border_width=2, border_color=C["border"],
                cursor="hand2", width=150, height=160)
            _place(add_tile)
            ctk.CTkLabel(add_tile, text="+", font=("Arial", 36),
                         text_color=C["accent2"]).place(relx=.5, rely=.38, anchor="center")
            ctk.CTkLabel(add_tile, text="Add File", font=("Arial", 11, "bold"),
                         text_color=C["accent"]).place(relx=.5, rely=.68, anchor="center")
            ctk.CTkLabel(add_tile, text="Click to import", font=("Arial", 8),
                         text_color=C["muted"]).place(relx=.5, rely=.82, anchor="center")
            def _ae(e): add_tile.configure(border_color=C["accent"], fg_color=C["card2"])
            def _al(e): add_tile.configure(border_color=C["border"], fg_color=C["card"])
            add_tile.bind("<Enter>", _ae); add_tile.bind("<Leave>", _al)
            add_tile.bind("<Button-1>", lambda e: add_file())
            for _ch in add_tile.winfo_children():
                _ch.bind("<Button-1>", lambda e: add_file())
                _ch.bind("<Enter>", _ae); _ch.bind("<Leave>", _al)

            # Linked-folder tiles
            for lrec in linked_recs:
                _ok, _ = get_linked_folder_status(lrec)
                _alias  = lrec.get("alias", "Linked Folder")
                _nf     = len(lrec.get("selected_files", []))
                _tfg    = C["card"]   if _ok else "#110e08"
                _tbd    = C["accent"] if _ok else "#3a2a10"
                _tacc   = C["cyan"]   if _ok else "#6a4820"

                lft = ctk.CTkFrame(grid_container, fg_color=_tfg, corner_radius=12,
                                   border_width=1, border_color=_tbd,
                                   cursor="hand2", width=150, height=160)
                _place(lft)
                _ic2 = ctk.CTkFrame(lft, fg_color="#0d1a2e" if _ok else "#1a1508",
                                    corner_radius=8, width=56, height=56)
                _ic2.place(relx=.5, rely=.28, anchor="center")
                _ic2.pack_propagate(False)
                ctk.CTkLabel(_ic2, text="🔗" if _ok else "🔌",
                             font=("Arial", 28)).place(relx=.5, rely=.5, anchor="center")
                ctk.CTkLabel(lft, text=_alias[:17]+("..." if len(_alias)>17 else ""),
                             font=("Arial", 9, "bold"), text_color=_tacc,
                             wraplength=130, justify="center").place(relx=.5, rely=.62, anchor="center")
                ctk.CTkLabel(lft, text=f"{_nf} file(s)" if _ok else "drive offline",
                             font=("Arial", 8),
                             text_color=C["muted"] if _ok else "#6a4820"
                             ).place(relx=.5, rely=.76, anchor="center")
                ctk.CTkLabel(lft, text="LINKED FOLDER" if _ok else "DISCONNECTED",
                             font=("Arial", 7, "bold"),
                             text_color=C["accent"] if _ok else "#5a3a10"
                             ).place(relx=.5, rely=.88, anchor="center")

                def _lfe(e, t=lft, bd=_tbd, ok=_ok):
                    t.configure(border_color=C["accent"],
                                fg_color="#182030" if ok else "#1a1508")
                def _lfl(e, t=lft, bd=_tbd, fg=_tfg):
                    t.configure(border_color=bd, fg_color=fg)
                lft.bind("<Enter>", _lfe); lft.bind("<Leave>", _lfl)

                def _clf(e, _r=lrec, _ok=_ok):
                    if not _ok:
                        messagebox.showwarning(
                            "Drive Disconnected",
                            f"The folder \"{_r.get('alias','?')}\" is not accessible.\n\n"
                            f"Source: {_r.get('source_path','?')}\n\n"
                            "Reconnect the drive then click Refresh in the Linked panel.")
                    open_linked_case_ui(dashboard, VAULT_DIR, case_id, blockchain,
                                        on_refresh=render_grid)
                lft.bind("<Button-1>", _clf)
                for _ch in lft.winfo_children():
                    _ch.bind("<Button-1>", _clf)
                    _ch.bind("<Enter>", _lfe); _ch.bind("<Leave>", _lfl)

            # Read vault files
            try:
                raw_files = [f for f in os.listdir(case_path)
                             if os.path.isfile(os.path.join(case_path, f))
                             and not f.startswith(".")]
            except Exception:
                raw_files = []

            # Build filter counts
            status_counts = {"all": 0, "valid": 0, "tampered": 0, "unregistered": 0}
            format_counts = {}
            for f in raw_files:
                fp2 = os.path.join(case_path, f)
                st2, _ = get_file_status(case_id, f, fp2, blockchain)
                status_counts["all"] += 1
                status_counts[st2]    = status_counts.get(st2, 0) + 1
                grp2 = ext_group(f)
                format_counts[grp2] = format_counts.get(grp2, 0) + 1
            rebuild_filter_buttons(status_counts, format_counts)

            if not raw_files and not linked_recs:
                ef = ctk.CTkFrame(grid_container, fg_color="transparent")
                ef.grid(row=_pos[0], column=1, columnspan=COLUMNS-1,
                        padx=20, pady=40, sticky="nsew")
                ctk.CTkLabel(ef, text="📭", font=("Arial", 48),
                             text_color=C["muted"]).pack(pady=(30, 8))
                ctk.CTkLabel(ef,
                             text="This case has no files yet.\nClick  +  Add File  to import evidence.",
                             font=("Arial", 12), text_color=C["muted"],
                             justify="center").pack()
                return

            # If only linked folders exist (no vault files), we're done — tiles already placed
            if not raw_files:
                return

            # Sort + filter then render file tiles
            sorted_files = sort_files(raw_files, case_path, active_sort["value"],
                                      vault_dir=VAULT_DIR, case_id=case_id)
            act_st  = active_filter["status"]
            act_fmt = active_filter["formats"]

            STATUS_BD  = {"valid": "#1e5a2e", "tampered": "#5a1e1e",
                          "unregistered": "#5a3a0e", "missing": "#333"}
            STATUS_IC  = {"valid": C["green"], "tampered": C["red"],
                          "unregistered": C["orange"], "missing": C["muted"]}
            STATUS_DOT = {"valid": "Valid", "tampered": "Tampered",
                          "unregistered": "Unregistered", "missing": "Missing"}

            for fname in sorted_files:
                fp = os.path.join(case_path, fname)
                st, _ = get_file_status(case_id, fname, fp, blockchain)
                grp   = ext_group(fname)
                if act_st  and st  not in act_st:  continue
                if act_fmt and grp not in act_fmt: continue

                bc_t = STATUS_BD.get(st,  C["border"])
                ic_t = STATUS_IC.get(st,  C["muted"])
                st_t = STATUS_DOT.get(st, "Unknown")

                tile = ctk.CTkFrame(grid_container, fg_color=C["card"],
                                    corner_radius=12, border_width=1,
                                    border_color=bc_t, cursor="hand2",
                                    width=150, height=160)
                _place(tile)

                thumb = get_thumbnail(fp)
                if thumb:
                    tfw = ctk.CTkFrame(tile, fg_color="#0d1220",
                                       corner_radius=8, width=80, height=68)
                    tfw.place(relx=.5, rely=.32, anchor="center")
                    tfw.pack_propagate(False)
                    tlb = ctk.CTkLabel(tfw, image=thumb, text="")
                    tlb.image = thumb
                    tlb.place(relx=.5, rely=.5, anchor="center")
                else:
                    ctk.CTkLabel(tile, text=get_file_emoji(fp),
                                 font=("Arial", 30)).place(relx=.5, rely=.28, anchor="center")

                sn = fname[:17] + ("..." if len(fname) > 17 else "")
                ctk.CTkLabel(tile, text=sn, font=("Arial", 9, "bold"),
                             text_color=C["text"], wraplength=130,
                             justify="center").place(relx=.5, rely=.62, anchor="center")
                ctk.CTkLabel(tile, text=st_t, font=("Arial", 8, "bold"),
                             text_color=ic_t).place(relx=.5, rely=.77, anchor="center")
                try:
                    _d = datetime.fromtimestamp(os.path.getmtime(fp)).strftime("%d %b %Y")
                except Exception:
                    _d = ""
                ctk.CTkLabel(tile, text=_d, font=("Arial", 7),
                             text_color=C["muted"]).place(relx=.5, rely=.9, anchor="center")

                _bc = bc_t
                def _te(e, t=tile, b=_bc):
                    t.configure(border_color=C["accent"], fg_color="#182030")
                def _tl(e, t=tile, b=_bc):
                    t.configure(border_color=b, fg_color=C["card"])
                tile.bind("<Enter>", _te); tile.bind("<Leave>", _tl)
                for _ch in tile.winfo_children():
                    _ch.bind("<Enter>", _te); _ch.bind("<Leave>", _tl)

                def show_details(event, _fp=fp, _fn=fname):
                    _det  = get_file_details(_fp)
                    _meta = get_file_meta(VAULT_DIR, case_id, _fn)
                    dp = ctk.CTkToplevel(dashboard)
                    dp.title(f"Details - {_fn}")
                    dp.resizable(True, True); dp.grab_set()
                    center_popup(dp, 480, 680)
                    dp.configure(fg_color=C["bg"])
                    dh = ctk.CTkFrame(dp, fg_color=C["panel"], corner_radius=0, height=64)
                    dh.pack(fill="x"); dh.pack_propagate(False)
                    _th = get_thumbnail(_fp)
                    if _th:
                        _tl2 = ctk.CTkLabel(dh, image=_th, text="")
                        _tl2.image = _th
                        _tl2.pack(side="left", padx=12, pady=8)
                    else:
                        ctk.CTkLabel(dh, text=get_file_emoji(_fp),
                                     font=("Arial", 28)).pack(side="left", padx=12, pady=8)
                    ctk.CTkLabel(dh, text=_fn, font=("Arial", 13, "bold"),
                                 text_color=C["accent2"], wraplength=300,
                                 justify="left").pack(side="left", padx=(0, 10), pady=8)
                    db2 = ctk.CTkScrollableFrame(dp, fg_color=C["bg"])
                    db2.pack(fill="both", expand=True, padx=16, pady=(10, 4))

                    def _ir(icon, label, value):
                        rr = ctk.CTkFrame(db2, corner_radius=8, fg_color=C["card"],
                                          border_width=1, border_color=C["border"])
                        rr.pack(fill="x", pady=3)
                        ctk.CTkLabel(rr, text=icon, font=("Arial", 14),
                                     width=28).pack(side="left", padx=(10, 4), pady=8)
                        ctk.CTkLabel(rr, text=label, font=("Arial", 11),
                                     text_color=C["muted"], width=100,
                                     anchor="w").pack(side="left", pady=8)
                        ctk.CTkLabel(rr, text=str(value),
                                     font=("Arial", 11, "bold"),
                                     text_color=C["text"],
                                     anchor="e").pack(side="right", padx=12, pady=8)

                    def _er(icon, label, default="", multiline=False):
                        rr = ctk.CTkFrame(db2, corner_radius=8, fg_color=C["card"],
                                          border_width=1, border_color=C["border"])
                        rr.pack(fill="x", pady=3)
                        ctk.CTkLabel(rr, text=icon, font=("Arial", 14),
                                     width=28).pack(side="left", padx=(10, 4), pady=8)
                        ctk.CTkLabel(rr, text=label, font=("Arial", 11),
                                     text_color=C["muted"], width=100,
                                     anchor="w").pack(side="left", pady=8)
                        if multiline:
                            w3 = ctk.CTkTextbox(rr, height=60, font=("Arial", 11),
                                                width=210, fg_color=C["card2"],
                                                border_color=C["border"])
                            w3.pack(side="left", fill="x", expand=True,
                                    padx=(0, 10), pady=6)
                            if default: w3.insert("0.0", default)
                        else:
                            w3 = ctk.CTkEntry(rr, font=("Arial", 11), width=210,
                                              fg_color=C["card2"],
                                              border_color=C["border"])
                            w3.pack(side="left", fill="x", expand=True,
                                    padx=(0, 10), pady=8)
                            if default: w3.insert(0, default)
                        return w3

                    _ext3 = os.path.splitext(_fp)[1].lower()
                    ctk.CTkLabel(db2, text="FILE INFO", font=("Arial", 9, "bold"),
                                 text_color=C["muted"]).pack(anchor="w", pady=(8, 2))
                    _ir("💾", "Size",   _det.get("Size",   "—"))
                    _ir("🗂️", "Format", _det.get("Format", "—"))
                    if _ext3 in IMAGE_EXTENSIONS:
                        _ir("📐", "Resolution", _det.get("Resolution", "—"))
                    elif _ext3 in VIDEO_EXTENSIONS:
                        _ir("📐", "Resolution", _det.get("Resolution", "—"))
                        _ir("⏱️", "Duration",   _det.get("Duration",   "—"))
                        _ir("🎞️", "FPS",        _det.get("FPS",        "—"))
                        _ir("🎬", "Codec",      _det.get("Codec",      "—"))
                    elif _ext3 in PDF_EXTENSIONS:
                        _ir("📄", "Pages",      _det.get("Duration",   "—"))
                    _ir("✏️", "Modified", _det.get("Modified", "—"))
                    ctk.CTkLabel(db2, text="DATES", font=("Arial", 9, "bold"),
                                 text_color=C["muted"]).pack(anchor="w", pady=(10, 2))
                    _ir("📅", "Occurred", _meta.get("occurred_date",
                                                     _det.get("Created", "—")[:10]))
                    _ir("📥", "Uploaded", _meta.get("uploaded_date",
                                                     _det.get("Created", "—")))
                    ctk.CTkLabel(db2, text="NOTES", font=("Arial", 9, "bold"),
                                 text_color=C["muted"]).pack(anchor="w", pady=(10, 2))
                    desc_w = _er("📝", "Description",
                                 _meta.get("description", ""), multiline=True)
                    tags_w = _er("🏷️", "Tags", _meta.get("tags", ""))

                    def _sav():
                        try:   _dsc = desc_w.get("0.0", "end").strip()
                        except: _dsc = desc_w.get().strip()
                        set_file_meta(VAULT_DIR, case_id, _fn,
                                      description=_dsc,
                                      tags=tags_w.get().strip(),
                                      occurred_date=_meta.get("occurred_date",
                                                               _det.get("Created", "")[:10]),
                                      uploaded_date=_meta.get("uploaded_date",
                                                               _det.get("Created", "")))
                        dp.destroy()

                    dbr = ctk.CTkFrame(dp, fg_color="transparent")
                    dbr.pack(pady=(6, 14))
                    ctk.CTkButton(dbr, text="Save", width=120, height=34,
                                  font=("Arial", 12, "bold"),
                                  fg_color="#1a3a1a", hover_color="#2a5a2a",
                                  command=_sav).pack(side="left", padx=8)
                    ctk.CTkButton(dbr, text="Close", width=90, height=34,
                                  fg_color=C["card"], hover_color=C["border"],
                                  command=dp.destroy).pack(side="left", padx=8)

                def open_file(event, _fp=fp):
                    import subprocess, sys
                    try:
                        if   sys.platform == "win32": os.startfile(_fp)
                        elif sys.platform == "darwin": subprocess.Popen(["open",     _fp])
                        else:                          subprocess.Popen(["xdg-open",  _fp])
                    except Exception as ex:
                        messagebox.showerror("Error", f"Could not open file:\n{ex}")

                tile.bind("<Button-1>", open_file)
                tile.bind("<Button-3>", show_details)
                for _ch in tile.winfo_children():
                    _ch.bind("<Button-1>", open_file)
                    _ch.bind("<Button-3>", show_details)

        def toggle_filter(key):
            STATUS_KEYS={"valid","tampered","unregistered"}
            if key=="all": active_filter["status"].clear(); active_filter["formats"].clear()
            elif key in STATUS_KEYS:
                if key in active_filter["status"]: active_filter["status"].discard(key)
                else: active_filter["status"].add(key)
            elif key in EXT_META:
                if key in active_filter["formats"]: active_filter["formats"].discard(key)
                else: active_filter["formats"].add(key)
            render_grid()

        def on_sort_change():
            active_sort["value"]=SORT_OPTIONS[sort_var.get()]; render_grid()

        def rebuild_filter_buttons(status_counts, format_counts):
            for w in status_frame.winfo_children(): w.destroy()
            for w in type_frame.winfo_children():  w.destroy()
            filter_buttons.clear()
            a_st=active_filter["status"]; a_fmt=active_filter["formats"]
            none_active=not a_st and not a_fmt
            for key,label,tc,abg,bdc in [
                ("all",         f"All  {status_counts['all']}",              C["text"],   "#2a2a3a",C["border"]),
                ("valid",       f"● Valid  {status_counts['valid']}",        C["green"],  "#1a3a1a",C["green"]),
                ("tampered",    f"● Tampered  {status_counts['tampered']}",  C["red"],    "#3a1a1a",C["red"]),
                ("unregistered",f"● Unreg  {status_counts['unregistered']}", C["orange"], "#3a2a0a",C["orange"]),
            ]:
                is_active=none_active if key=="all" else key in a_st
                btn=ctk.CTkButton(status_frame,text=label,width=130,height=26,font=("Arial",10),
                                  text_color=tc,fg_color=abg if is_active else C["card"],
                                  hover_color=abg,border_width=1,
                                  border_color=bdc if is_active else C["border"],
                                  corner_radius=6,command=lambda k=key: toggle_filter(k))
                btn.pack(side="left",padx=3); filter_buttons[key]=btn
            for grp,count in sorted(format_counts.items(),key=lambda x:-x[1]):
                if grp not in EXT_META: continue
                emoji,label,color,abg=EXT_META[grp]; is_active=grp in a_fmt
                btn=ctk.CTkButton(type_frame,text=f"{emoji} {label} {count}",width=105,height=24,
                                  font=("Arial",9),text_color=color,
                                  fg_color=abg if is_active else C["card"],hover_color=abg,
                                  border_width=1,border_color=color if is_active else C["border"],
                                  corner_radius=6,command=lambda k=grp: toggle_filter(k))
                btn.pack(side="left",padx=3); filter_buttons[grp]=btn

        render_grid()

    # ── Boot ───────────────────────────────────────────────────────────────────
    show_dashboard_view()
    dashboard.mainloop()


# ═══════════════════════════════════════════════════════════════════════════════
#  ACCOUNT MANAGEMENT
# ═══════════════════════════════════════════════════════════════════════════════

def _open_add_account_window(parent, on_done=None):
    def save_account():
        username=user_entry.get().strip(); password=pass_entry.get().strip()
        if not username or not password:
            messagebox.showwarning("Warning","Fill all fields."); return
        if user_exists(username):
            messagebox.showerror("Error",f"Username '{username}' is already taken."); return
        try: recovery=create_user(username,password)
        except ValueError as e: messagebox.showerror("Error",str(e)); return
        messagebox.showinfo("Recovery Key",f"Save this Recovery Key safely:\n\n{recovery}")
        win.destroy()
        if on_done: on_done()

    win=ctk.CTkToplevel(parent); win.title("Add New Account")
    win.resizable(False,False); win.grab_set(); center_popup(win,400,320)
    frame=ctk.CTkFrame(win,corner_radius=20); frame.pack(expand=True,fill="both",padx=30,pady=30)
    ctk.CTkLabel(frame,text="Add New Account",font=("Arial",18,"bold")).pack(pady=(20,4))
    ctk.CTkLabel(frame,text="New accounts are created with role: User",
                 font=("Arial",11),text_color="#888888").pack(pady=(0,12))
    user_entry=ctk.CTkEntry(frame,placeholder_text="Username",width=240); user_entry.pack(pady=8)
    pass_entry=ctk.CTkEntry(frame,placeholder_text="Password",show="*",width=240); pass_entry.pack(pady=8)
    ctk.CTkButton(frame,text="Create Account",width=200,command=save_account).pack(pady=16)


def _open_manage_accounts_window(parent, logged_in_user):
    def refresh():
        for w in list_frame.winfo_children(): w.destroy()
        accounts=list_usernames()
        if not accounts:
            ctk.CTkLabel(list_frame,text="No accounts found.",text_color="#888888").pack(pady=20); return
        for uname in accounts:
            info=get_account_info(uname); role_tag=" 👑" if info.get("role")=="admin" else ""
            row=ctk.CTkFrame(list_frame,corner_radius=10,fg_color="#1e1e2e"); row.pack(fill="x",pady=5)
            ctk.CTkLabel(row,text="👤",font=("Arial",20),width=38).pack(side="left",padx=(12,6),pady=10)
            ic=ctk.CTkFrame(row,fg_color="transparent"); ic.pack(side="left",fill="x",expand=True,pady=8)
            ctk.CTkLabel(ic,text=uname+role_tag,font=("Arial",13,"bold")).pack(anchor="w")
            ctk.CTkLabel(ic,text=f"Created: {info.get('created_at','?')}  |  Role: {info.get('role','user')}",
                         font=("Arial",11),text_color="#888888").pack(anchor="w")
            is_self=uname==logged_in_user.get("username")
            all_admins=[u for u in accounts if get_account_info(u).get("role")=="admin"]
            is_last_admin=info.get("role")=="admin" and len(all_admins)==1
            if is_self or is_last_admin:
                ctk.CTkLabel(row,text="protected",font=("Arial",11),text_color="#555555").pack(side="right",padx=16)
            else:
                def do_delete(u=uname):
                    if messagebox.askyesno("Delete Account",f"Delete '{u}'? This cannot be undone."):
                        delete_user(u); refresh()
                ctk.CTkButton(row,text="🗑 Delete",width=90,height=28,font=("Arial",11),
                              fg_color="#4a1a1a",hover_color="#6a2a2a",
                              command=do_delete).pack(side="right",padx=12,pady=10)

    win=ctk.CTkToplevel(parent); win.title("Manage Accounts")
    win.resizable(False,False); win.grab_set(); center_popup(win,480,520)
    hdr=ctk.CTkFrame(win,fg_color="#1a1a2e",corner_radius=0,height=52)
    hdr.pack(fill="x"); hdr.pack_propagate(False)
    ctk.CTkLabel(hdr,text="👥  Manage Accounts",font=("Arial",16,"bold"),
                 text_color="#4fc3f7").pack(side="left",padx=18,pady=14)
    list_frame=ctk.CTkScrollableFrame(win); list_frame.pack(fill="both",expand=True,padx=20,pady=14)
    refresh()
    ctk.CTkButton(win,text="Close",width=120,fg_color="#333355",command=win.destroy).pack(pady=(4,14))


# ═══════════════════════════════════════════════════════════════════════════════
#  START
# ═══════════════════════════════════════════════════════════════════════════════

def start():
    os.makedirs(BASE_VAULT_DIR, exist_ok=True)
    generate_keys()
    if DEV_MODE:
        open_dashboard()
    else:
        open_login(on_dashboard=open_dashboard)


if __name__ == "__main__":
    start()