"""Comprehensive MOCK tests for all new tool packs, extended trim/extend/fillet/chamfer,
advanced mode safeguards, and every one of the 16 new automatic fallback routes."""

import math
from pathlib import Path

import pytest
import fake_icad
from conftest import SEAT_REGISTRY, make_settings
from fake_icad import FakeConnector

from progecad_mcp.backend import ProgeCadBackend
from progecad_mcp.errors import CadError
from progecad_mcp.ops_view_adv import translate_command_to_international


def kind(fn, *a, **kw):
    with pytest.raises(CadError) as ei:
        fn(*a, **kw)
    return ei.value.kind


@pytest.fixture
def adv_backend(tmp_path):
    be = ProgeCadBackend(make_settings(tmp_path, advanced_mode=True), connector=FakeConnector(), registry=SEAT_REGISTRY)
    yield be
    be.executor.shutdown()


# ------------------------------------------------------------------ trim/extend/fillet/chamfer on arc, circle, polyline
def test_trim_arc_circle_and_polyline(backend):
    backend.drawing_new()
    # Arc trim (0..180 cut at x=0 => trim right half -> 90..180)
    arc = backend.create_arc([0, 0], 10, 0, 180)["handle"]
    cut = backend.create_line([0, -20], [0, 20])["handle"]
    r_arc = backend.entity_trim(arc, [cut], [8, 5])
    assert r_arc["action"] == "start"
    g_arc = backend.entity_get(arc)["geometry"]
    assert math.isclose(g_arc["StartAngle_deg"] % 360, 90, abs_tol=1e-3)

    # Circle trim (2 cuts -> creates arc, deletes circle)
    circ = backend.create_circle([100, 0], 10)["handle"]
    cut2 = backend.create_line([80, 0], [120, 0])["handle"]
    r_c = backend.entity_trim(circ, [cut2], [100, 10])
    assert r_c["action"] == "circle_to_arc" and r_c["new_handle"]
    assert kind(backend.entity_get, circ) == "not_found"
    assert backend.entity_get(r_c["new_handle"])["type"] == "AcDbArc"

    # Polyline trim (split)
    pl = backend.create_polyline([[0, 50], [100, 50], [100, 100]], closed=False)["handle"]
    c1 = backend.create_line([30, 40], [30, 60])["handle"]
    c2 = backend.create_line([70, 40], [70, 60])["handle"]
    r_pl = backend.entity_trim(pl, [c1, c2], [50, 50])
    assert r_pl["action"] == "split" and len(r_pl["new_handles"]) == 1


def test_extend_arc_and_polyline(backend):
    backend.drawing_new()
    # Arc extend: 0..60 deg, boundary line along y-axis (90 deg)
    arc = backend.create_arc([0, 0], 20, 0, 60)["handle"]
    bnd = backend.create_line([0, 0], [0, 40])["handle"]
    r = backend.entity_extend(arc, [bnd], end="end")
    assert math.isclose(r["new_point"][0], 0.0, abs_tol=1e-4) and math.isclose(r["new_point"][1], 20.0, abs_tol=1e-4)

    # Polyline end extend
    pl = backend.create_polyline([[0, 100], [50, 100], [50, 130]], closed=False)["handle"]
    top = backend.create_line([0, 180], [100, 180])["handle"]
    r2 = backend.entity_extend(pl, [top], end="end")
    assert math.isclose(r2["new_point"][1], 180.0, abs_tol=1e-4)


def test_fillet_and_chamfer_polyline(backend):
    backend.drawing_new()
    pl = backend.create_polyline([[0, 0], [100, 0], [100, 100]], closed=False)["handle"]
    rf = backend.entity_fillet(pl, pl, 10.0)
    assert rf["filleted_corners"] == 1 and rf["bulge_route"] == "set_bulge"

    pl2 = backend.create_polyline([[200, 0], [300, 0], [300, 100]], closed=False)["handle"]
    rc = backend.entity_chamfer(pl2, pl2, 10.0, 15.0)
    assert rc["chamfered_corners"] == 1
    verts = backend.entity_get(rc["handle"])["geometry"]["vertices"]
    assert len(verts) == 4


