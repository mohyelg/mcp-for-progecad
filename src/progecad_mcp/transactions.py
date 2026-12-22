"""Transactions with rollback, built only from documented object-model calls.

progeCAD's API offers Document.StartUndoMark/EndUndoMark but no way to
*trigger* an undo except typing the localized U/UNDO command, which this
server never does. So rollback is implemented with a journal:

* entities created inside the transaction are deleted on rollback;
* before the first change to an existing entity, a hidden shadow copy is made
  (``Entity.Copy()`` + ``Visible = False``); rollback deletes the changed
  entity and unhides the shadow, commit deletes the shadow;
* entities deleted inside the transaction are only hidden until commit;
* layers, blocks and layouts created inside it are removed on rollback.

The whole transaction is also wrapped in one StartUndoMark/EndUndoMark pair,
so a user can undo it with a single U in progeCAD after a commit.

Limits (reported by ``transaction_status``): a rolled-back modified entity
comes back with a NEW handle (the shadow's); property changes of layers and
layouts, the current layer/layout, and attribute values written into a block
reference are restored only through that reference's shadow copy. Save,
close, open, reopen and export are refused while a transaction is open,
because the hidden shadows would be written to disk.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from .common import Binding
from .errors import CadError


class TransactionOps:
    def tx_describe(self) -> dict | None:
        tx = self.tx
        if tx is None:
            return None
        return {"id": tx["id"], "document_id": tx["document_id"], "label": tx["label"],
                "created": len(tx["created"]), "modified": len(tx["shadows"]), "deleted": len(tx["deleted"]),
                "layers_created": list(tx["layers_created"]), "blocks_created": list(tx["blocks_created"]),
                "layouts_created": list(tx["layouts_created"]), "age_s": round(time.time() - tx["started"], 1)}

    def _tx_hidden(self) -> set[str]:
        tx = self.tx
        if tx is None:
            return set()
        return set(tx["shadows"].values()) | set(tx["deleted"])

    def transaction_begin(self, label: str = "") -> dict:
        if self.tx is not None:
            raise CadError("transaction_open", transaction=self.tx["id"])

        def run() -> dict:
            b = self._require_binding(write=True)
            try:
                b.doc.StartUndoMark()
                undo = True
            except Exception:
                undo = False
            self.tx = {"id": uuid.uuid4().hex[:10], "document_id": b.doc_id, "label": str(label)[:100], "started": time.time(),
                       "created": [], "shadows": {}, "deleted": [], "layers_created": [], "blocks_created": [],
                       "layouts_created": [], "undo_mark": undo}
            return {"transaction": self.tx_describe(), "undo_mark": undo}

        return self.call(run, "transaction_begin")

    def _tx_require(self) -> tuple[dict, Binding]:
        tx = self.tx
        if tx is None:
            raise CadError("invalid_argument", "no transaction is open")
        b = self._require_binding(write=True)
        if b.doc_id != tx["document_id"]:
            raise CadError("transaction_open", "the transaction belongs to another drawing; drawing_bind it first",
                           transaction_document=tx["document_id"])
        return tx, b

    def _try_delete_handle(self, b: Binding, h: str) -> bool:
        try:
            obj = b.doc.HandleToObject(h)
            obj.Delete()
            return True
        except Exception:
            return False

    def _end_undo(self, b: Binding, tx: dict) -> None:
        if tx.get("undo_mark"):
            try:
                b.doc.EndUndoMark()
            except Exception:
                pass

    def transaction_commit(self) -> dict:
        def run() -> dict:
            tx, b = self._tx_require()
            problems = []
            for shadow in tx["shadows"].values():
                if not self._try_delete_handle(b, shadow):
                    problems.append(shadow)
            for h in tx["deleted"]:
                if not self._try_delete_handle(b, h):
                    problems.append(h)
            self._end_undo(b, tx)
            summary = self.tx_describe()
            self.tx = None
            return {"committed": summary, "cleanup_failures": problems}

        return self.call(run, "transaction_commit")

    def transaction_rollback(self) -> dict:
        def run() -> dict:
            tx, b = self._tx_require()
            problems: list[str] = []
            for h in reversed(tx["created"]):
                if not self._try_delete_handle(b, h):
                    problems.append(h)
            restored = {}
            for orig, shadow in tx["shadows"].items():
                self._try_delete_handle(b, orig)
                try:
                    sh = b.doc.HandleToObject(shadow)
                    sh.Visible = True
                    try:
                        sh.Update()
                    except Exception:
                        pass
                    restored[orig] = shadow
                except Exception:
                    problems.append(shadow)
            undeleted = []
            for h in tx["deleted"]:
                try:
                    e = b.doc.HandleToObject(h)
                    e.Visible = True
                    undeleted.append(h)
                except Exception:
                    problems.append(h)
            for name in tx["blocks_created"]:
                try:
                    b.doc.Blocks.Item(name).Delete()
                except Exception:
                    problems.append(f"block:{name}")
            for name in tx["layouts_created"]:
                try:
                    self._layout(b, name).Delete()
                except Exception:
                    problems.append(f"layout:{name}")
            for name in tx["layers_created"]:
                try:
                    b.doc.Layers.Item(name).Delete()
                except Exception:
                    problems.append(f"layer:{name}")
            self._end_undo(b, tx)
            summary = self.tx_describe()
            self.tx = None
            return {"rolled_back": summary, "restored_handles": restored, "undeleted": undeleted,
                    "note": "modified entities come back under the handles shown in restored_handles (old -> new)",
                    "cleanup_failures": problems}

        return self.call(run, "transaction_rollback")

    def transaction_status(self) -> dict:
        return {"transaction": self.tx_describe()}
