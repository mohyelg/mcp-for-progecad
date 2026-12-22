"""Offline tests against the MOCK object model (tests/fake_icad.py)."""

import math
from pathlib import Path

import pytest
from conftest import CLSID, SEAT_REGISTRY, make_settings
from fake_icad import Application, FakeConnector

from progecad_mcp.backend import ProgeCadBackend
from progecad_mcp.errors import CadError


def kind(fn, *a, **kw):
    with pytest.raises(CadError) as ei:
        fn(*a, **kw)
    return ei.value.kind


# ---------------------------------------------------------------- binding / safety
def test_status_reports_running_progecad(backend, connector):
    st = backend.status()
    assert st["running"] is True
    assert st["application"]["fullname"].endswith("pcad.exe")
    assert st["autocad_fallback"] is False
    assert connector.active_calls == [CLSID]


def test_not_running_does_not_launch_by_default(tmp_path):
    con = FakeConnector(running=False)
    be = ProgeCadBackend(make_settings(tmp_path), connector=con, registry=SEAT_REGISTRY)
    assert be.status()["running"] is False
    assert kind(be.drawing_new) == "cad_not_running"
    assert kind(be.launch) == "launch_disabled"
    assert con.launch_calls == 0


def test_launch_when_allowed(tmp_path):
    con = FakeConnector(running=False)
    be = ProgeCadBackend(make_settings(tmp_path, allow_launch=True), connector=con, registry=SEAT_REGISTRY)
    res = be.launch()
    assert res["launched_by_us"] is True and con.launch_calls == 1
    be.drawing_new()
    assert be.quit_launched() == {"quit": True}
    assert con.app.quit_called


def test_launch_stuck_on_licence_dialog(tmp_path):
    con = FakeConnector(running=False)
    con.pids = {111}  # a pcad.exe the user already had (must not be touched)
    con.stuck_pid = 222
    be = ProgeCadBackend(make_settings(tmp_path, allow_launch=True), connector=con, registry=SEAT_REGISTRY)
    with pytest.raises(CadError) as ei:
        be.launch()
    e = ei.value
    assert e.kind == "cad_not_running" and "chiave USB" in e.message
    assert e.details["terminated_pids"] == [222] and con.terminated == [222]
    assert e.details["hresult"] == "0x80080005"


def test_identity_check_refuses_autocad_object(tmp_path):
    fake_acad = Application(name="AutoCAD", full=r"C:\Program Files\Autodesk\AutoCAD 2026\acad.exe")
    be = ProgeCadBackend(make_settings(tmp_path), connector=FakeConnector(fake_acad), registry=SEAT_REGISTRY)
    assert kind(be.drawing_new) == "target_mismatch"
    assert fake_acad._docs == []


def test_progid_override_must_be_progecad(tmp_path):
    be = ProgeCadBackend(make_settings(tmp_path, progid="AutoCAD.Application"), connector=FakeConnector(), registry=SEAT_REGISTRY)
    assert kind(be.drawing_new) == "cad_not_installed"


def test_writes_need_binding(backend):
    assert kind(backend.create_line, [0, 0], [1, 1]) == "no_bound_document"


def test_personal_active_drawing_is_read_only(backend, app):
    personal = app.Documents.Add()  # a drawing the user had open
    personal.Name = "Progetto_Cliente.dwg"
    personal.ModelSpace.AddLine(app.Library.CreatePoint(0, 0), app.Library.CreatePoint(1, 1))
    res = backend.drawing_inspect_active()
    assert res["bound"]["writable"] is False and res["summary"]["entity_count"] == 1
    assert kind(backend.create_line, [0, 0], [5, 5]) == "document_not_writable"
    assert kind(backend.layer_create, "X") == "document_not_writable"
    assert kind(backend.drawing_close) == "document_not_writable"
    assert len(personal._entities) == 1 and personal.closed_with is None


