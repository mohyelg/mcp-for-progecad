"""Focused MOCK tests for the Task-2 tools: refusals, edge cases and the
adapter switches. The happy path of every tool is in test_scenario.py."""

import json
import math

import pytest
from conftest import SEAT_REGISTRY, make_settings
from fake_icad import FakeConnector

from progecad_mcp import geometry
from progecad_mcp.adapter import ASSUMPTIONS, AdapterProfile, IcadAdapter
from progecad_mcp.backend import ProgeCadBackend
from progecad_mcp.errors import CadError


def kind(fn, *a, **kw):
    with pytest.raises(CadError) as ei:
        fn(*a, **kw)
    return ei.value.kind


def close(a, b, tol=1e-9):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


# ---------------------------------------------------------------- pure geometry
def test_trim_plan_start_end_split():
    s, e = (0, 0), (100, 0)
    endp = geometry.trim_plan(s, e, [0.5], (80, 0))
    assert endp["action"] == "end" and close(endp["end"][:2], (50, 0))
    assert geometry.trim_plan(s, e, [0.5], (10, 0))["action"] == "start"
    sp = geometry.trim_plan(s, e, [0.3, 0.7], (50, 0))
    assert sp["action"] == "split" and close(sp["end"][:2], (30, 0)) and close(sp["second_start"][:2], (70, 0))
    assert kind(geometry.trim_plan, s, e, [], (10, 0)) == "invalid_argument"
    assert kind(geometry.trim_plan, s, e, [1.5], (10, 0)) == "invalid_argument"


def test_extend_plan_both_ends():
    s, e = (0, 0), (10, 0)
    assert close(geometry.extend_plan(s, e, [(30, 0), (20, 0)], "end")[:2], (20, 0))
    assert close(geometry.extend_plan(s, e, [(-5, 0), (-9, 0)], "start")[:2], (-5, 0))
    assert kind(geometry.extend_plan, s, e, [(5, 0)], "end") == "invalid_argument"


def test_fillet_plan_right_angle_and_errors():
    p = geometry.fillet_plan(((0, 0), (100, 0)), ((100, 0), (100, 100)), 20)
    assert close(p["arc"]["center"][:2], (80, 20), 1e-9)
    assert close(p["line1"]["end"][:2], (80, 0), 1e-9) and close(p["line2"]["start"][:2], (100, 20), 1e-9)
    assert math.isclose(p["arc"]["start_angle_deg"], 270) and math.isclose(p["arc"]["end_angle_deg"], 0, abs_tol=1e-9)
    sharp = geometry.fillet_plan(((0, 0), (90, 0)), ((100, 10), (100, 100)), 0)
    assert sharp["arc"] is None and close(sharp["line1"]["end"][:2], (100, 0))
    assert kind(geometry.fillet_plan, ((0, 0), (1, 0)), ((0, 1), (1, 1)), 1) == "invalid_argument"
    assert kind(geometry.fillet_plan, ((0, 0), (10, 0)), ((10, 0), (10, 10)), 50) == "invalid_argument"


def test_chamfer_plan_unequal():
    p = geometry.chamfer_plan(((0, 0), (100, 0)), ((100, 0), (100, 100)), 10, 30)
    assert close(p["bevel"]["start"][:2], (90, 0)) and close(p["bevel"]["end"][:2], (100, 30))


# ---------------------------------------------------------------- adapter profile
def test_profile_defaults_and_validation(tmp_path):
    prof = AdapterProfile()
    assert prof.verified is False and set(ASSUMPTIONS) <= set(prof.to_dict())
    for key, spec in ASSUMPTIONS.items():
        assert getattr(prof, key) == spec["default"] == spec["options"][0]
    assert kind(AdapterProfile.from_dict, {"angle_unit": "gradians"}) == "invalid_argument"
    assert kind(AdapterProfile.from_dict, {"bogus": 1}) == "invalid_argument"
    f = tmp_path / "p.json"
    f.write_text("{not json", encoding="utf-8")
    assert kind(AdapterProfile.load, f) == "invalid_argument"
    assert AdapterProfile.load(tmp_path / "missing.json") == AdapterProfile()


def test_adapter_angle_switch_is_single_point():
    ad = IcadAdapter(FakeConnector(), lambda: None, AdapterProfile())
    assert math.isclose(ad.angle_out(90), math.pi / 2) and math.isclose(ad.angle_in(math.pi), 180)
    ad.profile = AdapterProfile(angle_unit="degrees")
    assert ad.angle_out(90) == 90 and ad.angle_in(180) == 180


