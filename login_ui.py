"""
login_ui.py  —  Login window for ProEvidence Vault.
Original teal dark theme. Tabs are the only way to switch between
Sign In and Create Account — no inline switch buttons inside the panels.
"""

import tkinter as tk
import customtkinter as ctk
from tkinter import messagebox

from modules.auth import (
    list_usernames,
    verify_login,
    get_account_info,
    user_exists,
    create_user,
)

# ── Palette — matched to dashboard C dict ────────────────────────────────────
BG          = "#0a0c14"   # C["bg"]
BG_CARD     = "#131829"   # C["card"]
TEAL        = "#3b82f6"   # C["accent"]
TEAL_DARK   = "#1d4ed8"
TEAL_DIM    = "#1e2540"   # C["border"]
TEAL_HOVER  = "#60a5fa"   # C["accent2"]
TEXT        = "#e2e8f0"   # C["text"]
MUTED       = "#64748b"   # C["muted"]
MUTED2      = "#94a3b8"   # C["muted2"]
INPUT_BG    = "#0f1220"   # C["panel"]
INPUT_BD    = "#1e2540"   # C["border"]
INPUT_FOCUS = "#3b82f6"   # C["accent"]
ERROR_RED   = "#ef4444"   # C["red"]
SUCCESS_GRN = "#22c55e"   # C["green"]


# ── Background painter ────────────────────────────────────────────────────────