def test_writes_go_to_bound_doc_even_if_user_switches(backend, app):
    backend.drawing_new()
    mine = backend.binding.doc
    other = app.Documents.Add()  # user opens/activates another drawing
    assert app.ActiveDocument is other
    backend.create_line([0, 0], [10, 0])
    assert len(mine._entities) == 1 and other._entities == []


def test_document_gone(backend, app):
    backend.drawing_new()
    backend.binding.doc.Close(False)  # user closed it by hand
    assert kind(backend.create_circle, [0, 0], 1) == "document_gone"
    assert backend.binding is None


def test_read_only_flag_respected(backend):
    backend.drawing_new()
    backend.binding.doc.ReadOnly = True
    assert kind(backend.create_line, [0, 0], [1, 1]) == "document_not_writable"


# ---------------------------------------------------------------- geometry
def test_native_entities_use_point_objects(backend):
    backend.drawing_new()
    out = [
        backend.create_line([0, 0], [100, 0], layer="Muri", color=1),
        backend.create_circle([50, 50], 10),
        backend.create_arc([0, 0], 5, 0, 90),
        backend.create_polyline([[0, 0], [10, 0], [10, 10]], closed=True),
        backend.create_rectangle([0, 0], [20, 10]),
        backend.create_point([1, 2, 3]),
        backend.create_text("Soggiorno – àèéìòù €", [0, -5], 2.5, rotation_deg=90),
        backend.create_mtext("Nota:\\PRiga due", [0, -10], 40, height=2),
    ]
    types = [o["type"] for o in out]
    assert types == ["AcDbLine", "AcDbCircle", "AcDbArc", "AcDbPolyline", "AcDbPolyline", "AcDbPoint", "AcDbText", "AcDbMText"]
    assert out[0]["layer"] == "Muri" and out[0]["color"] == 1
    doc = backend.binding.doc
    arc = doc._entities[2]
    assert math.isclose(arc.EndAngle, math.pi / 2)
    assert math.isclose(doc._entities[6].Rotation, math.pi / 2)
    assert out[6]["text"] == "Soggiorno – àèéìòù €"
    assert doc._entities[4].Closed is True
    assert doc.undo_marks == len(out)


def test_dimensions(backend):
    backend.drawing_new()
    a = backend.dim_aligned([0, 0], [30, 40], [15, 25])
    l = backend.dim_linear([0, 0], [100, 0], [50, -10])
    r = backend.dim_radial([0, 0], [10, 0], 5)
    d = backend.dim_diametric([10, 0], [-10, 0], 5)
    g = backend.dim_angular([0, 0], [10, 0], [0, 10], [5, 5])
    assert a["measurement"] == 50 and l["measurement"] == 100 and r["measurement"] == 10 and d["measurement"] == 20
    assert g["type"] == "AcDb2LineAngularDimension"


@pytest.mark.parametrize("bad", [[1], "1,2", [1, "x"], [1, float("nan")], None])
def test_bad_points(backend, bad):
    backend.drawing_new()
    assert kind(backend.create_line, bad, [0, 0]) == "invalid_argument"


def test_bad_values(backend):
    backend.drawing_new()
    assert kind(backend.create_circle, [0, 0], -1) == "invalid_argument"
    assert kind(backend.create_line, [0, 0], [1, 1], color=300) == "invalid_argument"
    assert kind(backend.create_line, [0, 0], [1, 1], layer="a/b") == "invalid_argument"
    assert kind(backend.create_text, "", [0, 0], 1) == "invalid_argument"
    assert kind(backend.create_rectangle, [0, 0], [0, 5]) == "invalid_argument"


# ---------------------------------------------------------------- layers
def test_layers_italian_names(backend):
    backend.drawing_new()
    backend.layer_create("Quote_Facciata", color=3, make_current=True)
    backend.layer_create("Arredi_àèì", color=5)
    again = backend.layer_create("Quote_Facciata")
    assert again["existed"] is True
    backend.layer_set_properties("Arredi_àèì", on=False, locked=True, color=6)
    ls = backend.layer_list()
    by = {l["name"]: l for l in ls["layers"]}
    assert ls["active"] == "Quote_Facciata"
    assert by["Arredi_àèì"]["on"] is False and by["Arredi_àèì"]["locked"] is True and by["Arredi_àèì"]["color"] == 6
    assert kind(backend.layer_set_properties, "Nope", on=True) == "not_found"