# ------------------------------------------------------------------ all 16 new fallback routes
def test_all_16_fallback_routes_self_correct(adv_backend, monkeypatch):
    be = adv_backend
    be.drawing_new()

    # 1. intersect_mode: intersect_with -> geometry
    monkeypatch.setattr(fake_icad, "FAIL_INTERSECT_WITH", True)
    l1 = be.create_line([0, 0], [10, 10])["handle"]
    l2 = be.create_line([0, 10], [10, 0])["handle"]
    pi = be.point_intersection(l1, l2)
    assert pi["count"] == 1 and be.ad.profile.intersect_mode == "geometry"

    # 2. bulge_mode: set_bulge -> segments
    monkeypatch.setattr(fake_icad, "FAIL_SET_BULGE", True)
    rc = be.entity_create_revcloud([[0, 0], [40, 0], [40, 40], [0, 40]])
    assert rc["route"] == "segments" and be.ad.profile.bulge_mode == "segments"

    # 3. coordinates_mode: put_coordinates -> recreate
    monkeypatch.setattr(fake_icad, "FAIL_PUT_COORDS", True)
    pl = be.create_polyline([[0, 0], [10, 0]])["handle"]
    ed = be.entity_edit_geometry(pl, vertices=[[0, 0], [20, 0], [20, 10]])
    assert ed["recreated"] is True and be.ad.profile.coordinates_mode == "recreate"

    # 4. spline_mode: add_spline -> polyline_approx
    monkeypatch.setattr(fake_icad, "FAIL_ADD_SPLINE", True)
    sp = be.entity_create_spline([[0, 0], [10, 10], [20, 0]])
    assert sp["route"] == "polyline_approx" and be.ad.profile.spline_mode == "polyline_approx"

    # 5. ellipse_mode: add_ellipse -> polyline_approx
    monkeypatch.setattr(fake_icad, "FAIL_ADD_ELLIPSE", True)
    el = be.entity_create_ellipse([50, 50], [20, 0], 0.5)
    assert el["route"] == "polyline_approx" and be.ad.profile.ellipse_mode == "polyline_approx"

    # 6. table_mode: add_table -> lines_text
    monkeypatch.setattr(fake_icad, "FAIL_ADD_TABLE", True)
    tb = be.entity_create_table([0, 200], 2, 2, 10, 30, [["A", "B"], ["1", "2"]])
    assert tb["route"] == "lines_text" and be.ad.profile.table_mode == "lines_text"

    # 7. leader_mode: add_leader -> lines_arrow
    monkeypatch.setattr(fake_icad, "FAIL_ADD_LEADER", True)
    ld = be.leader_create_mleader([[0, 0], [20, 20], [40, 20]], "Nota")
    assert ld["route"] == "lines_arrow" and be.ad.profile.leader_mode == "lines_arrow"

    # 8. gradient_mode: gradient_props -> solid_fallback
    monkeypatch.setattr(fake_icad, "FAIL_GRADIENT", True)
    ht = be.hatch_create(points=[[0, 0], [20, 0], [20, 20], [0, 20]], pattern="SOLID")["handle"]
    gr = be.hatch_set_gradient(ht, 1, 5, 45)
    assert gr["route"] == "solid_fallback" and gr["degraded"] is True and be.ad.profile.gradient_mode == "solid_fallback"

    # 9. inner_loop_mode: append_inner_loop -> apply_hatch_islands
    monkeypatch.setattr(fake_icad, "FAIL_INNER_LOOP", True)
    inner = be.create_rectangle([5, 5], [15, 15])["handle"]
    il = be.hatch_add_boundary(ht, [inner], inner=True)
    assert il["route"] == "apply_hatch_islands" and be.ad.profile.inner_loop_mode == "apply_hatch_islands"

    # 10. wipeout_mode: add_wipeout -> command (since adv_backend has advanced_mode=True)
    monkeypatch.setattr(fake_icad, "FAIL_ADD_WIPEOUT", True)
    wo = be.entity_create_wipeout([[0, 0], [10, 0], [10, 10], [0, 10]])
    assert wo["route"] == "command" and be.ad.profile.wipeout_mode == "command"

    # 11. xline_mode: add_infinite_line -> long_line
    monkeypatch.setattr(fake_icad, "FAIL_XLINE", True)
    xl = be.construction_xline([0, 0], [10, 0])
    assert xl["route"] == "long_line" and be.ad.profile.xline_mode == "long_line"

    # 12. xdata_mode: variant_arrays -> tuples
    monkeypatch.setattr(fake_icad, "FAIL_XDATA_VARIANT", True)
    xd = be.entity_set_xdata(l1, "MYAPP", [{"code": 1000, "value": "ciao"}])
    assert xd["route"] == "tuples" and be.ad.profile.xdata_mode == "tuples"

    # 13. copy_objects_mode: copy_objects -> recreate
    monkeypatch.setattr(fake_icad, "FAIL_COPY_OBJECTS", True)
    cs = be.entity_change_space([l1], target_space="paper", delete_originals=False)
    assert cs["route"] == "recreate" and be.ad.profile.copy_objects_mode == "recreate"

    # 14. screenshot_mode: print_window -> bitblt
    monkeypatch.setattr(fake_icad, "FAIL_PRINT_WINDOW", True)
    shot = be.view_screenshot("shot.png")
    assert shot["route"] == "bitblt" and Path(shot["path"]).read_bytes().startswith(b"\x89PNG")
    assert be.ad.profile.screenshot_mode == "bitblt"

    # 15. command_mode: send_command -> run_command
    monkeypatch.setattr(fake_icad, "FAIL_SEND_COMMAND", True)
    cmd = be.system_run_command("LINEA")
    assert cmd["route"] == "run_command" and cmd["sent"] == "_LINE" and be.ad.profile.command_mode == "run_command"

    # 16. lisp_result_mode: get_lisp_variable -> users1
    monkeypatch.setattr(fake_icad, "FAIL_GET_LISP_VAR", True)
    lp = be.system_run_lisp("(+ 10 5)")
    assert lp["route"] == "users1" and str(lp["value"]) == "15" and be.ad.profile.lisp_result_mode == "users1"

    prof = be.adapter_get_profile()
    assert len(prof["switches"]) >= 16


