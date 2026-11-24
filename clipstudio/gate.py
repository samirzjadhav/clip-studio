"""The licence gate: the "locked" screen shown before the real app when this copy is not activated.

It reuses the Account object (sign-in, licence key, the signed token) so there is one source of truth. The app's main()
calls `enforce(...)` before building the main window; if it returns False the app must quit.

Modes (set per app):
  * "off"     - no gate. The app always opens; Premium features are still gated inside by account.plan(). Use this for a
                free app where only Premium is paid (and while a released free app's users have not signed in yet).
  * "premium" - the app opens only with Premium or a trial. Use for a paid-only app.
  * "signed"  - the app opens only when signed in / a licence key is entered (any plan, including free). Use when you want
                every install tied to an account but keep a free tier.

`respect_billing` (default True) means the gate stays open while billing is not live yet, so a released app never locks
out its existing users the day this ships. Turn it off for a brand-new paid-only app that should lock from day one.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
                               QVBoxLayout, QWidget)

from .account import Account, AccountError, run_in_thread
from .version import PRODUCT_NAME

_ALLOWED = {"premium": ("premium", "trial"), "signed": ("premium", "trial", "free")}


def licensed(account, mode):
    """True if this copy may run under `mode`, judged only from the signed token (account.plan)."""
    if mode == "signed":
        return account.signed_in() and account.plan() in _ALLOWED["signed"]
    return account.plan() in _ALLOWED.get(mode, ())


def enforce(account, mode="off", respect_billing=True, parent=None):
    """Return True if the app may open. Shows the lock screen until the copy is activated or the user quits."""
    if mode == "off":
        return True
    if respect_billing and not account.billing_live():
        return True                     # billing not live yet: lock nobody out
    if licensed(account, mode):
        return True
    return LockScreen(account, mode, parent).run()


class LockScreen(QDialog):
    def __init__(self, account, mode, parent=None):
        super().__init__(parent)
        self.account, self.mode, self.busy = account, mode, False
        self.setWindowTitle(PRODUCT_NAME)
        self.setModal(True)
        self.setFixedWidth(460)
        self.setStyleSheet(
            "QDialog{background:#0d0b1a}"
            "QLabel{color:#eceafb}"
            "QLineEdit{background:#171433;border:1px solid #2c2850;border-radius:9px;padding:11px;color:#fff;font-size:14px}"
            "QLineEdit:focus{border:1px solid #7b61ff}"
            "QPushButton{background:#7b61ff;color:#fff;border:0;border-radius:9px;padding:11px 16px;font-size:14px;font-weight:600}"
            "QPushButton:hover{background:#8f78ff}"
            "QPushButton#ghost{background:transparent;color:#a9a3d6;font-weight:500}"
            "QPushButton#ghost:hover{color:#d7d2f5}")

        wrap = QVBoxLayout(self)
        wrap.setContentsMargins(34, 30, 34, 26)
        wrap.setSpacing(12)

        lock = QLabel("\U0001F512")        # padlock
        lock.setStyleSheet("font-size:40px")
        lock.setAlignment(Qt.AlignCenter)
        title = QLabel("%s is locked" % PRODUCT_NAME)
        title.setStyleSheet("font-size:21px;font-weight:700")
        title.setAlignment(Qt.AlignCenter)
        need = ("Sign in to unlock this copy." if mode == "signed"
                else "This copy isn't activated. Sign in or enter your licence key to unlock it.")
        sub = QLabel(need)
        sub.setWordWrap(True)
        sub.setStyleSheet("color:#a9a3d6;font-size:14px")
        sub.setAlignment(Qt.AlignCenter)
        for w in (lock, title, sub):
            wrap.addWidget(w)

        wrap.addSpacing(6)
        self.google = QPushButton("Sign in with Google")
        self.google.clicked.connect(self.sign_in)
        wrap.addWidget(self.google)

        orrow = QHBoxLayout()
        for side in (QLabel(), QLabel()):
            side.setFixedHeight(1)
            side.setStyleSheet("background:#2c2850")
            orrow.addWidget(side, 1)
        mid = QLabel("  or a licence key  ")
        mid.setStyleSheet("color:#6f6a99;font-size:12px")
        orrow.insertWidget(1, mid)
        wrap.addLayout(orrow)

        keyrow = QHBoxLayout()
        keyrow.setSpacing(8)
        self.key = QLineEdit()
        self.key.setPlaceholderText("CS-XXXX-XXXX-XXXX-XXXX")
        self.key.returnPressed.connect(self.use_key)
        self.unlock = QPushButton("Unlock")
        self.unlock.clicked.connect(self.use_key)
        keyrow.addWidget(self.key, 1)
        keyrow.addWidget(self.unlock)
        wrap.addLayout(keyrow)

        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setStyleSheet("color:#ff8f8f;font-size:13px")
        self.status.setAlignment(Qt.AlignCenter)
        wrap.addWidget(self.status)

        wrap.addSpacing(2)
        self.buy = QPushButton("Get %s" % PRODUCT_NAME)
        self.buy.setObjectName("ghost")
        self.buy.clicked.connect(self.get_premium)
        self.buy.setVisible(mode == "premium")
        quit_btn = QPushButton("Quit")
        quit_btn.setObjectName("ghost")
        quit_btn.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addWidget(self.buy)
        row.addStretch(1)
        row.addWidget(quit_btn)
        wrap.addLayout(row)

    # ---- actions (network runs off the UI thread; see account.run_in_thread)
    def _start(self, text):
        self.busy = True
        self.status.setStyleSheet("color:#a9a3d6;font-size:13px")
        self.status.setText(text)
        for w in (self.google, self.unlock, self.key):
            w.setEnabled(False)

    def _stop(self):
        self.busy = False
        for w in (self.google, self.unlock, self.key):
            w.setEnabled(True)

    def _after(self, _result, error):
        self._stop()
        if error:
            self.status.setStyleSheet("color:#ff8f8f;font-size:13px")
            self.status.setText(error)
            return
        if licensed(self.account, self.mode):
            self.accept()
        else:
            self.status.setStyleSheet("color:#ff8f8f;font-size:13px")
            self.status.setText("That account doesn't have %s yet." % PRODUCT_NAME
                                if self.mode == "premium" else "Still locked. Try a licence key.")

    def sign_in(self):
        if self.busy:
            return
        self._start("Opening Google sign-in in your browser...")
        run_in_thread(self.account.sign_in, self._after)

    def use_key(self):
        if self.busy:
            return
        key = self.key.text().strip()
        if not key:
            self.status.setText("Enter your licence key.")
            return
        self._start("Checking your licence key...")
        run_in_thread(lambda: self.account.activate(key), self._after)

    def get_premium(self):
        if self.busy:
            return
        self._start("Opening the store in your browser...")

        def work():
            if not self.account.signed_in():
                self.account.sign_in()
            import webbrowser
            webbrowser.open(self.account.buy_url("12m", "in"))
            return True
        run_in_thread(work, lambda r, e: (self._stop(), self.status.setText(e or "Opened in your browser. Finish there, then sign in.")))

    def run(self):
        """Show modally. Returns True only if the copy is now licensed."""
        self.exec()
        return licensed(self.account, self.mode)
