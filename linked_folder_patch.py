"""
linked_folder_patch.py
======================
Drop this file next to dashboard.py (or main.py).

It adds three things:
  1. JSON helpers  – read/write .linked_folders.json inside each case dir
  2. Status helper  – check whether a linked folder's root path is reachable
  3. UI dialogs     – "Link Existing Folder" wizard + case-tile patch utilities

Import in dashboard.py with:
    from linked_folder_patch import (
        load_linked_folders, save_linked_folders,
        get_linked_folder_status, add_linked_folder_ui,
        open_linked_case_ui,
    )
"""

from __future__ import annotations

import json
import os
import shutil
from datetime import datetime
from tkinter import filedialog, messagebox

import customtkinter as ctk
from PIL import Image

# ── colour palette (same as dashboard) ────────────────────────────────────────
C = {
    "bg":     "#0a0c14", "panel":  "#0f1220", "card":   "#131829",
    "card2":  "#161c2e", "border": "#1e2540", "accent": "#3b82f6",
    "accent2":"#60a5fa", "green":  "#22c55e", "red":    "#ef4444",
    "orange": "#f97316", "cyan":   "#06b6d4", "purple": "#a855f7",
    "text":   "#e2e8f0", "muted":  "#64748b", "muted2": "#94a3b8",
    "disconn":"#374151",
}

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".tiff"}
PDF_EXTENSIONS   = {".pdf"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".wmv"}


# ═══════════════════════════════════════════════════════════════════════════════
#  PERSISTENCE HELPERS
# ═══════════════════════════════════════════════════════════════════════════════

def _lf_path(vault_dir: str, case_id: str) -> str:
    return os.path.join(vault_dir, case_id, ".linked_folders.json")


def load_linked_folders(vault_dir: str, case_id: str) -> list[dict]:
    """Return list of linked-folder records for this case."""
    path = _lf_path(vault_dir, case_id)
    try:
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return []


def save_linked_folders(vault_dir: str, case_id: str, records: list[dict]) -> None:
    path = _lf_path(vault_dir, case_id)
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(records, f, indent=2)
    except Exception:
        pass


# ═══════════════════════════════════════════════════════════════════════════════
#  STATUS
# ═══════════════════════════════════════════════════════════════════════════════

def get_linked_folder_status(record: dict) -> tuple[bool, str]:
    """
    Returns (is_accessible, status_label).
    Checks both the root source path AND an optional drive-root sentinel.
    """
    source = record.get("source_path", "")
    if not source:
        return False, "no path"
    if os.path.isdir(source):
        return True, "connected"
    # Try to detect the drive root being gone (Windows drive letter / Linux mount)
    parts = os.path.splitdrive(source)
    drive_root = parts[0] + os.sep if parts[0] else source.split(os.sep)[0] + os.sep
    if not os.path.exists(drive_root):
        return False, "drive disconnected"
    return False, "folder missing"


def any_case_has_linked_folder(vault_dir: str, case_id: str) -> bool:
    return bool(load_linked_folders(vault_dir, case_id))


def case_linked_folders_all_connected(vault_dir: str, case_id: str) -> bool:
    folders = load_linked_folders(vault_dir, case_id)
    if not folders:
        return True  # no linked folders → no connectivity issue
    return all(get_linked_folder_status(r)[0] for r in folders)


# ═══════════════════════════════════════════════════════════════════════════════
#  HELPER: centre a toplevel
# ═══════════════════════════════════════════════════════════════════════════════

def _center(win, w, h):
    win.geometry(f"{w}x{h}")
    win.update_idletasks()
    sx = (win.winfo_screenwidth()  - w) // 2
    sy = (win.winfo_screenheight() - h) // 2
    win.geometry(f"{w}x{h}+{sx}+{sy}")


# ═══════════════════════════════════════════════════════════════════════════════
#  WIZARD:  "Link Existing Folder"
# ═══════════════════════════════════════════════════════════════════════════════