# ------------------------------------------------------------------ advanced mode & safeguards
def test_advanced_mode_off_by_default_and_italian_translation(backend, adv_backend):
    backend.drawing_new()
    assert kind(backend.system_run_command, "_LINE") == "advanced_disabled"
    assert kind(backend.system_run_lisp, "(+ 1 2)") == "advanced_disabled"
    assert translate_command_to_international("LINEA 0,0 10,0") == "_LINE 0,0 10,0"
    assert translate_command_to_international("TAGLIA") == "_TRIM"
    assert translate_command_to_international("NUVOLAREV") == "_REVCLOUD"
    assert translate_command_to_international("ANNULLA") == "_U"

    adv_backend.drawing_new()
    r = adv_backend.system_run_lisp("(+ 7 8)")
    assert str(r["value"]) == "15"


def test_sysvar_whitelist_and_screenshot_path_policy(backend, tmp_path):
    backend.drawing_new()
    assert backend.system_set_variable("INSUNITS", 5)["value"] == 5
    assert kind(backend.system_set_variable, "SAVETIME", 10) == "invalid_argument"
    assert kind(backend.view_screenshot, str(tmp_path / "escape.png")) == "path_outside_workdir"
    assert backend.system_preferences_get()["read_only"] is True


def test_interactive_timeout_posts_escape(backend, monkeypatch):
    backend.drawing_new()
    monkeypatch.setattr(fake_icad, "PICK_TIMEOUT", True)
    monkeypatch.setattr(fake_icad, "SELECT_TIMEOUT", True)
    assert kind(backend.user_pick_point, "Pick:", 0.5) == "timeout"
    assert kind(backend.user_select, "Sel:", 0.5) == "timeout"
    assert len(getattr(backend.connector, "escapes", [])) >= 2