# ---------------------------------------------------------------- query/edit
def test_entity_list_get_set_delete(backend):
    backend.drawing_new()
    h = backend.create_line([0, 0], [1, 0])["handle"]
    backend.create_circle([0, 0], 1, layer="C")
    lst = backend.entity_list(layer="c")
    assert lst["matched"] == 1 and lst["entities"][0]["type"] == "AcDbCircle"
    assert backend.entity_get(h)["type"] == "AcDbLine"
    assert backend.entity_set_properties(h, layer="Nuovo", color=2)["layer"] == "Nuovo"
    backend.entity_delete(h)
    assert kind(backend.entity_get, h) == "not_found"
    assert kind(backend.entity_get, "zz;") == "invalid_argument"


def test_batch(backend):
    backend.drawing_new()
    res = backend.batch([
        {"op": "layer", "name": "Muri", "color": 1},
        {"op": "line", "start": [0, 0], "end": [10, 0], "layer": "Muri"},
        {"op": "dim_linear", "p1": [0, 0], "p2": [10, 0], "dim_line_location": [5, -3]},
        {"op": "circle", "center": [0, 0], "radius": -5},
        {"op": "text", "text": "mai eseguito", "insertion": [0, 0], "height": 1},
    ])
    assert res["executed"] == 4 and res["succeeded"] == 3 and res["failed"] == 1
    assert res["results"][3]["error"]["kind"] == "invalid_argument"
    assert kind(backend.batch, [{"op": "explode"}]) == "invalid_argument"
    assert kind(backend.batch, [{"op": "line", "start": [0, 0]}]) == "invalid_argument"


# ---------------------------------------------------------------- files
def test_save_reopen_roundtrip(backend, app, tmp_path):
    backend.drawing_new()
    backend.layer_create("Quote", color=2)
    backend.create_line([0, 0], [10, 0], layer="Quote")
    backend.dim_aligned([0, 0], [10, 0], [5, 2], layer="Quote")
    saved = backend.drawing_save_as("prova_disposable.dwg")
    p = Path(saved["path"])
    assert p.exists() and p.parent == (tmp_path / "work" / "drawings").resolve()
    ver = backend.drawing_reopen_verify()
    assert ver["match"] is True, ver["differences"]
    assert ver["after"]["by_layer"] == {"Quote": 2}
    assert app.unexpected_saves == []
    backend.create_circle([0, 0], 3)
    backend.drawing_save()
    backend.drawing_close()
    assert app._docs == [] and app.unexpected_saves == []


def test_close_never_saves(backend, app):
    backend.drawing_new()
    backend.create_line([0, 0], [1, 1])
    doc = backend.binding.doc
    backend.drawing_close()
    assert doc.closed_with is False and app.unexpected_saves == []


def test_save_path_policy(backend, tmp_path):
    backend.drawing_new()
    assert kind(backend.drawing_save_as, str(tmp_path / "fuori.dwg")) == "path_outside_workdir"
    assert kind(backend.drawing_save_as, "..\\..\\escape.dwg") == "path_outside_workdir"
    assert kind(backend.drawing_save_as, "x.dxf") == "invalid_argument"
    assert kind(backend.drawing_save_as, "x.dwg", dwg_version="1999") == "invalid_argument"
    # a personal file copied into the work folder is never overwritten
    personal = (tmp_path / "work" / "drawings")
    personal.mkdir(parents=True, exist_ok=True)
    (personal / "cliente.dwg").write_bytes(b"personal")
    assert kind(backend.drawing_save_as, "cliente.dwg", overwrite=True) == "file_exists"
    assert (personal / "cliente.dwg").read_bytes() == b"personal"
    backend.drawing_save_as("mio.dwg")
    assert kind(backend.drawing_save_as, "mio.dwg") == "file_exists"
    backend.drawing_save_as("mio.dwg", overwrite=True)