def add_linked_folder_ui(
    parent_win,
    vault_dir: str,
    case_id: str,
    on_done=None,
):
    """
    Opens a multi-step wizard:
      Step 1 – pick folder from disk / external drive
      Step 2 – set a display name (alias) for the link
      Step 3 – choose which files to include
      Step 4 – confirm & save
    """

    # ── wizard state ──────────────────────────────────────────────────────────
    state = {
        "source_path": "",
        "alias":       "",
        "selected":    set(),   # set of filenames (not paths) to include
        "all_files":   [],      # all files in the chosen folder
    }

    win = ctk.CTkToplevel(parent_win)
    win.title("Link Existing Folder")
    win.resizable(True, True)
    win.grab_set()
    _center(win, 640, 580)
    win.configure(fg_color=C["bg"])

    # ── header ────────────────────────────────────────────────────────────────
    hdr = ctk.CTkFrame(win, fg_color=C["panel"], corner_radius=0, height=56)
    hdr.pack(fill="x"); hdr.pack_propagate(False)
    ctk.CTkLabel(hdr, text="🔗  Link Existing Folder",
                 font=("Arial", 15, "bold"), text_color=C["accent2"]).pack(side="left", padx=18, pady=16)
    step_lbl = ctk.CTkLabel(hdr, text="Step 1 of 3",
                             font=("Arial", 11), text_color=C["muted"])
    step_lbl.pack(side="right", padx=18)

    # ── page container ────────────────────────────────────────────────────────
    body = ctk.CTkFrame(win, fg_color="transparent")
    body.pack(fill="both", expand=True, padx=0, pady=0)

    def clear_body():
        for w in body.winfo_children():
            try:
                w.destroy()
            except Exception:
                pass
        try:
            body.update_idletasks()
        except Exception:
            pass

    # ─────────────────────────────────────────────────────────────────────────
    #  STEP 1 – choose folder
    # ─────────────────────────────────────────────────────────────────────────
    def show_step1():
        clear_body(); step_lbl.configure(text="Step 1 of 3")

        pad = ctk.CTkFrame(body, fg_color="transparent")
        pad.pack(fill="both", expand=True, padx=28, pady=20)

        ctk.CTkLabel(pad, text="Choose the folder to link",
                     font=("Arial", 14, "bold"), text_color=C["text"]).pack(anchor="w")
        ctk.CTkLabel(pad,
                     text="Select a folder on this machine or an external / USB drive.\n"
                          "The folder will be linked — files are NOT copied into the vault.",
                     font=("Arial", 11), text_color=C["muted2"],
                     justify="left", wraplength=560).pack(anchor="w", pady=(6, 16))

        # path display card
        path_card = ctk.CTkFrame(pad, fg_color=C["card"], corner_radius=10,
                                  border_width=1, border_color=C["border"])
        path_card.pack(fill="x")
        path_inner = ctk.CTkFrame(path_card, fg_color="transparent"); path_inner.pack(fill="x", padx=14, pady=12)
        ctk.CTkLabel(path_inner, text="📂", font=("Arial", 24)).pack(side="left", padx=(0, 12))
        path_lbl = ctk.CTkLabel(path_inner,
                                 text=state["source_path"] if state["source_path"] else "No folder selected",
                                 font=("Arial", 11),
                                 text_color=C["accent2"] if state["source_path"] else C["muted"],
                                 wraplength=420, justify="left")
        path_lbl.pack(side="left", fill="x", expand=True)

        file_count_lbl = ctk.CTkLabel(pad, text="", font=("Arial", 10), text_color=C["muted"])
        file_count_lbl.pack(anchor="w", pady=(8, 0))

        def browse():
            chosen = filedialog.askdirectory(title="Select folder to link")
            if not chosen:
                return
            state["source_path"] = chosen
            path_lbl.configure(text=chosen, text_color=C["accent2"])
            try:
                files = [f for f in os.listdir(chosen)
                         if os.path.isfile(os.path.join(chosen, f)) and not f.startswith(".")]
                state["all_files"] = files
                file_count_lbl.configure(
                    text=f"  ✓  {len(files)} file(s) found in this folder"
                )
            except PermissionError:
                state["all_files"] = []
                file_count_lbl.configure(text="  ⚠  Permission denied reading folder", text_color=C["red"])

        ctk.CTkButton(pad, text="📂  Browse…", width=160, height=36,
                      font=("Arial", 12, "bold"),
                      fg_color=C["accent"], hover_color="#2563eb",
                      command=browse).pack(anchor="w", pady=(14, 0))

        # ── info box about external drives ───────────────────────────────────
        info = ctk.CTkFrame(pad, fg_color="#0d1626", corner_radius=8,
                            border_width=1, border_color="#1e3a60")
        info.pack(fill="x", pady=(18, 0))
        ctk.CTkLabel(info,
                     text="💡  External / USB drives:  If the drive is unplugged later, the case will "
                          "show a  🔌 disconnected  indicator.  Reconnect the drive and reopen the "
                          "case to restore full access.",
                     font=("Arial", 9), text_color="#64748b",
                     wraplength=540, justify="left").pack(padx=14, pady=10)

        # ── nav buttons ───────────────────────────────────────────────────────
        nav = ctk.CTkFrame(win, fg_color=C["panel"], corner_radius=0, height=52)
        nav.pack(fill="x", side="bottom"); nav.pack_propagate(False)
        ctk.CTkButton(nav, text="Cancel", width=90, height=32, fg_color=C["card"],
                      hover_color=C["border"], command=win.destroy).pack(side="left", padx=14, pady=10)
        ctk.CTkButton(nav, text="Next →", width=110, height=32,
                      font=("Arial", 12, "bold"),
                      fg_color=C["accent"], hover_color="#2563eb",
                      command=lambda: (
                          messagebox.showwarning("No folder", "Please select a folder first.")
                          if not state["source_path"] else show_step2()
                      )).pack(side="right", padx=14, pady=10)

    # ─────────────────────────────────────────────────────────────────────────
    #  STEP 2 – alias name
    # ─────────────────────────────────────────────────────────────────────────
    def show_step2():
        clear_body(); step_lbl.configure(text="Step 2 of 3")

        pad = ctk.CTkFrame(body, fg_color="transparent")
        pad.pack(fill="both", expand=True, padx=28, pady=20)

        ctk.CTkLabel(pad, text="Name this linked folder",
                     font=("Arial", 14, "bold"), text_color=C["text"]).pack(anchor="w")
        ctk.CTkLabel(pad,
                     text="Give a short display name for this folder link.\n"
                          "This is how it will appear inside the case — the original folder is NOT renamed.",
                     font=("Arial", 11), text_color=C["muted2"],
                     justify="left", wraplength=560).pack(anchor="w", pady=(6, 16))

        # source path badge
        badge = ctk.CTkFrame(pad, fg_color="#0d1626", corner_radius=6,
                             border_width=1, border_color=C["border"])
        badge.pack(fill="x", pady=(0, 14))
        ctk.CTkLabel(badge, text=f"📂  {state['source_path']}",
                     font=("Arial", 10), text_color=C["muted"],
                     wraplength=560, justify="left").pack(padx=12, pady=8)

        # alias entry
        default_alias = os.path.basename(state["source_path"]) or "Linked Folder"
        if not state["alias"]:
            state["alias"] = default_alias

        ctk.CTkLabel(pad, text="Display name", font=("Arial", 11, "bold"),
                     text_color=C["muted2"]).pack(anchor="w")
        alias_entry = ctk.CTkEntry(pad, font=("Arial", 13), height=38,
                                    fg_color=C["card"], border_color=C["border"],
                                    placeholder_text="e.g.  Crime Scene Photos")
        alias_entry.pack(fill="x", pady=(4, 0))
        alias_entry.insert(0, state["alias"])

        ctk.CTkLabel(pad,
                     text="⚠  Only the display name is customisable.  "
                          "File names inside the folder cannot be renamed here.",
                     font=("Arial", 9), text_color=C["muted"]).pack(anchor="w", pady=(8, 0))

        nav = ctk.CTkFrame(win, fg_color=C["panel"], corner_radius=0, height=52)
        nav.pack(fill="x", side="bottom"); nav.pack_propagate(False)
        ctk.CTkButton(nav, text="← Back", width=90, height=32, fg_color=C["card"],
                      hover_color=C["border"], command=show_step1).pack(side="left", padx=14, pady=10)
        ctk.CTkButton(nav, text="Next →", width=110, height=32,
                      font=("Arial", 12, "bold"),
                      fg_color=C["accent"], hover_color="#2563eb",
                      command=lambda: _advance_step2(alias_entry.get().strip())
                      ).pack(side="right", padx=14, pady=10)

    def _advance_step2(alias: str):
        if not alias:
            messagebox.showwarning("Name required", "Please enter a display name."); return
        state["alias"] = alias
        show_step3()

    # ─────────────────────────────────────────────────────────────────────────
    #  STEP 3 – file selector
    # ─────────────────────────────────────────────────────────────────────────
    def show_step3():
        clear_body(); step_lbl.configure(text="Step 3 of 3")

        pad = ctk.CTkFrame(body, fg_color="transparent")
        pad.pack(fill="both", expand=True, padx=28, pady=12)

        ctk.CTkLabel(pad, text="Select files to include",
                     font=("Arial", 14, "bold"), text_color=C["text"]).pack(anchor="w")
        ctk.CTkLabel(pad,
                     text="Only checked files will be tracked / hashed in the blockchain.\n"
                          "You cannot rename individual files — their original names are preserved.",
                     font=("Arial", 11), text_color=C["muted2"],
                     justify="left", wraplength=560).pack(anchor="w", pady=(4, 8))

        # select-all row
        sel_bar = ctk.CTkFrame(pad, fg_color="transparent"); sel_bar.pack(fill="x", pady=(0, 4))
        sel_all_var = ctk.BooleanVar(value=True)

        check_vars: dict[str, ctk.BooleanVar] = {}

        def toggle_all():
            v = sel_all_var.get()
            for fname, cv in check_vars.items():
                cv.set(v)
                if v:
                    state["selected"].add(fname)
                else:
                    state["selected"].discard(fname)

        ctk.CTkCheckBox(sel_bar, text="Select / deselect all",
                        variable=sel_all_var, font=("Arial", 11),
                        text_color=C["muted2"], command=toggle_all).pack(side="left")
        count_lbl = ctk.CTkLabel(sel_bar, text=f"{len(state['all_files'])} file(s)",
                                  font=("Arial", 10), text_color=C["muted"])
        count_lbl.pack(side="right")

        scroll = ctk.CTkScrollableFrame(pad, fg_color=C["card"], corner_radius=10,
                                         border_width=1, border_color=C["border"])
        scroll.pack(fill="both", expand=True)

        def _get_emoji(fname):
            ext = os.path.splitext(fname)[1].lower()
            if ext in IMAGE_EXTENSIONS:               return "🖼️"
            if ext in VIDEO_EXTENSIONS:               return "🎬"
            if ext in PDF_EXTENSIONS:                 return "📄"
            if ext in {".mp3",".wav",".aac",".flac"}: return "🎵"
            if ext in {".doc",".docx"}:               return "📝"
            if ext in {".xls",".xlsx"}:               return "📊"
            if ext in {".zip",".rar",".7z"}:          return "🗜️"
            return "📁"

        # initialise selection to all files
        if not state["selected"]:
            state["selected"] = set(state["all_files"])

        if not state["all_files"]:
            ctk.CTkLabel(scroll, text="No files found in this folder.",
                         font=("Arial", 11), text_color=C["muted"]).pack(pady=30)
        else:
            for fname in sorted(state["all_files"]):
                row = ctk.CTkFrame(scroll, fg_color="transparent"); row.pack(fill="x", pady=1)
                var = ctk.BooleanVar(value=fname in state["selected"])
                check_vars[fname] = var

                def _toggle(fn=fname, v=var):
                    if v.get():
                        state["selected"].add(fn)
                    else:
                        state["selected"].discard(fn)

                ctk.CTkLabel(row, text=_get_emoji(fname), font=("Arial", 14),
                             width=28).pack(side="left", padx=(8, 4), pady=4)
                ctk.CTkCheckBox(row, text=fname, variable=var,
                                font=("Arial", 11), text_color=C["text"],
                                command=_toggle).pack(side="left", padx=4, pady=4)
                # file size hint
                fp = os.path.join(state["source_path"], fname)
                try:
                    sb = os.path.getsize(fp)
                    sz = (f"{sb/1_048_576:.1f} MB" if sb >= 1_048_576 else
                          f"{sb/1024:.1f} KB"      if sb >= 1024       else f"{sb} B")
                    ctk.CTkLabel(row, text=sz, font=("Arial", 9),
                                 text_color=C["muted"]).pack(side="right", padx=10)
                except Exception:
                    pass

        nav = ctk.CTkFrame(win, fg_color=C["panel"], corner_radius=0, height=52)
        nav.pack(fill="x", side="bottom"); nav.pack_propagate(False)
        ctk.CTkButton(nav, text="← Back", width=90, height=32, fg_color=C["card"],
                      hover_color=C["border"], command=show_step2).pack(side="left", padx=14, pady=10)
        ctk.CTkButton(nav, text="✔  Link Folder", width=130, height=32,
                      font=("Arial", 12, "bold"),
                      fg_color="#1a3a1a", hover_color="#2a5a2a",
                      command=_finish).pack(side="right", padx=14, pady=10)

    # ─────────────────────────────────────────────────────────────────────────
    #  FINISH – persist the record
    # ─────────────────────────────────────────────────────────────────────────
    def _finish():
        if not state["selected"] and state["all_files"]:
            if not messagebox.askyesno("No files selected",
                                       "You haven't selected any files.\n"
                                       "Link the folder anyway (you can add files later)?"):
                return

        records = load_linked_folders(vault_dir, case_id)
        new_record = {
            "id":          f"lf_{datetime.now().strftime('%Y%m%d%H%M%S')}",
            "source_path": state["source_path"],
            "alias":       state["alias"],
            "selected_files": sorted(state["selected"]),
            "linked_at":   datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        records.append(new_record)
        save_linked_folders(vault_dir, case_id, records)

        # FIX: Destroy window first, then schedule on_done callback via after()
        # so the window destruction event completes before the parent redraws.
        # This prevents the UI from hanging when open_case() is called in on_done.
        win.destroy()
        if on_done:
            try:
                parent_win.after(50, on_done)
            except Exception:
                on_done()

    show_step1()


# ═══════════════════════════════════════════════════════════════════════════════
#  LINKED FOLDER PANEL  (shown inside open_case)
# ═══════════════════════════════════════════════════════════════════════════════

def open_linked_case_ui(
    parent_win,
    vault_dir: str,
    case_id: str,
    blockchain,
    on_refresh=None,
):
    """
    Opens a popup showing all linked folders for this case.
    Each folder shows:
      - connection status (connected / drive disconnected / folder missing)
      - list of tracked files with their blockchain / hash status
      - if disconnected: dimmed tiles + warning banner with reconnect hint
    """
    from modules.hashing import generate_hash     # imported lazily to avoid circular deps
    from modules.signature import sign_hash

    records = load_linked_folders(vault_dir, case_id)
    if not records:
        messagebox.showinfo("No linked folders",
                            "This case has no linked folders yet.\n"
                            "Use  'Link Existing Folder'  when creating or editing a case.")
        return

    popup = ctk.CTkToplevel(parent_win)
    popup.title(f"Linked Folders — {case_id}")
    popup.resizable(True, True)
    popup.grab_set()
    _center(popup, 700, 620)
    popup.configure(fg_color=C["bg"])

    # header
    hdr = ctk.CTkFrame(popup, fg_color=C["panel"], corner_radius=0, height=56)
    hdr.pack(fill="x"); hdr.pack_propagate(False)
    ctk.CTkLabel(hdr, text="🔗  Linked Folders",
                 font=("Arial", 15, "bold"), text_color=C["accent2"]).pack(side="left", padx=18, pady=16)
    ctk.CTkLabel(hdr, text=case_id, font=("Arial", 11), text_color=C["muted"]).pack(side="left", pady=16)

    scroll = ctk.CTkScrollableFrame(popup, fg_color="transparent")
    scroll.pack(fill="both", expand=True, padx=16, pady=12)

    def _file_emoji(fname):
        ext = os.path.splitext(fname)[1].lower()
        if ext in IMAGE_EXTENSIONS:               return "🖼️"
        if ext in VIDEO_EXTENSIONS:               return "🎬"
        if ext in PDF_EXTENSIONS:                 return "📄"
        if ext in {".mp3",".wav",".aac",".flac"}: return "🎵"
        if ext in {".doc",".docx"}:               return "📝"
        if ext in {".xls",".xlsx"}:               return "📊"
        if ext in {".zip",".rar",".7z"}:          return "🗜️"
        return "📁"

    def render_all():
        # FIX: Safe destroy with idletasks flush to prevent geometry deadlock
        for w in scroll.winfo_children():
            try:
                w.destroy()
            except Exception:
                pass
        try:
            scroll.update_idletasks()
        except Exception:
            pass

        current_records = load_linked_folders(vault_dir, case_id)

        for rec in current_records:
            accessible, status_label = get_linked_folder_status(rec)
            alias       = rec.get("alias", os.path.basename(rec.get("source_path", "?")))
            source      = rec.get("source_path", "")
            sel_files   = rec.get("selected_files", [])
            linked_at   = rec.get("linked_at", "")

            # ── folder card ──────────────────────────────────────────────────
            card_bd  = C["border"] if accessible else "#3a2a10"
            card_fg  = C["card"]   if accessible else "#0f0e0c"
            card = ctk.CTkFrame(scroll, fg_color=card_fg, corner_radius=12,
                                border_width=1, border_color=card_bd)
            card.pack(fill="x", pady=6)

            # card header
            chdr = ctk.CTkFrame(card, fg_color=C["card2"] if accessible else "#1a1508",
                                corner_radius=0)
            chdr.pack(fill="x")
            chdr_l = ctk.CTkFrame(chdr, fg_color="transparent"); chdr_l.pack(side="left", padx=12, pady=8)
            ctk.CTkLabel(chdr_l, text="🔗" if accessible else "🔌",
                         font=("Arial", 18)).pack(side="left", padx=(0, 8))
            name_col = ctk.CTkFrame(chdr_l, fg_color="transparent"); name_col.pack(side="left")
            ctk.CTkLabel(name_col, text=alias,
                         font=("Arial", 13, "bold"),
                         text_color=C["accent2"] if accessible else "#a07840").pack(anchor="w")
            ctk.CTkLabel(name_col, text=source,
                         font=("Arial", 9), text_color=C["muted"],
                         wraplength=380, justify="left").pack(anchor="w")

            # status badge
            if accessible:
                badge_fg, badge_bd, badge_tc = "#0d2a1a", "#1e6040", C["green"]
                badge_txt = "● Connected"
            elif "drive" in status_label:
                badge_fg, badge_bd, badge_tc = "#2a1a0d", "#6a3a10", C["orange"]
                badge_txt = "🔌 Drive Disconnected"
            else:
                badge_fg, badge_bd, badge_tc = "#2a0d0d", "#6a1010", C["red"]
                badge_txt = "⚠ Folder Missing"

            bf = ctk.CTkFrame(chdr, fg_color=badge_fg, corner_radius=6,
                              border_width=1, border_color=badge_bd)
            bf.pack(side="right", padx=12, pady=8)
            ctk.CTkLabel(bf, text=badge_txt, font=("Arial", 10, "bold"),
                         text_color=badge_tc).pack(padx=10, pady=4)

            ctk.CTkLabel(chdr, text=f"Linked {linked_at}",
                         font=("Arial", 9), text_color=C["muted"]).pack(side="right", padx=6, pady=8)

            # ── disconnected warning banner ───────────────────────────────────
            if not accessible:
                warn = ctk.CTkFrame(card, fg_color="#1a1205", corner_radius=0)
                warn.pack(fill="x")
                ctk.CTkLabel(warn,
                             text=f"  🔌  Drive or folder not accessible.  "
                                  f"Reconnect  \"{os.path.splitdrive(source)[0] or source.split(os.sep)[0]}\"  "
                                  f"and reopen this panel to restore access.",
                             font=("Arial", 10), text_color="#c08030",
                             justify="left", wraplength=620).pack(fill="x", padx=14, pady=10)

                # dim file list
                dim_frame = ctk.CTkFrame(card, fg_color="transparent")
                dim_frame.pack(fill="x", padx=12, pady=6)
                for fname in sel_files:
                    r = ctk.CTkFrame(dim_frame, fg_color="transparent"); r.pack(fill="x", pady=1)
                    ctk.CTkLabel(r, text=_file_emoji(fname), font=("Arial", 13),
                                 text_color="#3a3020", width=26).pack(side="left", padx=(4, 6))
                    ctk.CTkLabel(r, text=fname, font=("Arial", 10),
                                 text_color="#3a3020").pack(side="left")
                    ctk.CTkLabel(r, text="— disconnected —",
                                 font=("Arial", 9), text_color="#2a2010").pack(side="right", padx=8)
                continue   # skip hash/status rows for disconnected folders

            # ── connected: show file rows with live status ────────────────────
            files_frame = ctk.CTkFrame(card, fg_color="transparent")
            files_frame.pack(fill="x", padx=12, pady=6)

            # If sel_files is empty but folder is accessible, auto-scan and show all
            display_files = list(sel_files)
            auto_scanned = False
            if not display_files and accessible:
                try:
                    display_files = sorted(
                        f for f in os.listdir(source)
                        if os.path.isfile(os.path.join(source, f)) and not f.startswith(".")
                    )
                    auto_scanned = bool(display_files)
                except Exception:
                    display_files = []

            if not display_files:
                ctk.CTkLabel(files_frame,
                             text="📭  No files in this linked folder.",
                             font=("Arial", 11), text_color=C["muted"]).pack(pady=16)
                continue

            if auto_scanned:
                warn_row = ctk.CTkFrame(files_frame, fg_color="#1a1a08", corner_radius=6,
                                        border_width=1, border_color="#4a4a10")
                warn_row.pack(fill="x", pady=(0, 8))
                ctk.CTkLabel(warn_row,
                             text=f"⚠  {len(display_files)} file(s) found but not tracked — click Save to add them.",
                             font=("Arial", 10), text_color="#c0c030").pack(side="left", padx=12, pady=8)

                def _save_scanned(r_rec=rec, files=display_files):
                    _recs = load_linked_folders(vault_dir, case_id)
                    for _r in _recs:
                        if _r["id"] == r_rec["id"]:
                            _r["selected_files"] = sorted(files)
                            break
                    save_linked_folders(vault_dir, case_id, _recs)
                    try: popup.after(50, render_all)
                    except: render_all()

                ctk.CTkButton(warn_row, text="💾 Save", width=80, height=28,
                              font=("Arial", 10, "bold"),
                              fg_color="#1a3a1a", hover_color="#2a5a2a",
                              command=_save_scanned).pack(side="right", padx=8, pady=8)

            any_unregistered = False
            for fname in display_files:
                fp = os.path.join(source, fname)
                r = ctk.CTkFrame(files_frame, fg_color=C["card"], corner_radius=6)
                r.pack(fill="x", pady=2)

                # emoji
                ext = os.path.splitext(fname)[1].lower()
                emoji = ("🖼️" if ext in IMAGE_EXTENSIONS else "🎬" if ext in VIDEO_EXTENSIONS else
                         "📄" if ext in PDF_EXTENSIONS else "🎵" if ext in {".mp3",".wav",".aac",".flac"} else
                         "📝" if ext in {".doc",".docx"} else "📊" if ext in {".xls",".xlsx"} else
                         "🗜️" if ext in {".zip",".rar",".7z"} else "📁")
                ctk.CTkLabel(r, text=emoji, font=("Arial", 13),
                             width=26).pack(side="left", padx=(8, 4), pady=6)
                ctk.CTkLabel(r, text=fname, font=("Arial", 10),
                             text_color=C["text"]).pack(side="left", pady=6)

                if not os.path.isfile(fp):
                    ctk.CTkLabel(r, text="⚠ missing from source",
                                 font=("Arial", 9), text_color=C["orange"]).pack(side="right", padx=8)
                    continue

                # file size
                try:
                    sb = os.path.getsize(fp)
                    sz = (f"{sb/1_048_576:.1f} MB" if sb >= 1_048_576 else
                          f"{sb/1024:.1f} KB" if sb >= 1024 else f"{sb} B")
                    ctk.CTkLabel(r, text=sz, font=("Arial", 8),
                                 text_color=C["muted"]).pack(side="right", padx=4, pady=6)
                except Exception:
                    pass

                # blockchain status — safe hash check
                vkey = f"lf:{rec['id']}:{fname}"
                try:
                    block_rec = blockchain.get_record(case_id, vkey)
                except Exception:
                    block_rec = None

                if block_rec is None:
                    any_unregistered = True
                    status_txt, status_col = "○ Not registered", C["orange"]
                else:
                    try:
                        current_hash = generate_hash(fp)
                        if block_rec.get("hash") == current_hash:
                            status_txt, status_col = "● Verified", C["green"]
                        else:
                            status_txt, status_col = "⚠ Tampered", C["red"]
                    except Exception:
                        status_txt, status_col = "? Hash error", C["muted"]

                ctk.CTkLabel(r, text=status_txt, font=("Arial", 9, "bold"),
                             text_color=status_col).pack(side="right", padx=8, pady=6)

            # ── register unregistered files button ───────────────────────────
            if any_unregistered:
                def register_all(r_rec=rec):
                    from modules.signature import sign_hash as _sign
                    _records = load_linked_folders(vault_dir, case_id)
                    for _r in _records:
                        if _r["id"] != r_rec["id"]: continue
                        for fname in _r.get("selected_files", []):
                            fp = os.path.join(_r["source_path"], fname)
                            if not os.path.isfile(fp): continue
                            vkey = f"lf:{_r['id']}:{fname}"
                            if blockchain.get_record(case_id, vkey) is None:
                                try:
                                    fh  = generate_hash(fp)
                                    sig = _sign(fh)
                                    blockchain.add_record(
                                        case_id=case_id, file_name=vkey,
                                        file_hash=fh, signature=sig,
                                        timestamp=str(datetime.now())
                                    )
                                except Exception:
                                    pass
                    # FIX: Defer render_all via after() so blockchain write completes
                    # and current event finishes before rebuilding UI
                    try:
                        popup.after(50, render_all)
                    except Exception:
                        render_all()
                    # Also refresh the case grid if callback provided
                    if on_refresh:
                        try:
                            popup.after(60, on_refresh)
                        except Exception:
                            pass

                ctk.CTkButton(files_frame, text="🔗  Register all in blockchain",
                              width=220, height=28, font=("Arial", 10),
                              fg_color="#0d1f3a", hover_color="#1a3060",
                              border_width=1, border_color=C["accent"],
                              text_color=C["accent2"], corner_radius=6,
                              command=register_all).pack(anchor="w", pady=(6, 2))

            # ── remove link button ────────────────────────────────────────────
            ctk.CTkFrame(card, fg_color=C["border"], height=1).pack(fill="x", padx=12)
            foot = ctk.CTkFrame(card, fg_color="transparent"); foot.pack(fill="x", padx=12, pady=6)

            def remove_link(rid=rec["id"]):
                if not messagebox.askyesno("Remove link",
                                           "Remove this folder link?\n"
                                           "Original files are NOT deleted."):
                    return
                recs = load_linked_folders(vault_dir, case_id)
                recs = [x for x in recs if x["id"] != rid]
                save_linked_folders(vault_dir, case_id, recs)
                # FIX: Defer render_all to avoid hang during button event processing
                try:
                    popup.after(50, render_all)
                except Exception:
                    render_all()
                if on_refresh:
                    try:
                        popup.after(60, on_refresh)
                    except Exception:
                        pass

            ctk.CTkButton(foot, text="✕  Remove link", width=120, height=26,
                          font=("Arial", 10), fg_color="#2a0d0d",
                          hover_color="#4a1a1a", text_color="#ef9a9a",
                          corner_radius=6, command=remove_link).pack(side="left")
            ctk.CTkLabel(foot, text="Files are NOT deleted from their original location.",
                         font=("Arial", 9), text_color=C["muted"]).pack(side="left", padx=8)

    render_all()

    # refresh button
    ctk.CTkButton(popup, text="🔄  Refresh status", width=160, height=30,
                  font=("Arial", 11), fg_color=C["card"],
                  hover_color=C["border"], text_color=C["muted2"],
                  command=lambda: popup.after(0, render_all)).pack(pady=(4, 4))
    ctk.CTkButton(popup, text="Close", width=120, height=30,
                  fg_color=C["card2"], hover_color=C["border"],
                  command=popup.destroy).pack(pady=(0, 14))


# ═══════════════════════════════════════════════════════════════════════════════
#  CASE-TILE HELPER  (call this from load_cases to overlay the 🔌 indicator)
# ═══════════════════════════════════════════════════════════════════════════════

def get_case_link_status(vault_dir: str, case_id: str) -> tuple[bool, int]:
    """
    Returns (has_links, disconnected_count).
    Use to decide whether to dim the case tile and show 🔌.
    """
    records = load_linked_folders(vault_dir, case_id)
    if not records:
        return False, 0
    disconnected = sum(1 for r in records if not get_linked_folder_status(r)[0])
    return True, disconnected