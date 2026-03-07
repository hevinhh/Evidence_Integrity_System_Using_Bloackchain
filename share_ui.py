"""
share_ui.py
-----------
All UI logic for the Share Case and Inbox features.

Send flow:
    1. Zip + hash files (per-file manifest + zip hash)
    2. Write hashes to Sepolia testnet  → get tx_hash
    3. Upload zip to file.io            → get file_url
    4. Push {file_url, tx_hash} to MongoDB receiver inbox

Receive flow:
    1. Read tx_hash from MongoDB
    2. Fetch zip_hash + file_manifest FROM CHAIN (not MongoDB)
    3. Download zip from file.io
    4. Level 1: compare zip hash vs chain record
    5. Level 2: compare each extracted file vs chain manifest
    6. Show per-file result table + Etherscan link

Functions exposed:
    open_share_popup(dashboard, logged_in_user, case_id, vault_dir, C)
    open_inbox_popup(dashboard, logged_in_user, vault_dir, blockchain, C, on_refresh)
    get_inbox_count(username)
"""

import os
import threading
from tkinter import messagebox

import customtkinter as ctk

from modules.mongodb_client import (
    get_all_online_usernames,
    receiver_exists,
    send_transfer,
    get_pending_transfers,
    mark_transfer_accepted,
    get_sent_transfers,
    finalize_transfer,
)
from modules.transfer import (
    create_case_zip,
    upload_to_fileio,
    cleanup_zip,
    download_and_verify,
)
from modules.blockchain_chain import (
    write_to_chain,
    get_explorer_url,
    chain_available,
    ChainError,
)


def center_popup(win, w, h):
    win.update_idletasks()
    sw = win.winfo_screenwidth()
    sh = win.winfo_screenheight()
    win.geometry(f"{w}x{h}+{(sw-w)//2}+{(sh-h)//2}")


def get_inbox_count(username: str) -> int:
    try:
        transfers = get_pending_transfers(username)
        # Count pending ones for badge (not already-accepted ones)
        return sum(1 for t in transfers if t.get("status") == "pending")
    except Exception:
        return 0


# ═══════════════════════════════════════════════════════════════════════════════
#  SHARE CASE POPUP
# ═══════════════════════════════════════════════════════════════════════════════