def test_degrees_profile_reaches_every_angle_tool(backend, app):
    """One profile change must change what every angle-taking tool sends."""
    backend.drawing_new()
    backend.adapter_set_profile({"angle_unit": "degrees"})
    h = backend.create_line([0, 0], [10, 0])["handle"]
    backend.entity_rotate([h], [0, 0], 90)
    ent = app._docs[-1]._entities[-1]
    # the mock is radian-truth: 90 passed as "degrees" means 90 rad, i.e. NOT a quarter turn
    assert not math.isclose(ent.EndPoint.y, 10, abs_tol=1e-6)
    backend.adapter_set_profile({"angle_unit": "radians"})
    h2 = backend.create_line([0, 0], [10, 0])["handle"]
    backend.entity_rotate([h2], [0, 0], 90)
    assert math.isclose(app._docs[-1]._entities[-1].EndPoint.y, 10, abs_tol=1e-6)


def test_profile_persist_and_reload(tmp_path):
    s = make_settings(tmp_path)
    be = ProgeCadBackend(s, connector=FakeConnector(), registry=SEAT_REGISTRY)
    out = be.adapter_set_profile({"color_mode": "object_inplace"}, persist=True, verified=True)
    assert out["persisted_to"] and json.loads(s.adapter_profile_path.read_text())["color_mode"] == "object_inplace"
    be.executor.shutdown()
    be2 = ProgeCadBackend(s, connector=FakeConnector(), registry=SEAT_REGISTRY)
    got = be2.adapter_get_profile()
    assert got["profile"]["color_mode"] == "object_inplace" and got["profile"]["verified"] is True and got["file_exists"]
    assert kind(be2.adapter_set_profile, {}) == "invalid_argument"
    assert kind(be2.adapter_set_profile, {"pdf_mode": "fax"}) == "invalid_argument"
    be2.executor.shutdown()


def test_probe_recommends_mock_truth_and_closes_scratch(backend, app):
    res = backend.adapter_probe(apply=False)
    rec = res["recommended"]
    assert rec["angle_unit"] == "radians" and rec["point_mode"] == "library" and not res["undetermined"]
    assert backend.ad.profile.verified is False  # not applied
    assert all(d.closed_with is False for d in app._docs if getattr(d, "closed_with", None) is not None)
    assert backend.binding is None  # the probe never binds its scratch drawing
    backend.adapter_probe(apply=True)
    assert backend.ad.profile.verified is True


# ---------------------------------------------------------------- modify refusals
def test_trim_family_refuses_unsupported_types(backend):
    backend.drawing_new()
    c = backend.create_circle([0, 0], 10)["handle"]
    l = backend.create_line([-20, 0], [20, 0])["handle"]
    t = backend.create_text("hello", [0, 0], 5)["handle"]
    assert kind(backend.entity_trim, t, [l], [0, 0]) == "unsupported"
    assert kind(backend.entity_extend, c, [l], end="end") == "unsupported"
    assert kind(backend.entity_extend, l, [c]) == "invalid_argument"  # end='auto' needs a pick point
    assert kind(backend.entity_fillet, l, c, 5) == "unsupported"
    assert kind(backend.entity_chamfer, c, l, 5) == "unsupported"


def test_trim_split_creates_second_piece(backend):
    backend.drawing_new()
    t = backend.create_line([0, 0], [100, 0])["handle"]
    a = backend.create_line([30, -10], [30, 10])["handle"]
    b = backend.create_line([70, -10], [70, 10])["handle"]
    res = backend.entity_trim(t, [a, b], [50, 0])
    assert res["action"] == "split" and len(res["new_handles"]) == 1
    g1 = backend.entity_get(t)["geometry"]
    g2 = backend.entity_get(res["new_handles"][0])["geometry"]
    assert close(g1["EndPoint"][:2], (30, 0)) and close(g2["StartPoint"][:2], (70, 0)) and close(g2["EndPoint"][:2], (100, 0))


def test_modify_argument_validation(backend):
    backend.drawing_new()
    h = backend.create_line([0, 0], [1, 0])["handle"]
    assert kind(backend.entity_scale, [h], [0, 0], 0) == "invalid_argument"
    assert kind(backend.entity_mirror, [h], [0, 0], [0, 0]) == "invalid_argument"
    assert kind(backend.entity_array_rectangular, h, 0, 2, 1, 1) == "invalid_argument"
    assert kind(backend.entity_array_polar, h, 1, [0, 0]) == "invalid_argument"
    assert kind(backend.entity_move, ["ZZZ"], [0, 0], [1, 1]) == "invalid_argument"
    assert kind(backend.entity_move, ["FFFF"], [0, 0], [1, 1]) == "not_found"
    assert kind(backend.text_find_replace, "", "x") == "invalid_argument"


