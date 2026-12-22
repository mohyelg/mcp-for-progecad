"""MCP layer tests: tool surface, result envelope, job records (MOCK backend)."""

import asyncio
import json

from conftest import SEAT_REGISTRY, make_settings
from fake_icad import FakeConnector

from progecad_mcp.backend import ProgeCadBackend
from progecad_mcp.jobs import SCHEMA, JobLog
from progecad_mcp.server import build_server

EXPECTED = {
    # system & adapter
    "adapter_get_profile", "adapter_probe", "adapter_set_profile", "jobs_recent",
    "system_get_variable", "system_launch", "system_preferences_get", "system_prompt_message",
    "system_quit_launched", "system_run_command", "system_run_lisp", "system_set_variable",
    "system_status", "system_variable_describe",
    # drawings
    "drawing_apply_iso_layers", "drawing_apply_standard", "drawing_audit", "drawing_bind",
    "drawing_close", "drawing_critique", "drawing_deliver", "drawing_diff",
    "drawing_export_dxf", "drawing_export_pdf", "drawing_finalize", "drawing_info",
    "drawing_inspect_active", "drawing_new", "drawing_open", "drawing_plan",
    "drawing_preflight", "drawing_properties_get", "drawing_properties_set", "drawing_purge",
    "drawing_refine", "drawing_reopen_verify", "drawing_save", "drawing_save_as",
    "drawing_scale_check", "drawing_settings", "drawing_template_list", "drawing_template_save",
    "drawing_topology_check", "drawing_understand", "drawing_verify_requirements",
    # entities, creation, query, modify
    "analysis_bounding_box", "analysis_measure_area", "analysis_measure_distance",
    "batch_execute", "batch_plot", "bom_extract", "bom_table", "boundary_from_entities", "boundary_trace",
    "construction_clear", "construction_xline", "data_extract",
    "dimension_aligned", "dimension_angular", "dimension_auto", "dimension_diameter",
    "dimension_linear", "dimension_radius",
    "entity_array_polar", "entity_array_rectangular", "entity_chamfer", "entity_change_space",
    "entity_copy", "entity_create_arc", "entity_create_circle", "entity_create_ellipse",
    "entity_create_hatch", "entity_create_line", "entity_create_mtext", "entity_create_point",
    "entity_create_polyline", "entity_create_rectangle", "entity_create_revcloud",
    "entity_create_spline", "entity_create_table", "entity_create_text", "entity_create_wipeout",
    "entity_delete", "entity_delete_many", "entity_edit_geometry", "entity_edit_text",
    "entity_extend", "entity_fillet", "entity_get", "entity_get_xdata", "entity_list",
    "entity_mirror", "entity_modify_where", "entity_move", "entity_offset", "entity_rotate",
    "entity_scale", "entity_select_smart", "entity_set_properties", "entity_set_xdata", "entity_trim",
    "hatch_add_boundary", "hatch_edit", "hatch_material", "hatch_set_gradient",
    "leader_create_mleader", "point_from_snap", "point_intersection", "point_tangent",
    "selection_filter", "selection_polygon", "selection_window",
    "text_find_replace", "text_set_background", "validation_check",
    # blocks, layers, linetypes, templates, references
    "block_create_from_entities", "block_define", "block_explode", "block_find_references",
    "block_get_attributes", "block_insert", "block_list", "block_set_attributes",
    "image_attach", "layer_create", "layer_delete", "layer_isolate", "layer_list",
    "layer_merge", "layer_rename", "layer_set_current", "layer_set_properties",
    "layer_state_delete", "layer_state_list", "layer_state_restore", "layer_state_save",
    "linetype_list", "linetype_load", "template_apply_layers", "template_list",
    "xref_attach", "xref_manage",
    # layouts, viewports, styles, views, UCS, interactive, transactions, 3D solids
    "dimstyle_create", "dimstyle_list", "dimstyle_modify", "dimstyle_set_current",
    "layout_copy", "layout_create", "layout_delete", "layout_list", "layout_rename", "layout_set_current",
    "mleaderstyle_create", "mleaderstyle_list", "page_setup_apply", "plot_device_list",
    "solid_boolean", "solid_box", "solid_cylinder", "solid_extrude", "solid_revolve",
    "textstyle_create", "textstyle_list", "textstyle_set_current",
    "transaction_begin", "transaction_commit", "transaction_rollback", "transaction_status",
    "ucs_list", "ucs_restore", "ucs_set", "user_pick_point", "user_select",
    "view_named_list", "view_named_restore", "view_named_save",
    "view_screenshot", "view_zoom_and_screenshot", "view_zoom_extents", "view_zoom_window",
    "viewport_create", "viewport_delete", "viewport_list", "viewport_lock", "viewport_set_scale",
    # architecture pack
    "arch_catalogue_insert", "arch_catalogue_list", "arch_dimension_chains", "arch_grid",
    "arch_opening", "arch_plan_from_spec", "arch_room", "arch_rooms_detect",
    "arch_schedule", "arch_stair", "arch_symbol", "arch_wall",
    # sheet furniture
    "balloon_add", "revision_add", "section_line", "sheet_frame",
    "titleblock_apply", "titleblock_apply_iso_a3",
    # mechanical pack
    "centre_marks", "datum_feature", "gd_frame",
    "gear_draw_helical_front_view", "gear_draw_section_aa", "gear_draw_spur_front_view",
    "keyway_draw_keyed_bore", "keyway_draw_section",
    "mech_dimension_part", "mech_hole_pattern", "mech_part_draw", "mech_part_from_spec",
    "mech_part_inspect", "mech_part_revise", "mech_view_add", "nest_parts",
    "std_feature_draw", "std_part_insert", "std_part_list", "surface_texture", "weld_symbol",
    # P&ID pack
    "cable_takeoff", "pid_equipment_list", "pid_from_spec", "pid_graph",
    "pid_instrument_index", "pid_line_draw", "pid_line_list", "pid_project",
    "pid_symbol_insert", "pid_symbol_list", "pid_tag_parse", "pipe_takeoff",
}