def open_share_popup(dashboard, logged_in_user, case_id, vault_dir, C):
    sender    = logged_in_user.get("username", "unknown")
    case_path = os.path.join(vault_dir, case_id)

    try:
        files = [
            f for f in os.listdir(case_path)
            if os.path.isfile(os.path.join(case_path, f)) and not f.startswith(".")
        ]
    except Exception:
        files = []
    if not files:
        messagebox.showwarning("Empty Case",
            "This case has no files to share.\nAdd evidence files before sharing.")
        return

    popup = ctk.CTkToplevel(dashboard)
    popup.title("Share Case")
    popup.resizable(False, False)
    popup.grab_set()
    center_popup(popup, 500, 620)
    popup.configure(fg_color=C["bg"])

    # ── Header ───────────────────────────────────────────────────────────────
    hdr = ctk.CTkFrame(popup, fg_color=C["panel"], corner_radius=0, height=58)
    hdr.pack(fill="x"); hdr.pack_propagate(False)
    ctk.CTkLabel(hdr, text="📤  Share Case", font=("Arial", 15, "bold"),
                 text_color=C["accent2"]).pack(side="left", padx=16, pady=16)
    ctk.CTkLabel(hdr, text=case_id, font=("Arial", 11),
                 text_color=C["muted"]).pack(side="right", padx=16)

    # Chain status badge — checked in background so UI opens instantly
    chain_state = {"ok": True}   # optimistic default
    chain_info  = ctk.CTkFrame(popup, fg_color="#0d1626", corner_radius=0)
    chain_info.pack(fill="x")
    chain_lbl = ctk.CTkLabel(chain_info, text="  🔄  Checking Sepolia connection…",
                 font=("Arial", 9), text_color=C["muted"])
    chain_lbl.pack(anchor="w", padx=14, pady=6)
    ctk.CTkLabel(chain_info,
        text=f"  📁  {len(files)} file(s) · per-file SHA-256 + zip SHA-256 · Sepolia testnet",
        font=("Arial", 9), text_color=C["muted"]).pack(anchor="w", padx=14, pady=(0, 6))

    def _check_chain():
        ok = chain_available()
        chain_state["ok"] = ok
        icon  = "🔗  Sepolia testnet connected — hashes will be written on-chain" if ok \
                else "⚠️  Blockchain unavailable — check WEB3_RPC_URL in config.py"
        color = C["green"] if ok else C["orange"]
        popup.after(0, lambda: chain_lbl.configure(text=f"  {icon}", text_color=color))

    threading.Thread(target=_check_chain, daemon=True).start()

    body = ctk.CTkFrame(popup, fg_color="transparent")
    body.pack(fill="both", expand=True, padx=20, pady=12)

    # ── Search + user list ────────────────────────────────────────────────────
    ctk.CTkLabel(body, text="Search & select receiver",
                 font=("Arial", 11, "bold"), text_color=C["muted2"]).pack(anchor="w", pady=(0, 6))
    search_var   = ctk.StringVar()
    ctk.CTkEntry(body, textvariable=search_var,
                 placeholder_text="Type to search users…",
                 font=("Arial", 12), height=36,
                 fg_color=C["card"], border_color=C["border"]).pack(fill="x", pady=(0, 8))

    list_frame = ctk.CTkScrollableFrame(body, fg_color=C["card"], corner_radius=8,
                                         border_width=1, border_color=C["border"], height=200)
    list_frame.pack(fill="x")

    selected_user = {"value": None}
    _all_users    = []

    def load_users():
        for w in list_frame.winfo_children(): w.destroy()
        ctk.CTkLabel(list_frame, text="⏳  Loading users…",
                     font=("Arial", 11), text_color=C["muted"]).pack(pady=20)
        popup.after(10, _fetch_users)

    def _fetch_users():
        try:    users = get_all_online_usernames(exclude=sender)
        except: users = []
        _all_users.clear(); _all_users.extend(users)
        popup.after(0, lambda: _render_users(users))

    def _render_users(users):
        for w in list_frame.winfo_children(): w.destroy()
        if not users:
            ctk.CTkLabel(list_frame, text="No other users registered yet.",
                         font=("Arial", 11), text_color=C["muted"]).pack(pady=20)
            return
        for u in users: _make_user_row(u)

    def _make_user_row(username):
        is_sel = selected_user["value"] == username
        row    = ctk.CTkFrame(list_frame,
                              fg_color="#1a2540" if is_sel else "transparent",
                              corner_radius=6, cursor="hand2")
        row.pack(fill="x", pady=2, padx=4)
        ctk.CTkLabel(row, text="👤", font=("Arial", 14), width=28).pack(
            side="left", padx=(8, 4), pady=8)
        ctk.CTkLabel(row, text=username, font=("Arial", 12),
                     text_color=C["accent2"] if is_sel else C["text"]).pack(side="left", pady=8)
        if is_sel:
            ctk.CTkLabel(row, text="✔", font=("Arial", 12, "bold"),
                         text_color=C["green"]).pack(side="right", padx=10)

        def select(u=username):
            selected_user["value"] = u
            q = search_var.get().strip().lower()
            filtered = [uu for uu in _all_users if not q or q in uu.lower()]
            for w in list_frame.winfo_children(): w.destroy()
            for uu in filtered: _make_user_row(uu)
            confirm_btn.configure(state="normal", fg_color="#1a3a1a", hover_color="#2a5a2a")

        row.bind("<Button-1>", lambda e: select())
        for ch in row.winfo_children():
            ch.bind("<Button-1>", lambda e: select())

    def on_search(*_):
        q        = search_var.get().strip().lower()
        filtered = [u for u in _all_users if not q or q in u.lower()]
        for w in list_frame.winfo_children(): w.destroy()
        if not filtered:
            ctk.CTkLabel(list_frame, text="No users match.",
                         font=("Arial", 11), text_color=C["muted"]).pack(pady=20)
            return
        for u in filtered: _make_user_row(u)

    search_var.trace_add("write", on_search)

    status_lbl = ctk.CTkLabel(body, text="", font=("Arial", 10),
                               text_color=C["muted2"], wraplength=460, justify="left")
    status_lbl.pack(anchor="w", pady=(10, 0))
    progress = ctk.CTkProgressBar(body, fg_color=C["card"], progress_color=C["accent"])
    progress.set(0)

    btn_row   = ctk.CTkFrame(popup, fg_color=C["panel"], height=56)
    btn_row.pack(fill="x", side="bottom"); btn_row.pack_propagate(False)
    btn_inner = ctk.CTkFrame(btn_row, fg_color="transparent")
    btn_inner.pack(expand=True, pady=10)

    confirm_btn = ctk.CTkButton(
        btn_inner, text="📤  Send Case", width=150, height=36,
        font=("Arial", 12, "bold"), fg_color=C["card2"], hover_color=C["card2"],
        state="disabled", command=lambda: start_transfer())
    confirm_btn.pack(side="left", padx=8)
    ctk.CTkButton(btn_inner, text="Cancel", width=90, height=36,
                  fg_color=C["card"], hover_color=C["border"],
                  command=popup.destroy).pack(side="left", padx=8)

    # ── Transfer logic ────────────────────────────────────────────────────────
    def start_transfer():
        receiver = selected_user["value"]
        if not receiver:
            messagebox.showwarning("Select Receiver", "Please select a user to send to.")
            return
        if not chain_state["ok"]:
            if not messagebox.askyesno("Blockchain Unavailable",
                "Sepolia testnet is not connected.\n\n"
                "Hashes will NOT be written on-chain — "
                "verification will be weaker (MongoDB only).\n\n"
                "Continue anyway?"):
                return
        confirm_btn.configure(state="disabled", text="⏳  Preparing…")
        status_lbl.configure(text="Step 1/4 — Zipping and hashing files…",
                             text_color=C["muted2"])
        progress.pack(fill="x", pady=(6, 0))
        progress.set(0.05)
        popup.update_idletasks()
        threading.Thread(target=_do_transfer, args=(receiver,), daemon=True).start()

    def _do_transfer(receiver):
        def _ui(fn): popup.after(0, fn)

        # ── Step 1: Zip + compute hashes ─────────────────────────────────────
        _ui(lambda: status_lbl.configure(
            text="Step 1/4 — Zipping files + computing per-file and zip hashes…"))
        _ui(lambda: progress.set(0.15))

        zip_path, zip_hash, file_manifest = create_case_zip(case_path, case_id)
        if not zip_path:
            _ui(lambda: _fail("Failed to create zip. Check the case folder."))
            return

        n = len(file_manifest)
        print(f"[share_ui] Zipped {n} files, zip_hash={zip_hash[:16]}…")

        # ── Step 2: Write hashes to Sepolia ───────────────────────────────────
        tx_hash      = None
        block_number = 0

        if chain_state["ok"]:
            _ui(lambda: status_lbl.configure(
                text="Step 2/4 — Writing hashes to Sepolia testnet… (takes ~15–30s)"))
            _ui(lambda: progress.set(0.35))

            try:
                tx_hash, block_number = write_to_chain(
                    case_id, zip_hash, file_manifest, sender
                )
                print(f"[share_ui] Chain write OK — tx={tx_hash}, block={block_number}")
                _ui(lambda: status_lbl.configure(
                    text=f"Step 2/4 — Mined in block {block_number} ✅"))
            except ChainError as ce:
                err = str(ce)
                _ui(lambda: _fail(f"Blockchain write failed:\n{err}"))
                cleanup_zip(zip_path)
                return
        else:
            # Chain unavailable — skip step 2, note it in the record
            tx_hash      = "NO_CHAIN"
            block_number = 0
            _ui(lambda: status_lbl.configure(
                text="Step 2/4 — Blockchain skipped (unavailable)"))
            _ui(lambda: progress.set(0.35))

        # ── Step 3: Upload zip ────────────────────────────────────────────────
        _ui(lambda: status_lbl.configure(
            text="Step 3/4 — Uploading zip… (file.io → 0x0.st → tmpfiles.org)"))
        _ui(lambda: progress.set(0.55))

        file_url, upload_error = upload_to_fileio(zip_path)
        cleanup_zip(zip_path)

        if not file_url:
            _ui(lambda: _fail("Upload failed on all 3 providers.\n\n" + upload_error))
            return

        # ── Step 4: Push to MongoDB ───────────────────────────────────────────
        _ui(lambda: status_lbl.configure(
            text="Step 4/4 — Notifying receiver via MongoDB…"))
        _ui(lambda: progress.set(0.85))

        transfer_id = send_transfer(
            sender, receiver, case_id,
            file_url, tx_hash, block_number
        )
        if not transfer_id:
            _ui(lambda: _fail(
                f"Could not push transfer to '{receiver}'.\n"
                "Make sure they have logged in at least once."
            ))
            return

        _ui(lambda: progress.set(1.0))
        _ui(lambda: _success(receiver, transfer_id, tx_hash, block_number, n))

    def _fail(msg):
        status_lbl.configure(text=f"❌  {msg}", text_color=C["red"])
        confirm_btn.configure(state="normal", text="📤  Send Case",
                              fg_color="#1a3a1a", hover_color="#2a5a2a")
        progress.pack_forget()

    def _success(receiver, transfer_id, tx_hash, block_number, n_files):
        for w in popup.winfo_children():
            try: w.destroy()
            except: pass
        sf = ctk.CTkFrame(popup, fg_color=C["bg"])
        sf.pack(fill="both", expand=True)
        ctk.CTkLabel(sf, text="✅", font=("Arial", 48)).pack(pady=(30, 6))
        ctk.CTkLabel(sf, text="Case Sent Successfully!", font=("Arial", 16, "bold"),
                     text_color=C["green"]).pack()
        ctk.CTkLabel(sf, text=f"To: {receiver}", font=("Arial", 13),
                     text_color=C["accent2"]).pack(pady=4)

        # Info card
        ic = ctk.CTkFrame(sf, fg_color=C["card"], corner_radius=8,
                          border_width=1, border_color=C["border"])
        ic.pack(fill="x", padx=30, pady=12)

        def _irow(icon, label, val, vc=None):
            r = ctk.CTkFrame(ic, fg_color="transparent"); r.pack(fill="x", padx=12, pady=3)
            ctk.CTkLabel(r, text=f"{icon}  {label}:", font=("Arial", 10),
                         text_color=C["muted"], width=110, anchor="w").pack(side="left")
            ctk.CTkLabel(r, text=str(val), font=("Arial", 10, "bold"),
                         text_color=vc or C["text"], wraplength=280).pack(side="left", padx=4)

        _irow("🆔", "Transfer ID",   transfer_id)
        _irow("📋", "Files hashed",  f"{n_files} file(s) individually + zip")
        if tx_hash and tx_hash != "NO_CHAIN":
            _irow("🔗", "Blockchain tx",  tx_hash[:20] + "…", C["cyan"])
            _irow("⛏️", "Mined in block", block_number, C["muted2"])
            # Etherscan link label
            url = get_explorer_url(tx_hash)
            ctk.CTkLabel(ic, text=f"  🌐  {url}", font=("Arial", 8),
                         text_color=C["accent"], wraplength=420,
                         cursor="hand2").pack(anchor="w", padx=12, pady=(0, 8))
        else:
            _irow("⚠️", "Blockchain", "Skipped — hashes stored in MongoDB only",
                  C["orange"])

        ctk.CTkLabel(sf,
            text="Receiver will verify both levels against the blockchain record.",
            font=("Arial", 10), text_color=C["muted2"]).pack(pady=(4, 12))
        ctk.CTkButton(sf, text="Close", width=120, fg_color=C["card"],
                      hover_color=C["border"], command=popup.destroy).pack()

    load_users()