def _draw_bg(canvas: tk.Canvas) -> None:
    canvas.delete("bg")
    w = canvas.winfo_width()
    h = canvas.winfo_height()
    if w < 2 or h < 2:
        return

    canvas.create_rectangle(0, 0, w, h, fill=BG, outline="", tags="bg")

    spacing = 36
    for i in range(-(h // spacing), (w + h) // spacing + 2):
        x0 = i * spacing
        canvas.create_line(x0, 0, x0 + h, h, fill="#0b0d16", width=1, tags="bg")

    cx = w // 2
    for i in range(32, 0, -1):
        ratio = i / 32
        rx = int(340 * ratio)
        ry = int(260 * ratio)
        val = int(0x18 * (1 - ratio))
        col = f"#{val:02x}{val + 0x10:02x}{val + 0x1A:02x}"
        canvas.create_oval(cx - rx, -100, cx + rx, -100 + ry * 2,
                           fill=col, outline="", tags="bg")

    for i in range(16, 0, -1):
        ratio = i / 16
        rx = int(w * 0.38 * ratio)
        ry = int(90 * ratio)
        val = int(0x0A * (1 - ratio))
        col = f"#{val:02x}{val + 0x07:02x}{val + 0x0B:02x}"
        canvas.create_oval(cx - rx, h - ry, cx + rx, h + ry,
                           fill=col, outline="", tags="bg")

    # ── Hero text drawn directly on canvas (no opaque frame behind it) ────────
    hero_y = int(h * 0.22)
    canvas.create_text(cx, hero_y - 16, text="ProEvidence  Vault",
                       fill=TEXT, font=("Helvetica", 28, "bold"), tags="bg")
    canvas.create_text(cx, hero_y + 20, text="Secure  ·  Signed  ·  Blockchain-Verified",
                       fill=TEAL, font=("Helvetica", 14), tags="bg")


# ── Input row ─────────────────────────────────────────────────────────────────

class _InputRow:
    def __init__(self, parent, placeholder: str, icon: str = "",
                 secret: bool = False):
        self._placeholder = placeholder
        self._secret      = secret
        self._visible     = False

        self._shell = tk.Frame(parent, bg=INPUT_BD, padx=1, pady=1)
        self._shell.pack(fill="x", pady=(4, 0))

        self._row = tk.Frame(self._shell, bg=INPUT_BG)
        self._row.pack(fill="x", expand=True)

        tk.Label(
            self._row, text=icon, bg=INPUT_BG, fg=MUTED,
            font=("Helvetica", 13), width=3, anchor="center",
        ).pack(side="left", padx=(6, 0), pady=8)

        self._entry = ctk.CTkEntry(
            self._row,
            placeholder_text="",
            fg_color=INPUT_BG,
            border_width=0,
            corner_radius=0,
            text_color=MUTED,
            font=ctk.CTkFont(size=13),
            show="",
        )
        self._entry.pack(side="left", fill="x", expand=True, pady=6, padx=(2, 4))
        self._entry.insert(0, placeholder)

        if secret:
            self._eye = tk.Label(
                self._row, text="👁", bg=INPUT_BG, fg=MUTED,
                font=("Helvetica", 13), cursor="hand2",
            )
            self._eye.pack(side="right", padx=(0, 10), pady=8)
            self._eye.bind("<Button-1>", self._toggle)

        self._entry.bind("<FocusIn>",  self._on_in)
        self._entry.bind("<FocusOut>", self._on_out)

    def _on_in(self, _=None):
        if self._entry.get() == self._placeholder:
            self._entry.delete(0, "end")
            self._entry.configure(
                text_color=TEXT,
                show="•" if (self._secret and not self._visible) else "",
            )
        self._shell.configure(bg=INPUT_FOCUS)

    def _on_out(self, _=None):
        if not self._entry.get():
            self._entry.configure(show="", text_color=MUTED)
            self._entry.insert(0, self._placeholder)
        self._shell.configure(bg=INPUT_BD)

    def _toggle(self, _=None):
        self._visible = not self._visible
        if self._entry.get() != self._placeholder:
            self._entry.configure(show="" if self._visible else "•")
        self._eye.configure(
            text="🙈" if self._visible else "👁",
            fg=TEAL if self._visible else MUTED,
        )

    def get(self) -> str:
        val = self._entry.get()
        return "" if val == self._placeholder else val

    def clear(self):
        self._entry.configure(show="", text_color=MUTED)
        self._entry.delete(0, "end")
        self._entry.insert(0, self._placeholder)
        self._shell.configure(bg=INPUT_BD)

    def bind_return(self, cb):
        self._entry.bind("<Return>", lambda _: cb())

    def focus(self):
        self._entry.focus_set()


# ── Username combo row ────────────────────────────────────────────────────────

class _ComboRow:
    def __init__(self, parent):
        self._shell = tk.Frame(parent, bg=INPUT_BD, padx=1, pady=1)
        self._shell.pack(fill="x", pady=(4, 0))

        self._row = tk.Frame(self._shell, bg=INPUT_BG)
        self._row.pack(fill="x", expand=True)

        tk.Label(
            self._row, text="✉", bg=INPUT_BG, fg=MUTED,
            font=("Helvetica", 13), width=3, anchor="center",
        ).pack(side="left", padx=(6, 0), pady=8)

        self.var = ctk.StringVar()
        self._combo = ctk.CTkComboBox(
            self._row,
            variable=self.var,
            values=[],
            font=ctk.CTkFont(size=13),
            fg_color=INPUT_BG,
            border_width=0,
            corner_radius=0,
            button_color=TEAL_DIM,
            button_hover_color=TEAL,
            dropdown_fg_color=BG_CARD,
            dropdown_hover_color=TEAL_DIM,
            text_color=TEXT,
        )
        self._combo.pack(side="left", fill="x", expand=True, pady=5, padx=(2, 4))
        self._combo.bind("<FocusIn>",  lambda _: self._shell.configure(bg=INPUT_FOCUS))
        self._combo.bind("<FocusOut>", lambda _: self._shell.configure(bg=INPUT_BD))

    def set_values(self, values):
        self._combo.configure(values=values)
        if values and not self.var.get():
            self.var.set(values[0])

    def get(self) -> str:
        return self.var.get().strip()

    def refresh(self):
        names = list_usernames()
        self.set_values(names if names else [])


# ── Main open_login() ─────────────────────────────────────────────────────────

def open_login(on_dashboard=None):
    if on_dashboard is None:
        try:
            import __main__ as _m
            on_dashboard = _m.open_dashboard
        except AttributeError:
            raise RuntimeError("Pass on_dashboard explicitly to open_login().")

    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")

    win = ctk.CTk()
    win.title("ProEvidence Vault — Login")
    win.resizable(True, True)
    win.minsize(820, 560)

    lw, lh = 960, 640
    win.update_idletasks()
    sx = (win.winfo_screenwidth()  - lw) // 2
    sy = (win.winfo_screenheight() - lh) // 2
    win.geometry(f"{lw}x{lh}+{sx}+{sy}")

    # ── background canvas ─────────────────────────────────────────────────────
    bg_canvas = tk.Canvas(win, highlightthickness=0, bd=0, bg=BG)
    bg_canvas.place(relx=0, rely=0, relwidth=1, relheight=1)

    def _redraw_bg(event=None):
        _draw_bg(bg_canvas)
        # Nav logo circle + text
        bg_canvas.delete("nav")
        bg_canvas.create_oval(22, 14, 58, 50, fill=TEAL_DARK, outline=TEAL, width=1, tags="nav")
        bg_canvas.create_text(40, 32, text="PV", fill="white",
                              font=("Helvetica", 11, "bold"), tags="nav")
        bg_canvas.create_text(78, 32, text="ProEvidence Vault", fill=MUTED2,
                              font=("Helvetica", 11), anchor="w", tags="nav")
        # Status dots — top right
        rw = bg_canvas.winfo_width()
        bg_canvas.delete("dots")
        dot_items = [(SUCCESS_GRN, "System Online"), (TEAL, "Non-Networked")]
        dx = rw - 22
        for dot_c, dot_t in reversed(dot_items):
            bg_canvas.create_text(dx, 32, text=dot_t, fill=MUTED,
                                  font=("Helvetica", 9), anchor="e", tags="dots")
            dx -= len(dot_t) * 6 + 4
            bg_canvas.create_text(dx, 33, text="⬤", fill=dot_c,
                                  font=("Helvetica", 8), anchor="e", tags="dots")
            dx -= 22

    bg_canvas.bind("<Configure>", lambda _: _redraw_bg())
    win.after(50, _redraw_bg)

    # ── card host — fixed width, centred, sits below hero ─────────────────────
    card_host = tk.Frame(win, bg=BG)
    card_host.place(relx=0.5, rely=0.61, anchor="center", width=430)

    state = {"panel": "login"}   # "login" | "register"

    # ── card (fully rounded, no external tab bar) ─────────────────────────────
    card = ctk.CTkFrame(card_host, fg_color=BG_CARD,
                        border_color=TEAL_DIM, border_width=1,
                        corner_radius=18)
    card.pack(fill="both", expand=True)

    # inner content — destroyed and rebuilt when switching panels
    inner_host = ctk.CTkFrame(card, fg_color="transparent")
    inner_host.pack(padx=34, pady=(20, 24), fill="both", expand=True)

    # ── Pill toggle — drawn on a Canvas, lives at top of inner_host ──────────
    PILL_W, PILL_H, PILL_R = 340, 38, 19
    pill_canvas = tk.Canvas(inner_host, width=PILL_W, height=PILL_H,
                            bg=BG_CARD, highlightthickness=0, bd=0)
    pill_canvas.pack(pady=(0, 14))

    PILL_TRACK  = "#080a12"   # dark trough
    PILL_ACTIVE = TEAL_DIM    # active half bg
    PILL_BORDER = TEAL_DIM

    def _draw_pill(active_side: str):
        """Redraw the pill toggle. active_side = 'login' | 'register'"""
        pill_canvas.delete("all")
        w, h, r = PILL_W, PILL_H, PILL_R

        # outer rounded rect — track
        pill_canvas.create_arc(0,      0, 2*r,   2*r,   start=90,  extent=90,  fill=PILL_TRACK, outline=PILL_BORDER, width=1)
        pill_canvas.create_arc(w-2*r,  0, w,     2*r,   start=0,   extent=90,  fill=PILL_TRACK, outline=PILL_BORDER, width=1)
        pill_canvas.create_arc(0,      h-2*r, 2*r, h,   start=180, extent=90,  fill=PILL_TRACK, outline=PILL_BORDER, width=1)
        pill_canvas.create_arc(w-2*r,  h-2*r, w,  h,    start=270, extent=90,  fill=PILL_TRACK, outline=PILL_BORDER, width=1)
        pill_canvas.create_rectangle(r, 0, w-r, h, fill=PILL_TRACK, outline="")
        pill_canvas.create_rectangle(0, r, w,   h-r, fill=PILL_TRACK, outline="")
        # cover seam lines from arcs
        pill_canvas.create_rectangle(1, r, w-1, h-r, fill=PILL_TRACK, outline="")

        # active slider — left half or right half with rounded ends
        mid = w // 2
        if active_side == "login":
            # left pill
            pill_canvas.create_arc(1,   1, 2*r-1, 2*r-1, start=90,  extent=90,  fill=PILL_ACTIVE, outline="")
            pill_canvas.create_arc(1,   h-2*r+1, 2*r-1, h-1, start=180, extent=90, fill=PILL_ACTIVE, outline="")
            pill_canvas.create_rectangle(r, 1, mid-1, h-1, fill=PILL_ACTIVE, outline="")
            pill_canvas.create_rectangle(1, r, mid-1, h-r, fill=PILL_ACTIVE, outline="")
        else:
            # right pill
            pill_canvas.create_arc(w-2*r+1, 1,   w-1, 2*r-1,  start=0,   extent=90,  fill=PILL_ACTIVE, outline="")
            pill_canvas.create_arc(w-2*r+1, h-2*r+1, w-1, h-1, start=270, extent=90, fill=PILL_ACTIVE, outline="")
            pill_canvas.create_rectangle(mid+1, 1, w-r, h-1, fill=PILL_ACTIVE, outline="")
            pill_canvas.create_rectangle(mid+1, r, w-1, h-r, fill=PILL_ACTIVE, outline="")

        # border ring
        pill_canvas.create_arc(0,      0, 2*r,   2*r,   start=90,  extent=90,  style="arc", outline=PILL_BORDER, width=1)
        pill_canvas.create_arc(w-2*r,  0, w,     2*r,   start=0,   extent=90,  style="arc", outline=PILL_BORDER, width=1)
        pill_canvas.create_arc(0,      h-2*r, 2*r, h,   start=180, extent=90,  style="arc", outline=PILL_BORDER, width=1)
        pill_canvas.create_arc(w-2*r,  h-2*r, w,  h,    start=270, extent=90,  style="arc", outline=PILL_BORDER, width=1)
        pill_canvas.create_line(r, 0,   w-r, 0,   fill=PILL_BORDER, width=1)
        pill_canvas.create_line(r, h-1, w-r, h-1, fill=PILL_BORDER, width=1)
        pill_canvas.create_line(0, r,   0,   h-r, fill=PILL_BORDER, width=1)
        pill_canvas.create_line(w-1, r, w-1, h-r, fill=PILL_BORDER, width=1)

        # divider in middle
        pill_canvas.create_line(mid, 4, mid, h-4, fill=TEAL_DIM, width=1)

        # labels
        l_col = TEXT  if active_side == "login"    else MUTED
        r_col = TEXT  if active_side == "register" else MUTED
        l_font = ("Helvetica", 11, "bold") if active_side == "login"    else ("Helvetica", 11)
        r_font = ("Helvetica", 11, "bold") if active_side == "register" else ("Helvetica", 11)
        pill_canvas.create_text(mid // 2,       h // 2, text="Sign In",        fill=l_col, font=l_font)
        pill_canvas.create_text(mid + mid // 2, h // 2, text="Create Account", fill=r_col, font=r_font)

    def _pill_click(event):
        if event.x < PILL_W // 2:
            show_login()
        else:
            show_register()

    pill_canvas.bind("<Button-1>", _pill_click)
    pill_canvas.bind("<Motion>",   lambda e: pill_canvas.configure(cursor="hand2"))

    # shared status var
    status_var = ctk.StringVar(value="")

    # ── helpers used by both panels ───────────────────────────────────────────
    def _clear():
        status_var.set("")
        # destroy everything except the pill_canvas (first child)
        children = inner_host.winfo_children()
        for w in children:
            if w is not pill_canvas:
                w.destroy()

    def _status_lbl(color=None):
        lbl = ctk.CTkLabel(inner_host, textvariable=status_var,
                           font=ctk.CTkFont(size=11),
                           text_color=color or ERROR_RED)
        lbl.pack(pady=(6, 0))
        return lbl

    # ══════════════════════════════════════════════════════════════════════════
    #  LOGIN PANEL
    # ══════════════════════════════════════════════════════════════════════════
    def show_login():
        state["panel"] = "login"
        _clear()
        _draw_pill("login")

        ctk.CTkLabel(inner_host, text="Welcome Back",
                     font=ctk.CTkFont(size=18, weight="bold"),
                     text_color=TEXT).pack()
        ctk.CTkLabel(inner_host,
                     text="Login to your account to continue",
                     font=ctk.CTkFont(size=12), text_color=MUTED).pack(pady=(2, 18))

        # username
        ctk.CTkLabel(inner_host, text="Username",
                     font=ctk.CTkFont(size=12),
                     text_color=MUTED, anchor="w").pack(fill="x")
        user_row = _ComboRow(inner_host)
        user_row.refresh()

        # password
        ctk.CTkFrame(inner_host, fg_color="transparent", height=10).pack()
        ctk.CTkLabel(inner_host, text="Password",
                     font=ctk.CTkFont(size=12),
                     text_color=MUTED, anchor="w").pack(fill="x")
        pass_row = _InputRow(inner_host, "Enter your password",
                             icon="🔒", secret=True)

        # forgot
        forgot = ctk.CTkLabel(inner_host, text="Forgot password?",
                              font=ctk.CTkFont(size=11),
                              text_color=MUTED, cursor="hand2", anchor="e")
        forgot.pack(fill="x", pady=(6, 0))
        forgot.bind("<Enter>", lambda _: forgot.configure(text_color=TEAL))
        forgot.bind("<Leave>", lambda _: forgot.configure(text_color=MUTED))

        _status_lbl()

        # login logic
        def attempt_login():
            username = user_row.get()
            password = pass_row.get()
            status_var.set("")
            if not username:
                status_var.set("⚠  Please select or enter a username.")
                return
            if not password:
                status_var.set("⚠  Please enter your password.")
                return
            login_btn.configure(text="Signing in…", state="disabled",
                                fg_color=TEAL_DIM)
            def _do():
                if verify_login(username, password):
                    info = get_account_info(username)
                    win.destroy()
                    on_dashboard(logged_in_user=info)
                else:
                    login_btn.configure(text="Login", state="normal",
                                        fg_color=TEAL)
                    status_var.set("✕  Invalid credentials. Please try again.")
            win.after(120, _do)

        login_btn = ctk.CTkButton(
            inner_host, text="Login", command=attempt_login, height=42,
            fg_color=TEAL, hover_color=TEAL_HOVER,
            text_color="#07091a", font=ctk.CTkFont(size=13, weight="bold"),
            corner_radius=10,
        )
        login_btn.pack(fill="x", pady=(14, 0))
        pass_row.bind_return(attempt_login)

        win.bind("<Return>", lambda e: attempt_login())

    # ══════════════════════════════════════════════════════════════════════════
    #  REGISTER PANEL
    # ══════════════════════════════════════════════════════════════════════════
    def show_register():
        state["panel"] = "register"
        _clear()
        _draw_pill("register")

        ctk.CTkLabel(inner_host, text="Create Account",
                     font=ctk.CTkFont(size=18, weight="bold"),
                     text_color=TEXT).pack()
        ctk.CTkLabel(inner_host,
                     text="The first account created becomes Admin",
                     font=ctk.CTkFont(size=12), text_color=MUTED).pack(pady=(2, 14))

        # username
        ctk.CTkLabel(inner_host, text="Username",
                     font=ctk.CTkFont(size=12),
                     text_color=MUTED, anchor="w").pack(fill="x")
        user_inp = _InputRow(inner_host, "Choose a username", icon="👤")

        # password
        ctk.CTkFrame(inner_host, fg_color="transparent", height=8).pack()
        ctk.CTkLabel(inner_host, text="Password",
                     font=ctk.CTkFont(size=12),
                     text_color=MUTED, anchor="w").pack(fill="x")
        pass_inp = _InputRow(inner_host, "Choose a password", icon="🔒", secret=True)

        # confirm
        ctk.CTkFrame(inner_host, fg_color="transparent", height=8).pack()
        ctk.CTkLabel(inner_host, text="Confirm Password",
                     font=ctk.CTkFont(size=12),
                     text_color=MUTED, anchor="w").pack(fill="x")
        pass2_inp = _InputRow(inner_host, "Confirm your password", icon="🔒", secret=True)

        _status_lbl()

        def do_register():
            u  = user_inp.get().strip()
            p  = pass_inp.get()
            p2 = pass2_inp.get()
            status_var.set("")

            if not u or not p or not p2:
                status_var.set("⚠  Please fill in all fields.")
                return
            if p != p2:
                status_var.set("⚠  Passwords do not match.")
                pass2_inp.clear()
                return
            if user_exists(u):
                status_var.set(f"⚠  '{u}' is already taken.")
                return
            try:
                recovery = create_user(u, p)
            except ValueError as ex:
                status_var.set(f"⚠  {ex}")
                return

            # ── success: show recovery key inline ─────────────────────────
            _clear()
            _draw_pill("register")

            ctk.CTkLabel(inner_host, text="✅  Account Created!",
                         font=ctk.CTkFont(size=17, weight="bold"),
                         text_color=SUCCESS_GRN).pack(pady=(0, 6))
            ctk.CTkLabel(inner_host,
                         text="Save your Recovery Key somewhere safe.\nYou cannot recover your account without it.",
                         font=ctk.CTkFont(size=11), text_color=MUTED,
                         justify="left").pack(anchor="w", pady=(0, 8))

            key_box = ctk.CTkTextbox(
                inner_host, height=64,
                font=ctk.CTkFont(family="Courier", size=11),
                fg_color=INPUT_BG, border_color=TEAL_DIM, border_width=1,
                corner_radius=8, text_color=TEAL,
            )
            key_box.pack(fill="x", pady=(0, 8))
            key_box.insert("0.0", recovery)
            key_box.configure(state="disabled")

            def _copy():
                win.clipboard_clear()
                win.clipboard_append(recovery)
                copy_btn.configure(text="✔  Copied!", fg_color=TEAL_DIM)
                win.after(2000, lambda: copy_btn.configure(
                    text="📋  Copy Recovery Key", fg_color="transparent"))

            copy_btn = ctk.CTkButton(
                inner_host, text="📋  Copy Recovery Key",
                command=_copy, height=36, corner_radius=10,
                fg_color="transparent", hover_color=TEAL_DIM,
                text_color=TEAL, border_width=1, border_color=TEAL_DIM,
                font=ctk.CTkFont(size=12),
            )
            copy_btn.pack(fill="x", pady=(0, 6))

            ctk.CTkButton(
                inner_host, text="Go to Login →",
                command=show_login, height=42, corner_radius=10,
                fg_color=TEAL, hover_color=TEAL_HOVER,
                text_color="#07091a", font=ctk.CTkFont(size=13, weight="bold"),
            ).pack(fill="x")

        reg_btn = ctk.CTkButton(
            inner_host, text="Create Account", command=do_register, height=42,
            fg_color=TEAL, hover_color=TEAL_HOVER,
            text_color="#07091a", font=ctk.CTkFont(size=13, weight="bold"),
            corner_radius=10,
        )
        reg_btn.pack(fill="x", pady=(12, 0))
        pass2_inp.bind_return(do_register)

        win.bind("<Return>", lambda e: do_register())

    # ── footer ────────────────────────────────────────────────────────────────
    tk.Label(win, text="© 2025 ProEvidence Vault. All rights reserved.",
             bg=BG, fg=MUTED,
             font=("Helvetica", 9)).place(relx=0.5, rely=0.97, anchor="center")

    # ── boot ──────────────────────────────────────────────────────────────────
    show_login()
    win.mainloop()


# ── standalone test ───────────────────────────────────────────────────────────
if __name__ == "__main__":
    def _mock(logged_in_user=None):
        import tkinter.messagebox as mb
        mb.showinfo("Success", f"Logged in as: {logged_in_user}")

    open_login(on_dashboard=_mock)