def test_mirror_without_keep_removes_original(backend):
    backend.drawing_new()
    h = backend.create_line([0, 0], [10, 0])["handle"]
    res = backend.entity_mirror([h], [0, 5], [10, 5], keep_original=False)
    assert kind(backend.entity_get, h) == "not_found"
    g = backend.entity_get(res["new_handles"][0])["geometry"]
    assert math.isclose(g["StartPoint"][1], 10)


# ---------------------------------------------------------------- blocks / hatch
def test_block_define_refuses_duplicate_and_bad_items(backend):
    backend.drawing_new()
    backend.block_define("B1", [0, 0], [{"kind": "line", "start": [0, 0], "end": [1, 0]}])
    assert kind(backend.block_define, "B1", [0, 0], [{"kind": "line", "start": [0, 0], "end": [1, 0]}]) == "invalid_argument"
    assert backend.block_define("B1", [0, 0], [{"kind": "circle", "center": [0, 0], "radius": 1}], replace=True)
    assert kind(backend.block_define, "B2", [0, 0], [{"kind": "spline"}]) == "invalid_argument"
    assert kind(backend.block_define, "B3", [0, 0], []) == "invalid_argument"
    assert kind(backend.block_insert, "NOPE", [0, 0]) == "not_found"
    assert kind(backend.block_set_attributes, backend.create_line([0, 0], [1, 1])["handle"], {"A": "1"}) == "invalid_argument"


def test_block_insert_unknown_attribute_tag_refused(backend, app):
    backend.drawing_new()
    backend.block_define("T", [0, 0], [{"kind": "attribute", "tag": "NUM", "insertion": [0, 0], "height": 1, "default": "1"}])
    n = len(app._docs[-1]._entities)
    assert kind(backend.block_insert, "T", [0, 0], attributes={"NOPE": "x"}) == "invalid_argument"
    assert len(app._docs[-1]._entities) == n  # nothing half-inserted
    r = backend.block_insert("T", [0, 0])
    assert r["attributes"] == {"NUM": "1"}


def test_hatch_needs_exactly_one_boundary_source(backend):
    backend.drawing_new()
    assert kind(backend.hatch_create) == "invalid_argument"
    assert kind(backend.hatch_create, boundary_handles=["1A"], points=[[0, 0], [1, 0], [1, 1]]) == "invalid_argument"
    assert kind(backend.hatch_create, points=[[0, 0], [1, 0]]) == "invalid_argument"
    assert kind(backend.hatch_create, points=[[0, 0], [1, 0], [1, 1]], pattern="bad name;") == "invalid_argument"


def test_hatch_mode_apply_hatch_path(backend):
    backend.drawing_new()
    backend.adapter_set_profile({"hatch_mode": "apply_hatch"})
    r = backend.hatch_create(points=[[0, 0], [10, 0], [10, 10], [0, 10]], pattern="SOLID")
    assert r["handle"]


# ---------------------------------------------------------------- layouts / output
def test_layout_refusals(backend):
    backend.drawing_new()
    assert kind(backend.layout_delete, "Model") == "invalid_argument"
    assert kind(backend.layout_rename, "Model", "X") == "invalid_argument"
    assert kind(backend.layout_create, "Bad/Name") == "invalid_argument"
    names = [l["name"] for l in backend.layout_list()["layouts"] if not l["model"]]
    for n in names[1:]:
        backend.layout_delete(n)
    assert kind(backend.layout_delete, names[0]) == "invalid_argument"  # the last paper layout stays


def test_exports_obey_path_policy(backend, tmp_path):
    backend.drawing_new()
    backend.create_line([0, 0], [1, 1])
    assert kind(backend.drawing_export_pdf, str(tmp_path / "outside.pdf")) == "path_outside_workdir"
    assert kind(backend.drawing_export_dxf, "x.dwg") == "invalid_argument"
    r = backend.drawing_export_dxf("x.dxf")
    assert r["bytes"] > 0
    assert kind(backend.drawing_export_dxf, "x.dxf") == "file_exists"
    assert backend.drawing_export_dxf("x.dxf", overwrite=True)["bytes"] > 0
    assert not (tmp_path / "outside.pdf").exists()


def test_wrong_export_name_mode_switches_route_automatically(backend):
    """The mock's Export only works without an extension: a wrong profile value must self-correct."""
    backend.drawing_new()
    backend.adapter_set_profile({"export_name_mode": "with_extension"})
    assert backend.drawing_export_dxf("y.dxf")["bytes"] > 0
    assert backend.ad.profile.export_name_mode == "without_extension"
    sw = backend.ad.switches[-1]
    assert sw["assumption"] == "export_name_mode" and sw["from"] == "with_extension" and sw["to"] == "without_extension"
    assert backend.ad.profile.verified is False and "auto-fallback" in backend.ad.profile.source