# ------------------------------------------------------------------ domain packs & workflow
def test_arch_pack_end_to_end(backend):
    backend.drawing_new()
    w = backend.arch_wall([[0, 0], [500, 0], [500, 400], [0, 400]], thickness=30, closed=True)
    assert w["segments"] == 4
    op = backend.arch_opening(w["pairs"][0]["left"], w["pairs"][0]["right"], 100, 90, kind="door", code="P1")
    assert op["code"] == "P1"
    st = backend.arch_stair([50, 50], total_rise_cm=306, width_cm=120, riser_cm=17, tread_cm=29)
    assert st["blondel_ok"] is True
    rm = backend.arch_room("Soggiorno", [[15, 15], [485, 15], [485, 385], [15, 385]], unit_to_m=0.01, hatch_pattern="SOLID")
    assert rm["area_m2"] > 15
    det = backend.arch_rooms_detect()
    assert det["count"] >= 1
    assert len(backend.arch_catalogue_list()["items"]) >= 11
    ins = backend.arch_catalogue_insert("wc", [100, 100])
    assert ins["catalogue_item"] == "wc"
    plan = backend.arch_plan_from_spec({
        "walls": [{"points": [[1000, 0], [1400, 0], [1400, 300], [1000, 300]], "thickness": 20, "closed": True}],
        "rooms": [{"name": "Bagno", "points": [[1010, 10], [1390, 10], [1390, 290], [1010, 290]]}],
        "furniture": [{"item": "washbasin", "insertion": [1050, 50]}],
        "symbols": [{"kind": "north_arrow", "insertion": [1500, 150]}],
    })
    assert plan["walls"] == 1 and plan["rooms"] == 1


def test_sheet_mech_pid_and_workflow_packs(backend):
    backend.drawing_new()
    # Sheet furniture
    a3 = backend.titleblock_apply_iso_a3(fields={"TITOLO": "Pianta Piano Terra"})
    assert a3["titleblock"]["attributes"]["TITOLO"] == "Pianta Piano Terra"
    backend.mleaderstyle_create("NOTE_1_50", text_height=3.0, arrow_size=2.5)
    assert any(s["name"] == "NOTE_1_50" for s in backend.mleaderstyle_list()["styles"])
    hm = backend.hatch_material("calcestruzzo", points=[[0, 0], [50, 0], [50, 50], [0, 50]])
    assert hm["pattern"] == "AR-CONC"

    # Mechanical
    g = backend.gear_draw_spur_front_view([200, 200], module=2.0, teeth=20)
    assert math.isclose(g["pitch_diameter"], 40.0)
    kw = backend.keyway_draw_keyed_bore([200, 200], 20.0)
    assert kw["key_width"] == 6.0
    nst = backend.nest_parts([{"name": "A", "width": 40, "height": 30, "quantity": 3}], 200, 100, draw=True)
    assert nst["placed_count"] == 3 and nst["utilization_pct"] > 0

    # P&ID
    backend.pid_from_spec({
        "symbols": [
            {"symbol": "pump", "insertion": [0, 500], "tag": "P-101", "service": "Acqua"},
            {"symbol": "gate_valve", "insertion": [100, 500], "tag": "V-101"},
            {"symbol": "instrument_field", "insertion": [100, 540], "tag": "FT-101"},
        ],
        "lines": [
            {"points": [[0, 500], [100, 500]], "line_tag": "DN100-W-01", "line_class": "process", "dn": "DN100", "fluid": "W"},
            {"points": [[100, 500], [100, 540]], "line_tag": "SIG-101", "line_class": "signal"},
        ],
    })
    assert backend.pid_tag_parse("FT-101A")["measured_variable"].startswith("Flow")
    proj = backend.pid_project()
    assert proj["counts"]["equipment"] == 1 and proj["counts"]["instruments"] == 1
    assert backend.pipe_takeoff()["total_length_m"] > 0 and backend.cable_takeoff()["total_length_m"] > 0

    # Workflow
    crit = backend.drawing_critique()
    assert 0 <= crit["score"] <= 100
    deliv = backend.drawing_deliver("consegna_test", overwrite=True)
    assert len(deliv["files"]) == 3 and Path(deliv["manifest_path"]).exists()