# ═══════════════════════════════════════════════════════════════════════════════
#  INBOX POPUP
# ═══════════════════════════════════════════════════════════════════════════════

def open_inbox_popup(dashboard, logged_in_user, vault_dir, blockchain, C, on_refresh=None):
    username = logged_in_user.get("username", "unknown")

    popup = ctk.CTkToplevel(dashboard)
    popup.title("📥  Inbox")
    popup.resizable(True, True)
    popup.grab_set()
    center_popup(popup, 620, 680)
    popup.minsize(540, 520)
    popup.configure(fg_color=C["bg"])

    hdr = ctk.CTkFrame(popup, fg_color=C["panel"], corner_radius=0, height=58)
    hdr.pack(fill="x"); hdr.pack_propagate(False)
    ctk.CTkLabel(hdr, text="📥  Transfer Inbox", font=("Arial", 15, "bold"),
                 text_color=C["accent2"]).pack(side="left", padx=16, pady=16)
    ctk.CTkLabel(hdr, text=f"@{username}", font=("Arial", 11),
                 text_color=C["muted"]).pack(side="right", padx=16)

    tab_bar = ctk.CTkFrame(popup, fg_color=C["panel"], corner_radius=0, height=40)
    tab_bar.pack(fill="x"); tab_bar.pack_propagate(False)

    content_area = ctk.CTkFrame(popup, fg_color=C["bg"], corner_radius=0)
    content_area.pack(fill="both", expand=True)

    ctk.CTkButton(popup, text="Close", width=120, height=30,
                  fg_color=C["card"], hover_color=C["border"],
                  command=popup.destroy).pack(pady=(4, 12), side="bottom")

    def show_tab(tab):
        # Cancel all refresh jobs when switching tabs
        for job in [sent_refresh_job, received_refresh_job]:
            if job["id"]:
                try: popup.after_cancel(job["id"])
                except: pass
                job["id"] = None

        for w in content_area.winfo_children():
            try: w.destroy()
            except: pass
        received_btn.configure(
            fg_color=C["accent"] if tab == "received" else "transparent",
            text_color="white"   if tab == "received" else C["muted2"])
        sent_btn.configure(
            fg_color=C["accent"] if tab == "sent" else "transparent",
            text_color="white"   if tab == "sent"   else C["muted2"])
        if tab == "received": _build_received_tab()
        else:                 _build_sent_tab()

    received_btn = ctk.CTkButton(
        tab_bar, text="📥  Received", width=140, height=32,
        font=("Arial", 11, "bold"), fg_color=C["accent"],
        hover_color="#2563eb", text_color="white", corner_radius=0,
        command=lambda: show_tab("received"))
    received_btn.pack(side="left", padx=(8, 2), pady=4)

    sent_btn = ctk.CTkButton(
        tab_bar, text="📤  Sent", width=120, height=32,
        font=("Arial", 11), fg_color="transparent",
        hover_color=C["card2"], text_color=C["muted2"], corner_radius=0,
        command=lambda: show_tab("sent"))
    sent_btn.pack(side="left", padx=2, pady=4)

    # ═══════════════════════════════════════════════════════════════════════════
    #  RECEIVED TAB
    # ═══════════════════════════════════════════════════════════════════════════

    received_refresh_job  = {"id": None}
    received_badge_widgets = {}   # transfer_id → status label widget

    def _build_received_tab():
        if received_refresh_job["id"]:
            try: popup.after_cancel(received_refresh_job["id"])
            except: pass
            received_refresh_job["id"] = None
        received_badge_widgets.clear()

        scroll = ctk.CTkScrollableFrame(content_area, fg_color=C["bg"], corner_radius=0)
        scroll.pack(fill="both", expand=True, padx=14, pady=10)
        ctk.CTkLabel(scroll, text="⏳  Checking inbox…",
                     font=("Arial", 12), text_color=C["muted"]).pack(pady=20)

        def _initial():
            _load_received(scroll)
            _start_received_poll()
        popup.after(10, _initial)

    def _start_received_poll():
        """Poll MongoDB in background — update status labels in-place, no rebuild."""
        def _poll_bg():
            try:
                transfers = get_pending_transfers(username)
            except:
                transfers = []
            status_map = {t["transfer_id"]: t.get("status", "pending") for t in transfers}
            popup.after(0, lambda: _update_received_badges(status_map))
            try:
                if popup.winfo_exists():
                    received_refresh_job["id"] = popup.after(4000, lambda: threading.Thread(target=_poll_bg, daemon=True).start())
            except: pass

        received_refresh_job["id"] = popup.after(4000, lambda: threading.Thread(target=_poll_bg, daemon=True).start())

    def _update_received_badges(status_map):
        STATUS_LABELS = {
            "pending":   (C["orange"], "⏳  Pending — not yet accepted"),
            "hash_sent": (C["cyan"],   "✅  Verified — awaiting sender confirmation"),
            "confirmed": (C["green"],  "✅  Fully Verified — Blockchain confirmed"),
            "tampered":  (C["red"],    "⚠️  TAMPERED — detected by blockchain"),
        }
        for tid, status in status_map.items():
            if tid in received_badge_widgets:
                lbl = received_badge_widgets[tid]
                try:
                    if lbl.winfo_exists():
                        color, text = STATUS_LABELS.get(status, (C["muted2"], status.upper()))
                        lbl.configure(text=text, text_color=color)
                except: pass

    def _load_received(scroll):
        for w in scroll.winfo_children(): w.destroy()
        try:    transfers = get_pending_transfers(username)
        except: transfers = []

        if not transfers:
            ctk.CTkLabel(scroll, text="📭", font=("Arial", 48)).pack(pady=(30, 8))
            ctk.CTkLabel(scroll, text="No pending transfers.",
                         font=("Arial", 12), text_color=C["muted"]).pack()
            return

        pending_n = sum(1 for t in transfers if t.get("status") == "pending")
        ctk.CTkLabel(scroll, text=f"{len(transfers)} transfer(s)  ({pending_n} pending)",
                     font=("Arial", 10), text_color=C["muted"]).pack(anchor="w", pady=(0, 8))
        for t in transfers:
            _make_received_card(scroll, t)

    def _make_received_card(parent, t):
        card = ctk.CTkFrame(parent, fg_color=C["card"], corner_radius=10,
                            border_width=1, border_color=C["border"])
        card.pack(fill="x", pady=6)

        top = ctk.CTkFrame(card, fg_color=C["card2"], corner_radius=0)
        top.pack(fill="x")
        ctk.CTkLabel(top, text=f"📁  {t['case_id']}", font=("Arial", 12, "bold"),
                     text_color=C["accent2"]).pack(side="left", padx=12, pady=10)
        ctk.CTkLabel(top, text=t.get("sent_at", ""), font=("Arial", 9),
                     text_color=C["muted"]).pack(side="right", padx=12)

        body = ctk.CTkFrame(card, fg_color="transparent")
        body.pack(fill="x", padx=12, pady=8)

        def _row(icon, label, val, vc=None):
            r = ctk.CTkFrame(body, fg_color="transparent"); r.pack(fill="x", pady=1)
            ctk.CTkLabel(r, text=f"{icon}  {label}:", font=("Arial", 10),
                         text_color=C["muted"], width=110, anchor="w").pack(side="left")
            ctk.CTkLabel(r, text=str(val), font=("Arial", 10, "bold"),
                         text_color=vc or C["text"], wraplength=380).pack(side="left", padx=4)

        tx  = t.get("tx_hash", "")
        blk = t.get("block_number", "")
        on_chain = tx and tx != "NO_CHAIN"

        _row("👤", "From",         t.get("sender", "?"))
        _row("🆔", "Transfer ID",  t.get("transfer_id", "?"))
        if on_chain:
            _row("🔗", "Blockchain tx", tx[:20] + "…", C["cyan"])
            _row("⛏️", "Block",         blk, C["muted2"])
        else:
            _row("⚠️", "Blockchain",    "No chain record — MongoDB only", C["orange"])

        # Etherscan link
        if on_chain:
            url = get_explorer_url(tx)
            ctk.CTkLabel(body, text=f"🌐  {url}", font=("Arial", 8),
                         text_color=C["accent"], wraplength=480,
                         cursor="hand2").pack(anchor="w", pady=(0, 4))

        action_row = ctk.CTkFrame(card, fg_color="transparent")
        action_row.pack(fill="x", padx=12, pady=(4, 10))
        acc_status = ctk.CTkLabel(action_row, text="", font=("Arial", 10),
                                   text_color=C["muted2"], wraplength=560, justify="left")
        acc_status.pack(anchor="w")

        lbl = "✔  Accept & Verify (chain + 2 levels)" if on_chain \
              else "✔  Accept & Verify (MongoDB only)"
        status = t.get("status", "pending")
        if status == "pending":
            ctk.CTkButton(
                action_row, text=lbl, width=260, height=32,
                font=("Arial", 11, "bold"), fg_color="#1a3a1a", hover_color="#2a5a2a",
                command=lambda _t=t, _s=acc_status: _accept(card, _t, _s)
            ).pack(anchor="w", pady=(6, 0))
        else:
            status_colors = {
                "hash_sent": C["cyan"],
                "confirmed": C["green"],
                "tampered":  C["red"],
            }
            status_texts = {
                "hash_sent": "✅  Verified — awaiting sender confirmation",
                "confirmed": "✅  Fully Verified — Both levels passed · Blockchain confirmed",
                "tampered":  "⚠️  TAMPERED — detected by blockchain",
            }
            st_lbl = ctk.CTkLabel(
                action_row,
                text=status_texts.get(status, status.upper()),
                font=("Arial", 11, "bold"),
                text_color=status_colors.get(status, C["muted2"])
            )
            st_lbl.pack(anchor="w", pady=(6, 0))
            # Register for in-place updates
            received_badge_widgets[t.get("transfer_id", "")] = st_lbl

    def _accept(card, t, status_lbl):
        transfer_id = t["transfer_id"]
        file_url    = t["file_url"]
        tx_hash     = t.get("tx_hash", "NO_CHAIN")
        sender      = t["sender"]
        new_case_id = f"{t['case_id']}_from_{sender}"

        for w in card.winfo_children():
            try:
                for b in w.winfo_children():
                    if isinstance(b, ctk.CTkButton): b.configure(state="disabled")
            except Exception: pass

        status_lbl.configure(text="⏳  Reading blockchain record…", text_color=C["muted2"])
        popup.update_idletasks()

        def _do():
            def _prog(done, total):
                pct = int(done / total * 100) if total else 0
                popup.after(0, lambda: status_lbl.configure(
                    text=f"⏳  Downloading… {pct}%"))

            zip_ok, file_results, computed_zip_hash, message = download_and_verify(
                file_url, tx_hash,
                vault_dir, new_case_id, blockchain, _prog
            )

            try:
                mark_transfer_accepted(username, transfer_id,
                                       computed_zip_hash, file_results)
            except Exception:
                pass

            popup.after(0, lambda: _show_result(
                zip_ok, file_results, message, new_case_id, sender, tx_hash))

        threading.Thread(target=_do, daemon=True).start()

    def _show_result(zip_ok, file_results, message, new_case_id, sender, tx_hash):
        on_chain  = tx_hash and tx_hash != "NO_CHAIN"
        has_files     = bool(file_results)
        real_results  = {k: v for k, v in file_results.items() if k != "__zip__"}
        files_ok      = bool(real_results) and all(s == "ok" for s in real_results.values())
        all_ok        = zip_ok and files_ok

        res = ctk.CTkToplevel(popup)
        res.title("Verification Result")
        res.resizable(True, True)
        res.grab_set()
        center_popup(res, 560, 580)
        res.configure(fg_color=C["bg"])

        # Header
        hdr_color = C["green"] if all_ok else C["red"] if not zip_ok else C["orange"]
        hdr_text  = "✅  Fully Verified — Chain + Files" if all_ok and on_chain else \
                    "✅  Verified — All Files OK" if all_ok else \
                    "❌  Failed — Zip Corrupted/Tampered" if not zip_ok else \
                    "⚠️  Partial — Some Files Have Issues"
        hdr = ctk.CTkFrame(res, fg_color=C["panel"], corner_radius=0, height=56)
        hdr.pack(fill="x"); hdr.pack_propagate(False)
        ctk.CTkLabel(hdr, text=hdr_text, font=("Arial", 13, "bold"),
                     text_color=hdr_color).pack(side="left", padx=16, pady=16)

        scroll = ctk.CTkScrollableFrame(res, fg_color=C["bg"], corner_radius=0)
        scroll.pack(fill="both", expand=True, padx=16, pady=12)

        # ── Blockchain source badge ───────────────────────────────────────────
        src_f = ctk.CTkFrame(scroll,
                             fg_color="#0d1a2a" if on_chain else "#2a1a0d",
                             corner_radius=8, border_width=1,
                             border_color=C["cyan"] if on_chain else C["orange"])
        src_f.pack(fill="x", pady=(0, 8))
        src_text = "🔗  Hashes read from Sepolia testnet (immutable, public)" \
                   if on_chain else \
                   "⚠️  Hashes read from MongoDB (no blockchain record for this transfer)"
        ctk.CTkLabel(src_f, text=src_text, font=("Arial", 10, "bold"),
                     text_color=C["cyan"] if on_chain else C["orange"]).pack(
                     anchor="w", padx=12, pady=10)
        if on_chain:
            url = get_explorer_url(tx_hash)
            ctk.CTkLabel(src_f, text=f"  🌐  {url}", font=("Arial", 8),
                         text_color=C["accent"], wraplength=500,
                         cursor="hand2").pack(anchor="w", padx=12, pady=(0, 8))

        # ── Level 1 ───────────────────────────────────────────────────────────
        l1 = ctk.CTkFrame(scroll, fg_color=C["card"], corner_radius=8,
                          border_width=1, border_color=C["border"])
        l1.pack(fill="x", pady=(0, 8))
        ctk.CTkFrame(l1, fg_color=C["card2"], corner_radius=0, height=34).pack(fill="x")
        ctk.CTkLabel(l1.winfo_children()[-1],
                     text="Level 1 — Zip Integrity  (vs blockchain hash)" if on_chain
                          else "Level 1 — Zip Integrity  (vs MongoDB hash)",
                     font=("Arial", 11, "bold"), text_color=C["muted2"]).pack(
                     side="left", padx=12, pady=7)
        l1_txt = "✅  PASSED — zip matches blockchain record" if zip_ok \
                 else "❌  FAILED — zip was corrupted or tampered in transit"
        ctk.CTkLabel(l1, text=l1_txt, font=("Arial", 11),
                     text_color=C["green"] if zip_ok else C["red"]).pack(
                     anchor="w", padx=12, pady=8)

        # ── Level 2 ───────────────────────────────────────────────────────────
        l2 = ctk.CTkFrame(scroll, fg_color=C["card"], corner_radius=8,
                          border_width=1, border_color=C["border"])
        l2.pack(fill="x", pady=(0, 8))
        ctk.CTkFrame(l2, fg_color=C["card2"], corner_radius=0, height=34).pack(fill="x")
        ctk.CTkLabel(l2.winfo_children()[-1],
                     text="Level 2 — Per-File Integrity  (vs blockchain manifest)" if on_chain
                          else "Level 2 — Per-File Integrity  (vs MongoDB manifest)",
                     font=("Arial", 11, "bold"), text_color=C["muted2"]).pack(
                     side="left", padx=12, pady=7)

        if not zip_ok:
            ctk.CTkLabel(l2, text="⏭  Skipped — zip failed Level 1.",
                         font=("Arial", 11), text_color=C["muted"]).pack(
                         anchor="w", padx=12, pady=8)
        elif not file_results:
            ctk.CTkLabel(l2, text="⚠️  No manifest available.",
                         font=("Arial", 11), text_color=C["orange"]).pack(
                         anchor="w", padx=12, pady=8)
        else:
            real_fr = {k: v for k, v in file_results.items() if k != "__zip__"}
            ok_n  = sum(1 for s in real_fr.values() if s == "ok")
            bad_n = len(real_fr) - ok_n
            ctk.CTkLabel(l2,
                text=f"{ok_n}/{len(real_fr)} files passed",
                font=("Arial", 11),
                text_color=C["green"] if bad_n == 0 else C["orange"]).pack(
                anchor="w", padx=12, pady=(8, 4))

            STATUS_ICON = {
                "ok":         ("✅", C["green"]),
                "corrupted":  ("❌", C["red"]),
                "missing":    ("🔍", C["orange"]),
                "unexpected": ("⚠️", C["cyan"]),
            }
            for fname, status in sorted(file_results.items()):
                if fname == "__zip__": continue  # internal sentinel, skip display
                icon, color = STATUS_ICON.get(status, ("❓", C["muted2"]))
                row = ctk.CTkFrame(l2, fg_color="transparent")
                row.pack(fill="x", padx=12, pady=2)
                ctk.CTkLabel(row, text=icon, font=("Arial", 12), width=24).pack(side="left")
                ctk.CTkLabel(row, text=fname, font=("Arial", 10),
                             text_color=C["text"]).pack(side="left", padx=6)
                ctk.CTkLabel(row, text=status.upper(), font=("Arial", 9, "bold"),
                             text_color=color).pack(side="right", padx=8)
            ctk.CTkFrame(l2, fg_color="transparent", height=4).pack()

        # ── Case info ─────────────────────────────────────────────────────────
        if zip_ok:
            inf = ctk.CTkFrame(scroll, fg_color="#0d1a2a", corner_radius=8,
                               border_width=1, border_color=C["border"])
            inf.pack(fill="x", pady=(0, 8))
            ctk.CTkLabel(inf,
                text=f"Imported as: {new_case_id}\nReceived from: {sender}",
                font=("Arial", 10), text_color=C["muted2"], justify="left").pack(
                anchor="w", padx=12, pady=10)

        ctk.CTkButton(res, text="Close", width=120, height=32,
                      fg_color=C["card"], hover_color=C["border"],
                      command=lambda: (res.destroy(), show_tab("received"),
                                       (on_refresh() if on_refresh else None))
                      ).pack(pady=(0, 12))

    # ═══════════════════════════════════════════════════════════════════════════
    #  SENT TAB
    # ═══════════════════════════════════════════════════════════════════════════

    sent_refresh_job = {"id": None}   # holds the after() job id so we can cancel

    # Holds tkinter label widgets keyed by transfer_id so we can update in-place
    sent_badge_widgets = {}

    def _build_sent_tab():
        if sent_refresh_job["id"]:
            try: popup.after_cancel(sent_refresh_job["id"])
            except: pass
            sent_refresh_job["id"] = None
        sent_badge_widgets.clear()

        scroll = ctk.CTkScrollableFrame(content_area, fg_color=C["bg"], corner_radius=0)
        scroll.pack(fill="both", expand=True, padx=14, pady=10)
        ctk.CTkLabel(scroll, text="⏳  Loading…",
                     font=("Arial", 12), text_color=C["muted"]).pack(pady=20)

        def _initial_load():
            _load_sent(scroll)
            _start_sent_poll()
        popup.after(10, _initial_load)

    def _finalize_if_needed(transfers):
        """Run finalization in background thread — no UI work here."""
        for t in transfers:
            status = t.get("status")
            if status in ("confirmed", "tampered"): continue
            if status != "hash_sent": continue
            file_results = t.get("file_results") or {}
            if not file_results: continue
            if "__zip__" in file_results:
                final = "tampered"
            else:
                all_ok = all(s == "ok" for s in file_results.values())
                final  = "confirmed" if all_ok else "tampered"
            try:
                finalize_transfer(t["receiver"], t["transfer_id"], final)
                t["status"] = final
            except Exception:
                pass

    def _start_sent_poll():
        """Poll MongoDB every 4s in background — only update badges in-place, no rebuild."""
        def _poll_bg():
            try:
                transfers = get_sent_transfers(username)
            except:
                transfers = []
            # Finalize any hash_sent transfers
            _finalize_if_needed(transfers)
            # Build a map of current statuses
            status_map = {t["transfer_id"]: t.get("status", "pending") for t in transfers}
            # Update badges on UI thread
            popup.after(0, lambda: _update_badges(status_map))
            # Schedule next poll
            try:
                if popup.winfo_exists():
                    sent_refresh_job["id"] = popup.after(4000, lambda: threading.Thread(target=_poll_bg, daemon=True).start())
            except: pass

        sent_refresh_job["id"] = popup.after(4000, lambda: threading.Thread(target=_poll_bg, daemon=True).start())

    def _update_badges(status_map):
        """Update only the status badge labels in-place — no flicker, no rebuild."""
        STATUS_MAP_LABELS = {
            "pending":   (C["orange"], "⏳  Waiting for receiver to accept"),
            "hash_sent": (C["cyan"],   "🔄  Receiver verified — confirming…"),
            "confirmed": (C["green"],  "✅  Fully Verified — Both levels passed · Blockchain confirmed"),
            "tampered":  (C["red"],    "⚠️  TAMPERED — File altered in transit"),
        }
        for tid, status in status_map.items():
            if tid in sent_badge_widgets:
                lbl = sent_badge_widgets[tid]
                try:
                    if lbl.winfo_exists():
                        color, text = STATUS_MAP_LABELS.get(status, (C["muted2"], status.upper()))
                        lbl.configure(text=text, text_color=color)
                except: pass

    def _load_sent(scroll):
        for w in scroll.winfo_children(): w.destroy()
        sent_badge_widgets.clear()
        try:    transfers = get_sent_transfers(username)
        except: transfers = []

        # Finalize any pending hash_sent transfers immediately
        _finalize_if_needed(transfers)

        if not transfers:
            ctk.CTkLabel(scroll, text="📭", font=("Arial", 48)).pack(pady=(30, 8))
            ctk.CTkLabel(scroll, text="No sent transfers yet.",
                         font=("Arial", 12), text_color=C["muted"]).pack()
            return

        ctk.CTkLabel(scroll, text=f"{len(transfers)} transfer(s)",
                     font=("Arial", 10), text_color=C["muted"]).pack(anchor="w", pady=(0, 8))

        STATUS_MAP = {
            "pending":   (C["orange"], "⏳  Waiting for receiver to accept"),
            "hash_sent": (C["cyan"],   "🔄  Receiver verified — confirming…"),
            "confirmed": (C["green"],  "✅  Fully Verified — Both levels passed · Blockchain confirmed"),
            "tampered":  (C["red"],    "⚠️  Hash mismatch — file altered in transit"),
        }

        for t in sorted(transfers, key=lambda x: x.get("sent_at", ""), reverse=True):
            status            = t.get("status", "pending")
            st_color, st_text = STATUS_MAP.get(status, (C["muted2"], status.upper()))
            on_chain          = t.get("tx_hash") and t.get("tx_hash") != "NO_CHAIN"

            card = ctk.CTkFrame(scroll, fg_color=C["card"], corner_radius=10,
                                border_width=1, border_color=C["border"])
            card.pack(fill="x", pady=6)

            top = ctk.CTkFrame(card, fg_color=C["card2"], corner_radius=0)
            top.pack(fill="x")
            ctk.CTkLabel(top, text=f"📁  {t.get('case_id','?')}",
                         font=("Arial", 12, "bold"), text_color=C["accent2"]).pack(
                         side="left", padx=12, pady=10)
            ctk.CTkLabel(top, text=t.get("sent_at", ""), font=("Arial", 9),
                         text_color=C["muted"]).pack(side="right", padx=12)

            body = ctk.CTkFrame(card, fg_color="transparent")
            body.pack(fill="x", padx=12, pady=8)

            def _row(icon, label, val, vc=None, _body=body):
                r = ctk.CTkFrame(_body, fg_color="transparent"); r.pack(fill="x", pady=1)
                ctk.CTkLabel(r, text=f"{icon}  {label}:", font=("Arial", 10),
                             text_color=C["muted"], width=110, anchor="w").pack(side="left")
                ctk.CTkLabel(r, text=str(val), font=("Arial", 10, "bold"),
                             text_color=vc or C["text"], wraplength=350).pack(side="left", padx=4)

            _row("👤", "To",           t.get("receiver", "?"))
            _row("🆔", "Transfer ID",  t.get("transfer_id", "?"))
            if on_chain:
                tx = t.get("tx_hash", "")
                _row("🔗", "Blockchain tx",  tx[:20] + "…", C["cyan"])
                _row("⛏️", "Block",           t.get("block_number", ""), C["muted2"])
                url = get_explorer_url(tx)
                ctk.CTkLabel(body, text=f"🌐  {url}", font=("Arial", 8),
                             text_color=C["accent"], wraplength=480).pack(anchor="w", pady=(0, 2))
            else:
                _row("⚠️", "Blockchain", "No chain record", C["orange"])

            # Receiver's per-file results (shown once they accept)
            file_results = t.get("file_results")
            if file_results and status in ("confirmed", "tampered", "hash_sent"):
                rf = ctk.CTkFrame(card, fg_color="#0d1a2a", corner_radius=6,
                                  border_width=1, border_color=C["border"])
                rf.pack(fill="x", padx=12, pady=(2, 4))
                ctk.CTkLabel(rf, text="Receiver's file-level results:",
                             font=("Arial", 9), text_color=C["muted"]).pack(
                             anchor="w", padx=10, pady=(6, 2))
                SI = {"ok":("✅",C["green"]),"corrupted":("❌",C["red"]),
                      "missing":("🔍",C["orange"]),"unexpected":("⚠️",C["cyan"])}
                for fname, fstatus in sorted(file_results.items()):
                    icon, color = SI.get(fstatus, ("❓", C["muted2"]))
                    rr = ctk.CTkFrame(rf, fg_color="transparent")
                    rr.pack(fill="x", padx=10, pady=1)
                    ctk.CTkLabel(rr, text=icon, font=("Arial", 10), width=20).pack(side="left")
                    ctk.CTkLabel(rr, text=fname, font=("Arial", 9),
                                 text_color=C["text"]).pack(side="left", padx=4)
                    ctk.CTkLabel(rr, text=fstatus.upper(), font=("Arial", 8, "bold"),
                                 text_color=color).pack(side="right", padx=6)
                ctk.CTkFrame(rf, fg_color="transparent", height=4).pack()

            # Status badge
            bb = {"confirmed":"#0d2a1a","tampered":"#2a0d0d",
                  "pending":"#2a1a0d","hash_sent":"#0d1a2a"}.get(status, C["card2"])
            bd = {"confirmed":"#1e6040","tampered":"#601e1e",
                  "pending":"#604020","hash_sent":"#1e4060"}.get(status, C["border"])
            bf = ctk.CTkFrame(card, fg_color=bb, corner_radius=6,
                              border_width=1, border_color=bd)
            bf.pack(fill="x", padx=12, pady=(2, 10))
            badge_lbl = ctk.CTkLabel(bf, text=st_text, font=("Arial", 11, "bold"),
                         text_color=st_color)
            badge_lbl.pack(padx=12, pady=8)
            # Register so _update_badges can update it in-place without rebuild
            sent_badge_widgets[t.get("transfer_id", "")] = badge_lbl

    def _start_sent_refresh(scroll):
        """Start polling only if there are hash_sent transfers still waiting."""
        _schedule_sent_refresh(scroll)

    # Cancel sent refresh when popup closes
    def _on_popup_close():
        for job in [sent_refresh_job, received_refresh_job]:
            if job["id"]:
                try: popup.after_cancel(job["id"])
                except: pass
        popup.destroy()
    popup.protocol("WM_DELETE_WINDOW", _on_popup_close)

    show_tab("received")