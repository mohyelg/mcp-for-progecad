"""Typed refusals and failures.

Every error the server returns carries a stable ``kind`` so a client (or a
dashboard) can branch on it without parsing prose. Messages are English with
an Italian hint (``hint_it``) because the target seat runs progeCAD ITA.
"""

from __future__ import annotations

from typing import Any

# kind -> (default English message, Italian hint)
KINDS: dict[str, tuple[str, str]] = {
    "unsupported_platform": ("progeCAD automation needs Windows with pywin32.", "Serve Windows con pywin32."),
    "cad_not_installed": ("No progeCAD (Icad.Application) COM server is registered on this PC.", "progeCAD non risulta registrato come server COM."),
    "cad_not_running": ("progeCAD is not running. Start it, or allow launch (PROGECAD_MCP_ALLOW_LAUNCH=1).", "Avviare progeCAD oppure abilitare l'avvio automatico."),
    "launch_disabled": ("Launching progeCAD is disabled (set PROGECAD_MCP_ALLOW_LAUNCH=1).", "Avvio automatico disabilitato."),
    "target_mismatch": ("The COM object is not progeCAD; refusing to bind (no AutoCAD fallback).", "L'oggetto COM non e' progeCAD: collegamento rifiutato."),
    "no_bound_document": ("No drawing is bound. Call drawing_new or drawing_open first.", "Nessun disegno collegato: usare drawing_new o drawing_open."),
    "document_gone": ("The bound drawing is no longer open in progeCAD.", "Il disegno collegato non e' piu' aperto."),
    "document_not_writable": ("The bound drawing is read-only for this server (not created or opened by it inside the work folder).", "Disegno in sola lettura per questo server."),
    "path_outside_workdir": ("Path is outside the server's work folder; personal drawings are never written.", "Percorso fuori dalla cartella di lavoro."),
    "file_exists": ("Target file exists and was not produced by this server; refusing to overwrite.", "Il file esiste gia': sovrascrittura rifiutata."),
    "file_not_found": ("File not found.", "File non trovato."),
    "invalid_argument": ("Invalid argument.", "Argomento non valido."),
    "not_found": ("Object not found in the bound drawing.", "Oggetto non trovato nel disegno."),
    "unsupported": ("This progeCAD build does not expose the required ActiveX member.", "Funzione ActiveX non disponibile in questa versione."),
    "cad_busy": ("progeCAD rejected the call (busy or a command is waiting for input). Press Esc in progeCAD and retry.", "progeCAD occupato: premere Esc e riprovare."),
    "timeout": ("progeCAD did not answer in time.", "progeCAD non ha risposto in tempo."),
    "com_error": ("progeCAD returned a COM error.", "Errore COM da progeCAD."),
    "transaction_open": ("A transaction is open; commit or roll it back first.", "Transazione aperta: confermare o annullare prima."),
    "export_failed": ("progeCAD reported success but no output file appeared.", "Nessun file prodotto dall'esportazione."),
    "verification_failed": ("Reopen verification found differences.", "La verifica dopo la riapertura ha trovato differenze."),
    "advanced_disabled": ("Advanced mode (SendCommand/LISP) is disabled by default; set PROGECAD_MCP_ADVANCED=1 to enable it.",
                          "Modalita' avanzata disabilitata: impostare PROGECAD_MCP_ADVANCED=1 per abilitare comandi e AutoLISP."),
}

RPC_E_CALL_REJECTED = -2147418111  # 0x80010001
RPC_E_SERVERCALL_RETRYLATER = -2147417846  # 0x8001010A
RPC_E_DISCONNECTED = -2147417848  # 0x80010108
RPC_E_SERVERFAULT = -2147417851   # 0x80010105 (server threw an exception / crashed)
RPC_S_SERVER_UNAVAILABLE = -2147023174  # 0x800706BA
DISP_E_MEMBERNOTFOUND = -2147352573  # 0x80020003
DISP_E_UNKNOWNNAME = -2147352570  # 0x80020006
TYPE_E_LIBNOTREGISTERED = -2147319779  # 0x8002801D (type library not registered)
MK_E_UNAVAILABLE = -2147221021  # 0x800401E3 (GetActiveObject: nothing in the ROT)
CO_E_CLASSSTRING = -2147221005  # 0x800401F3 (invalid ProgID)
CO_E_SERVER_EXEC_FAILURE = -2146959355  # 0x80080005 (LocalServer started but never registered)


class CadError(Exception):
    def __init__(self, kind: str, message: str | None = None, **details: Any) -> None:
        if kind not in KINDS:
            raise ValueError(f"unknown error kind {kind!r}")
        default, hint = KINDS[kind]
        self.kind = kind
        self.message = message or default
        self.hint_it = hint
        self.details = details
        super().__init__(f"[{kind}] {self.message}")

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"ok": False, "error": {"kind": self.kind, "message": self.message, "hint_it": self.hint_it}}
        if self.details:
            out["error"]["details"] = self.details
        return out


def _hresult(exc: BaseException) -> int | None:
    args = getattr(exc, "args", ())
    if args and isinstance(args[0], int):
        return args[0]
    return None


def from_com_error(exc: BaseException, action: str) -> CadError:
    """Map a pywintypes.com_error (or anything else) to a CadError."""
    if isinstance(exc, CadError):
        return exc
    hr = _hresult(exc)
    desc = None
    scode = None
    args = getattr(exc, "args", ())
    if len(args) >= 3 and isinstance(args[2], tuple) and len(args[2]) >= 3:
        desc = args[2][2]
        scode = args[2][5] if len(args[2]) > 5 else None
    details = {"action": action}
    if hr is not None:
        details["hresult"] = f"0x{hr & 0xFFFFFFFF:08X}"
    if scode:
        details["scode"] = f"0x{scode & 0xFFFFFFFF:08X}"
    if desc:
        details["description"] = str(desc)
    if hr in (RPC_E_CALL_REJECTED, RPC_E_SERVERCALL_RETRYLATER):
        return CadError("cad_busy", **details)
    if hr in (RPC_E_DISCONNECTED, RPC_S_SERVER_UNAVAILABLE):
        return CadError("document_gone", "progeCAD (or the bound drawing) disconnected or crashed.", progecad_disconnected=True, **details)
    if hr == TYPE_E_LIBNOTREGISTERED:
        return CadError(
            "com_error",
            f"{action} failed: progeCAD TypeLib is not registered on this PC (0x8002801D, 'Libreria non registrata'). "
            "Ask the user for permission, then run `progecad-mcp register-typelib` (current user only, no admin rights; "
            "undo with `progecad-mcp unregister-typelib`). Vendor alternative: RegCAD.exe in the progeCAD folder.",
            **details,
        )
    if hr in (DISP_E_MEMBERNOTFOUND, DISP_E_UNKNOWNNAME) or isinstance(exc, AttributeError):
        return CadError("unsupported", f"{action}: member not available ({exc})", **details)
    if hr is None:
        details["exception"] = f"{type(exc).__name__}: {exc}"
        return CadError("com_error", f"{action} failed: {exc}", **details)
    return CadError("com_error", f"{action} failed" + (f": {desc}" if desc else ""), **details)
