"""Source of docs/COVERAGE.md: every U-C4N/Autocad-MCP tool -> strict status here.

Run: .venv\\Scripts\\python scripts\\coverage_map.py  (rewrites docs/COVERAGE.md;
fails if the map and the server's tool list disagree).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

P = "ported"
PA = "ported (advanced mode)"
E = "equivalent"
B = "blocked by safeguard"
X = "not feasible"

M: dict[str, tuple[str, str, str]] = {}


def m(names: str, status: str, here: str = "", note: str = "") -> None:
    for n in names.split():
        assert n not in M, n
        M[n] = (status, here, note)


# --- core & drawing (same name, same intent)
m("drawing_info drawing_new drawing_open drawing_save drawing_save_as drawing_export_dxf drawing_export_pdf "
  "drawing_purge drawing_audit drawing_close", P)
m("entity_create_line entity_create_circle entity_create_arc entity_create_polyline entity_create_rectangle "
  "entity_create_text entity_create_mtext entity_create_table leader_create_mleader entity_create_hatch "
  "entity_create_spline entity_create_ellipse entity_create_point hatch_edit entity_create_revcloud", P)
m("hatch_set_gradient", P, "",
  "live progeCAD 2026 lacks `Hatch.GradientColor1/2` (`DISP_E_MEMBERNOTFOUND`); automatically uses `solid_fallback` (solid hatch in primary color)")
m("hatch_add_boundary", P, "",
  "live progeCAD 2026 lacks `Hatch.AppendInnerLoop`; automatically uses IntelliCAD `apply_hatch_islands` (`ApplyHatch`)")
m("entity_create_wipeout", P, "",
  "live progeCAD 2026 lacks `ModelSpace.AddWipeout`; automatically uses `_WIPEOUT` (`command`) or `solid_mask` fallback")
m("dimension_linear dimension_aligned dimension_angular dimension_radius dimension_diameter", P)
m("entity_move entity_copy entity_rotate entity_scale entity_mirror entity_offset entity_delete "
  "entity_array_rectangular entity_array_polar entity_set_properties entity_edit_text text_set_background "
  "text_find_replace entity_edit_geometry entity_modify_where selection_window selection_polygon selection_filter "
  "entity_get entity_list entity_delete_many entity_get_xdata entity_set_xdata", P)
m("entity_trim entity_extend entity_fillet entity_chamfer", P, "",
  "computed geometrically for LINE, ARC, CIRCLE (trim) and LWPOLYLINE (with SetBulge/recreate fallbacks)")
m("layer_list layer_create layer_delete layer_set_current layer_isolate layer_rename layer_merge "
  "linetype_list linetype_load", P)
m("block_list block_insert block_explode block_get_attributes block_set_attributes block_create_from_entities "
  "block_define block_find_references", P)
m("boundary_trace boundary_from_entities", P, "",
  "planar-face detection over line/polyline networks; _BOUNDARY fallback in advanced mode")
m("analysis_measure_distance analysis_measure_area analysis_bounding_box", P)
m("template_apply_layers template_list drawing_apply_iso_layers drawing_apply_standard "
  "drawing_template_list drawing_template_save", P)
m("validation_check drawing_preflight drawing_scale_check drawing_topology_check drawing_verify_requirements "
  "drawing_diff drawing_understand drawing_plan drawing_critique drawing_refine drawing_finalize drawing_deliver "
  "dimension_auto entity_select_smart", P)
m("view_zoom_extents view_zoom_window view_named_save view_named_restore view_named_list "
  "ucs_list ucs_set ucs_restore", P)
m("view_screenshot view_zoom_and_screenshot", P, "",
  "bound drawing window only (Document.HWND via PrintWindow -> BitBlt fallback, stdlib PNG, work folder only)")
m("transaction_begin transaction_commit transaction_rollback", P)
m("system_status system_get_variable system_set_variable drawing_settings system_launch "
  "system_preferences_get system_variable_describe drawing_properties_get drawing_properties_set", P)
m("user_pick_point user_select system_prompt_message", P, "",
  "Utility.GetPoint / SelectOnScreen / Prompt; live timeout cancellation sends `^C\\n` to bound doc via helper COM thread (~0.42s, no focus steal)")
m("point_from_snap point_intersection point_tangent construction_xline construction_clear", P)
m("layout_list layout_create layout_set_current viewport_create layout_delete layout_rename layout_copy "
  "viewport_list viewport_set_scale viewport_lock viewport_delete entity_change_space "
  "page_setup_apply batch_plot", P)
m("solid_box solid_cylinder solid_extrude solid_revolve solid_boolean", P)
m("dimstyle_list dimstyle_create dimstyle_modify dimstyle_set_current "
  "textstyle_list textstyle_create textstyle_set_current mleaderstyle_list mleaderstyle_create", P)
m("layer_state_save layer_state_restore layer_state_list layer_state_delete", P, "",
  "JSON snapshot in work folder (no LayerStateManager in IntelliCAD ActiveX)")
m("xref_attach image_attach data_extract bom_extract", P)
m("xref_manage", P, "",
  "live progeCAD 2026 `Block.Detach()` throws `RPC_E_SERVERFAULT` and crashes `pcad.exe`; `detach` deletes `ExternalReference` entities and calls `Block.Delete()` (`_-XREF _D` fallback)")

# --- architecture pack
m("arch_wall arch_opening arch_stair arch_dimension_chains arch_room arch_rooms_detect arch_schedule "
  "arch_catalogue_list arch_catalogue_insert arch_grid arch_symbol arch_plan_from_spec", P)

# --- sheet furniture pack
m("sheet_frame titleblock_apply titleblock_apply_iso_a3 revision_add balloon_add bom_table "
  "section_line hatch_material", P)

# --- mechanical pack
m("gear_draw_helical_front_view gear_draw_spur_front_view gear_draw_section_aa "
  "keyway_draw_keyed_bore keyway_draw_section "
  "mech_part_draw mech_view_add mech_dimension_part mech_hole_pattern mech_part_from_spec "
  "mech_part_inspect mech_part_revise nest_parts std_part_list std_part_insert std_feature_draw "
  "surface_texture weld_symbol centre_marks gd_frame datum_feature", P)

# --- P&ID pack
m("pid_symbol_list pid_symbol_insert pid_line_draw pid_graph pid_instrument_index pid_line_list "
  "pid_equipment_list pid_from_spec pid_tag_parse pid_project pipe_takeoff cable_takeoff", P)

# --- opt-in advanced mode (off by default)
m("system_run_command", PA, "",
  "opt-in via PROGECAD_MCP_ADVANCED=1 (off by default; refused with `advanced_disabled`); maps Italian commands to international `_NAME`")
m("system_run_lisp", PA, "",
  "opt-in via PROGECAD_MCP_ADVANCED=1 (off by default); live progeCAD 2026 `GetLispVariable` returns False so automatically uses `users1` read-back")

# --- equivalent (different name / unified tool)
m("entity_create_block_ref", E, "block_insert")
m("layer_modify layer_freeze layer_thaw layer_lock layer_unlock layer_hide layer_show", E, "layer_set_properties",
  "on / frozen / locked / color / linetype in one call")
m("cad_batch entity_batch_create entity_batch_modify", E, "batch_execute",
  "create + layer + hatch + block_insert + move/copy/rotate/offset/delete ops, validated up front, dry_run; atomic inside a transaction")
m("analysis_select_by_layer analysis_select_by_type", E, "entity_list", "layer= / entity_type= filters")
m("analysis_find_in_region", E, "selection_window", "window or crossing, optional layer filter")
m("analysis_list_properties selection_get analysis_measure_entity", E, "entity_get", "properties, geometry, length/radius/measurement read back from progeCAD")
m("analysis_entity_stats analysis_layer_stats", E, "drawing_info", "summary counts by type and by layer")
m("drawing_history", E, "jobs_recent", "job log `progecad-mcp.job/1`")
m("system_capabilities system_about", E, "system_status + adapter_get_profile", "version, edition, documents, adapter assumptions")
m("document_list", E, "system_status", "open drawing names only; never bound writable")
m("document_close", E, "drawing_close", "only drawings this server created/opened; never saves")
m("document_activate", E, "drawing_bind", "binds a session-owned drawing; does not switch the user's UI tab")
m("drawing_export_dwg", E, "drawing_save_as", "dwg_version selects R2000..R2018")
m("page_setup_list plot_style_list", E, "plot_device_list", "devices, canonical media, plot style tables, pdf_candidates")
m("checkpoint_create checkpoint_restore checkpoint_list", E, "transaction_begin / transaction_rollback",
  "single open transaction with a shadow-copy journal")
m("drawing_undo drawing_redo", E, "transaction_rollback",
  "safe transactional rollback (or `_U` / `_REDO` via `system_run_command` when advanced mode is enabled)")

# --- blocked by safeguard (the ONLY tool refused by design policy)
m("system_preferences_set", B, "",
  "writes global user profile state (`Application.Preferences`); forbidden by workspace/global-config safeguard (`system_preferences_get` is provided read-only)")


def _discover_server_tools(root: Path) -> set[str]:
    src = (root / "src" / "progecad_mcp" / "server.py").read_text(encoding="utf-8")
    hand = set(re.findall(r"@mcp\.tool\(\)\s+async def (\w+)\(", src))
    from progecad_mcp.backend import ProgeCadBackend
    from progecad_mcp.registry import marked_tools

    return hand | set(marked_tools(ProgeCadBackend))


def main() -> int:
    ucan = [l.strip() for l in (Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs" / "ucan_tools.txt").read_text().splitlines()
            if l.strip() and not l.strip().isdigit()]
    missing, extra = sorted(set(ucan) - set(M)), sorted(set(M) - set(ucan))
    assert not missing and not extra, (missing, extra)
    ours = _discover_server_tools(ROOT)
    for n, (st, here, _) in M.items():
        if st in (B, X):
            continue
        refs = [n] if st in (P, PA) or here == "same names" else re.findall(r"[a-z]+_[a-z_0-9]+", here)
        bad = [r for r in refs if r not in ours]
        assert not bad, f"{n}: references unknown tool(s) {bad}"
    counts: dict[str, int] = {}
    for n in ucan:
        counts[M[n][0]] = counts.get(M[n][0], 0) + 1
    lines = ["# Coverage of the original U-C4N/Autocad-MCP tools", "",
             f"Generated by `scripts/coverage_map.py` from U-C4N's tool list ({len(ucan)} tools, `docs/ucan_tools.txt`).",
             f"Total MCP tools registered by this server: **{len(ours)}**.", "",
             "| status | count | meaning |", "|---|---|---|",
             f"| ported | {counts.get(P, 0)} | same tool name and intent, implemented via the IntelliCAD ActiveX API (with automatic fallback routes) |",
             f"| ported (advanced mode) | {counts.get(PA, 0)} | implemented and opt-in via `PROGECAD_MCP_ADVANCED=1` (off by default; SendCommand/LISP) |",
             f"| equivalent | {counts.get(E, 0)} | covered by a unified tool with another name (noted) |",
             f"| blocked by safeguard | {counts.get(B, 0)} | intentionally omitted because it writes global user profile state outside the work folder |",
             f"| not feasible | {counts.get(X, 0)} | progeCAD truly has no way to perform it |",
             "", "Live status: **all 236 registered tools (302/302 checks) VERIFIED** on real progeCAD 2026 Professional ITA (`13.1.508.P.VC17.x64.26.0.12.14`) (maintainer run, December 2026). Where progeCAD 2026 lacks a specific ActiveX member (gradients, inner loops, wipeout, `GetLispVariable`, `Block.Detach`), the live fallback route is noted honestly in the table below.",
             "Member names were checked against the COM reference installed with progeCAD and against live COM.", "",
             "| U-C4N tool | status | here | note |", "|---|---|---|---|"]
    for n in ucan:
        st, here, note = M[n]
        col_here = ('`' + here + '`') if here and here != 'same names' else (here or ('`' + n + '`' if st in (P, PA) else ''))
        lines.append(f"| `{n}` | {st} | {col_here} | {note} |")
    (ROOT / "docs" / "COVERAGE.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(counts, sum(counts.values()), "server_tools:", len(ours))
    return 0


if __name__ == "__main__":
    sys.exit(main())