def test_pdf_on_non_pdf_device_falls_back_to_export_route(backend):
    backend.drawing_new()
    r = backend.drawing_export_pdf("a.pdf", device="Default Windows System Printer.pc3")
    assert r["bytes"] > 0 and r["method"] == "Document.Export"
    assert backend.ad.switches[-1]["assumption"] == "pdf_mode"


def test_every_route_failing_is_typed(backend, app, monkeypatch):
    backend.drawing_new()
    monkeypatch.setattr(type(app._docs[-1]), "Export", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    assert kind(backend.drawing_export_dxf, "z.dxf") == "export_failed"
    assert backend.ad.profile.export_name_mode == "without_extension"  # restored, not left on a failed route


def test_colour_route_self_corrects(backend, app):
    """object_inplace cannot work on the mock (the color getter returns a copy): the read-back check switches it."""
    backend.drawing_new()
    backend.adapter_set_profile({"color_mode": "object_inplace"})
    r = backend.create_line([0, 0], [1, 1], color=4)
    assert r["color"] == 4 and backend.ad.profile.color_mode != "object_inplace"


# ---------------------------------------------------------------- transactions
def test_transaction_refusals_and_single_undo_group(backend, app):
    backend.drawing_new()
    doc = app._docs[-1]
    assert kind(backend.transaction_commit) == "invalid_argument"
    backend.transaction_begin("t")
    assert kind(backend.transaction_begin, "again") == "transaction_open"
    for i in range(3):
        backend.create_line([0, i], [1, i])
    assert kind(backend.drawing_new) == "transaction_open"
    assert kind(backend.block_create_from_entities, "X", [0, 0], ["1A"], delete_originals=True) == "transaction_open"
    assert doc.open_undo == 1  # one undo mark for the whole transaction
    backend.transaction_commit()
    assert doc.open_undo == 0 and len(doc._entities) == 3


def test_rollback_restores_layers_blocks_and_properties(backend, app):
    backend.drawing_new()
    h = backend.create_line([0, 0], [10, 0], layer="A")["handle"]
    before_layers = {l["name"] for l in backend.layer_list()["layers"]}
    backend.transaction_begin()
    backend.layer_create("TX_Layer")
    backend.block_define("TX_Block", [0, 0], [{"kind": "line", "start": [0, 0], "end": [1, 0]}])
    backend.layout_create("TX_Layout")
    backend.entity_set_properties(h, color=5)
    res = backend.transaction_rollback()
    assert not res["cleanup_failures"]
    assert {l["name"] for l in backend.layer_list()["layers"]} == before_layers
    assert all(b["name"] != "TX_Block" for b in backend.block_list()["blocks"])
    assert all(l["name"] != "TX_Layout" for l in backend.layout_list()["layouts"])
    nh = res["restored_handles"].get(h, h)
    assert backend.entity_get(nh)["color"] != 5
    assert backend.transaction_status()["transaction"] is None
    # visible entity count is back to one: no shadows left behind
    assert backend.entity_list()["matched"] == 1


# ---------------------------------------------------------------- batch
def test_batch_new_ops_and_dry_run(backend, app):
    backend.drawing_new()
    h = backend.create_line([0, 0], [10, 0])["handle"]
    ops = [{"op": "move", "handles": [h], "from_point": [0, 0], "to_point": [5, 5]},
           {"op": "copy", "handles": [h], "from_point": [0, 0], "to_point": [0, 50]},
           {"op": "rotate", "handles": [h], "base_point": [5, 5], "angle_deg": 90},
           {"op": "offset", "handle": h, "distance": 2},
           {"op": "hatch", "points": [[0, 0], [1, 0], [1, 1]], "pattern": "SOLID"},
           {"op": "delete", "handles": [h]}]
    n = len(app._docs[-1]._entities)
    dry = backend.batch(ops, dry_run=True)
    assert dry["executed"] == 0 and len(app._docs[-1]._entities) == n
    assert kind(backend.batch, [{"op": "move", "handles": [h]}], dry_run=True) == "invalid_argument"
    assert kind(backend.batch, [{"op": "move", "handles": [h], "from_point": [0, 0], "to_point": [1, 1], "bogus": 1}],
                dry_run=True) == "invalid_argument"
    res = backend.batch(ops)
    assert res["succeeded"] == len(ops), res["results"]