def test_save_of_unsaved_new_drawing_refused(backend):
    backend.drawing_new()
    assert kind(backend.drawing_save) == "path_outside_workdir"


def test_open_only_inside_workdir(backend, tmp_path):
    outside = tmp_path / "personale.dwg"
    outside.write_bytes(b"x")
    assert kind(backend.drawing_open, str(outside)) == "path_outside_workdir"
    assert kind(backend.drawing_open, "manca.dwg") == "file_not_found"


def test_timeout_resets_worker(tmp_path):
    import time

    from progecad_mcp.sta import StaExecutor

    ex = StaExecutor(com_init=False)
    with pytest.raises(CadError) as ei:
        ex.run(lambda: time.sleep(2), timeout=0.2)
    assert ei.value.kind == "timeout"
    assert ex.run(lambda: 42, timeout=5) == 42 and ex.generation == 2
    ex.shutdown()


def test_com_error_mapping():
    from fake_icad import FakeComError

    from progecad_mcp.errors import from_com_error

    assert from_com_error(FakeComError(-2147418111, "Call was rejected by callee."), "x").kind == "cad_busy"
    assert from_com_error(FakeComError(-2147352570, "Unknown name."), "x").kind == "unsupported"
    e = from_com_error(FakeComError(-2147467259, "Unspecified error", "eInvalidInput"), "AddLine")
    assert e.kind == "com_error" and e.details["hresult"] == "0x80004005" and e.details["description"] == "eInvalidInput"


def test_inspect_active_owned_doc_stays_writable(backend):
    backend.drawing_new()
    res = backend.drawing_inspect_active()
    assert res["bound"]["writable"] is True and res["bound"]["origin"] == "created"


def test_rebind_by_document_id(backend, app):
    first = backend.drawing_new()["bound"]["document_id"]
    backend.drawing_new()
    backend.drawing_bind(first)
    backend.create_line([0, 0], [1, 0])
    assert len(app._docs[0]._entities) == 1 and app._docs[1]._entities == []
    assert kind(backend.drawing_bind, "nope") == "not_found"


def test_quit_refused_when_not_launched_by_us(backend, app):
    backend.drawing_new()
    res = backend.quit_launched()
    assert res["quit"] is False and "not launched" in res["reason"]
    assert getattr(app, "quit_called", False) is False
    assert backend.app is not None  # still attached; the user's progeCAD keeps running


def test_read_only_open_is_closable_but_not_writable(backend, app):
    backend.drawing_new()
    out = backend.drawing_save_as("ro.dwg")["path"]
    backend.drawing_close()
    res = backend.drawing_open(out, read_only=True)
    assert res["bound"]["writable"] is False
    assert kind(backend.create_line, [0, 0], [1, 1]) == "document_not_writable"
    assert backend.drawing_close()["saved_changes"] is False


def test_settings_from_env(monkeypatch, tmp_path):
    from progecad_mcp.config import load

    monkeypatch.setenv("PROGECAD_MCP_WORKDIR", str(tmp_path / "w"))
    monkeypatch.setenv("PROGECAD_MCP_ALLOW_LAUNCH", "si")
    s = load()
    assert s.allow_launch is True and s.drawings_dir == (tmp_path / "w" / "drawings").resolve()
    monkeypatch.delenv("PROGECAD_MCP_ALLOW_LAUNCH")
    assert load().allow_launch is False


def test_job_args_are_truncated(tmp_path):
    from progecad_mcp.jobs import JobLog

    jl = JobLog(tmp_path / "j.jsonl")
    j = jl.finish(jl.start("t", {"text": "x" * 1000, "points": [[0, 0]] * 100}), status="succeeded")
    assert len(j["args"]["text"]) < 300 and j["args"]["points"] == "<100 items>"