def _server(tmp_path, connector=None):
    be = ProgeCadBackend(make_settings(tmp_path), connector=connector or FakeConnector(), registry=SEAT_REGISTRY)
    jl = JobLog(be.settings.jobs_file)
    return build_server(be, jl), jl


def _call(mcp, name, args=None):
    res = asyncio.run(mcp.call_tool(name, args or {}))
    # FastMCP returns (content, structured) in recent SDKs, a content list in older ones
    content = res[0] if isinstance(res, tuple) else res
    return json.loads(content[0].text)


def test_tool_surface(tmp_path):
    mcp, _ = _server(tmp_path)
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert names == EXPECTED
    assert not any("autocad" in n for n in names)


def test_envelope_and_jobs(tmp_path):
    mcp, jl = _server(tmp_path)
    r = _call(mcp, "drawing_new")
    assert r["ok"] is True and r["job"]["schema"] == SCHEMA and r["job"]["status"] == "succeeded"
    r = _call(mcp, "entity_create_line", {"start": [0, 0], "end": [3, 4], "layer": "Muri"})
    assert r["ok"] and r["result"]["layer"] == "Muri" and r["job"]["metrics"]["handle"]
    assert r["job"]["target"]["writable"] is True
    bad = _call(mcp, "entity_create_circle", {"center": [0, 0], "radius": 0})
    assert bad["ok"] is False and bad["error"]["kind"] == "invalid_argument" and bad["error"]["hint_it"]
    assert bad["job"]["status"] == "failed" and bad["job"]["error_kind"] == "invalid_argument"
    lines = jl.path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3 and all(json.loads(l)["schema"] == SCHEMA for l in lines)
    recent = _call(mcp, "jobs_recent", {"limit": 2})
    assert [j["tool"] for j in recent["result"]["jobs"]] == ["entity_create_line", "entity_create_circle"]


def test_status_when_not_running(tmp_path):
    mcp, _ = _server(tmp_path, FakeConnector(running=False))
    r = _call(mcp, "system_status")
    assert r["ok"] and r["result"]["running"] is False and r["result"]["autocad_fallback"] is False
    r = _call(mcp, "drawing_new")
    assert r["ok"] is False and r["error"]["kind"] == "cad_not_running"


def test_batch_tool(tmp_path):
    mcp, _ = _server(tmp_path)
    _call(mcp, "drawing_new")
    r = _call(mcp, "batch_execute", {"operations": [
        {"op": "rectangle", "corner1": [0, 0], "corner2": [400, 300], "layer": "Muri"},
        {"op": "text", "text": "Camera da letto", "insertion": [50, 150], "height": 20},
        {"op": "dim_linear", "p1": [0, 0], "p2": [400, 0], "dim_line_location": [200, -40]},
    ]})
    assert r["ok"] and r["result"]["succeeded"] == 3 and r["job"]["metrics"]["succeeded"] == 3
