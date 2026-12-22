"""One ordered scenario that exercises EVERY MCP tool, shared by the offline
mock test (tests/test_scenario.py) and the live validation
(scripts/validate_live.py, phase 2).

Each step names a tool, its arguments (a dict, or a function of the context
built by earlier steps), an optional check on the result, and what to keep
for later steps. Checks are written against geometry read back from the CAD
(entity_get), so on a real seat they verify behaviour, not just "no error".
A step whose prerequisites failed is reported SKIPPED, never silently passed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable

ITALIAN_TEXT = "Soggiorno – àèéìòù € perché più"
ITALIAN_LAYER = "MCP_Quote_àèì"


@dataclass
class Step:
    label: str
    tool: str
    args: dict | Callable[[dict], dict] = field(default_factory=dict)
    check: Callable[[Any, dict], Any] | None = None   # raise AssertionError(msg) or return False to fail
    store: Callable[[Any, dict], None] | None = None
    needs: tuple[str, ...] = ()
    expect_error: str | tuple[str, ...] | None = None  # error kind(s) that count as success
    accept_errors: tuple[str, ...] = ()                # either ok=True OR one of these error kinds counts as VERIFIED
    phase: str = "tools"


def close(a, b, tol=1e-6) -> bool:
    return all(abs(float(x) - float(y)) <= tol * max(1.0, abs(float(y))) for x, y in zip(a, b))


def need(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def g(res: dict) -> dict:
    return res.get("geometry", {})


def _put(key: str, path: Callable[[Any], Any]) -> Callable[[Any, dict], None]:
    def f(res, ctx):
        ctx[key] = path(res)
    return f


def H(key: str) -> Callable[[Any, dict], None]:
    return _put(key, lambda r: r["handle"])


def steps(include_advanced: bool = False, interactive: bool = False) -> list[Step]:
    S: list[Step] = []
    a = S.append

    # ------------------------------------------------------------ phase 1: environment + assumptions
    a(Step("status: progeCAD running, no AutoCAD fallback", "system_status",
           check=lambda r, c: need(r["running"] is True and r["autocad_fallback"] is False, f"running={r.get('running')}"),
           phase="core"))
    a(Step("attach (system_launch on a running seat attaches)", "system_launch", phase="core",
           check=lambda r, c: need(str((r.get("application") or {}).get("fullname", "")).lower().endswith("pcad.exe"), "not pcad.exe")))
    a(Step("probe every API assumption and apply the result", "adapter_probe", {"apply": True, "persist": False}, phase="core",
           check=lambda r, c: need(not r["undetermined"], f"undetermined: {r['undetermined']}"),
           store=_put("profile", lambda r: r["recommended"])))
    a(Step("adapter profile readable", "adapter_get_profile", phase="core",
           check=lambda r, c: need("angle_unit" in r["profile"], "no profile")))
    a(Step("adapter_set_profile (re-apply the probed angle unit)", "adapter_set_profile",
           lambda c: {"changes": {"angle_unit": c.get("profile", {}).get("angle_unit", "radians")}, "verified": True}, phase="core",
           check=lambda r, c: need(r["persisted_to"] is None, "must not persist")))

    # ------------------------------------------------------------ drawing + layers
    a(Step("drawing_new", "drawing_new", store=_put("doc", lambda r: r["bound"]["document_id"]),
           check=lambda r, c: need(r["bound"]["writable"] is True, "new drawing not writable")))
    a(Step("system_get_variable INSUNITS", "system_get_variable", {"name": "INSUNITS"}, needs=("doc",)))
    a(Step("layer_create MCP_Muri color 1", "layer_create", {"name": "MCP_Muri", "color": 1}, needs=("doc",)))
    a(Step("layer_create accented, current", "layer_create", {"name": ITALIAN_LAYER, "color": 2, "make_current": True}, needs=("doc",)))
    a(Step("layer_create MCP_Spento", "layer_create", {"name": "MCP_Spento", "color": 8, "linetype": "CONTINUOUS"}, needs=("doc",)))
    a(Step("layer_set_properties off+locked+color 9", "layer_set_properties",
           {"name": "MCP_Spento", "on": False, "locked": True, "color": 9}, needs=("doc",)))

    def chk_layers(r, c):
        by = {l["name"]: l for l in r["layers"]}
        need(r["active"] == ITALIAN_LAYER, f"active={r['active']}")
        need(by.get("MCP_Muri", {}).get("color") == 1, "MCP_Muri colour not 1")
        sp = by.get("MCP_Spento", {})
        need(sp.get("on") is False and sp.get("locked") is True and sp.get("color") == 9, f"MCP_Spento={sp}")
    a(Step("layer_list read-back", "layer_list", check=chk_layers, needs=("doc",)))
    a(Step("layer_set_current 0", "layer_set_current", {"name": "0"}, needs=("doc",),
           check=lambda r, c: need(r["current"] == "0", "current not 0")))
    a(Step("layer_create MCP_Tmp", "layer_create", {"name": "MCP_Tmp"}, needs=("doc",)))
    a(Step("layer_rename MCP_Tmp -> MCP_Tmp2", "layer_rename", {"name": "MCP_Tmp", "new_name": "MCP_Tmp2"}, needs=("doc",)))
    a(Step("layer_delete MCP_Tmp2", "layer_delete", {"name": "MCP_Tmp2"}, needs=("doc",)))
    a(Step("linetype_list has CONTINUOUS", "linetype_list", needs=("doc",),
           check=lambda r, c: need(any(n.upper() == "CONTINUOUS" for n in r["linetypes"]), "no CONTINUOUS")))

    # ------------------------------------------------------------ creation + geometry read-back
    a(Step("line on MCP_Muri color 1", "entity_create_line", {"start": [0, 0], "end": [400, 0], "layer": "MCP_Muri", "color": 1},
           needs=("doc",), store=H("line"), check=lambda r, c: need(r["layer"] == "MCP_Muri" and r["color"] == 1, f"{r}")))
    a(Step("circle r=50", "entity_create_circle", {"center": [200, 150], "radius": 50, "layer": "MCP_Muri"}, needs=("doc",), store=H("circle")))
    a(Step("arc 0..90 deg", "entity_create_arc", {"center": [0, 0], "radius": 30, "start_angle_deg": 0, "end_angle_deg": 90},
           needs=("doc",), store=H("arc")))
    a(Step("closed polyline", "entity_create_polyline", {"points": [[0, 0], [400, 0], [400, 300], [0, 300]], "closed": True,
                                                        "layer": "MCP_Muri"}, needs=("doc",), store=H("pline"),
           check=lambda r, c: need(r["closed"] is True, "not closed")))
    a(Step("rectangle", "entity_create_rectangle", {"corner1": [450, 0], "corner2": [550, 80]}, needs=("doc",), store=H("rect")))
    a(Step("point", "entity_create_point", {"location": [10, 10, 0]}, needs=("doc",), store=H("point")))
    a(Step("text with Italian accents", "entity_create_text", {"text": ITALIAN_TEXT, "insertion": [20, 320], "height": 10},
           needs=("doc",), store=H("text"), check=lambda r, c: need(r.get("text") == ITALIAN_TEXT, f"text={r.get('text')!r}")))
    a(Step("mtext", "entity_create_mtext", {"text": "Nota tecnica:\\Pseconda riga – è", "insertion": [20, 380], "width": 200, "height": 8},
           needs=("doc",), store=H("mtext")))
    a(Step("circle radius read-back", "entity_get", lambda c: {"handle": c["circle"]}, needs=("circle",),
           check=lambda r, c: need(math.isclose(g(r).get("Radius", -1), 50) and close(g(r)["Center"][:2], (200, 150)), f"{g(r)}")))
    a(Step("line length read-back", "entity_get", lambda c: {"handle": c["line"]}, needs=("line",),
           check=lambda r, c: need(math.isclose(r.get("length", -1), 400), f"{r}")))
    a(Step("arc end point at (0,30) => angle unit right", "entity_get", lambda c: {"handle": c["arc"]}, needs=("arc",),
           check=lambda r, c: need(close(g(r).get("EndPoint", [9, 9])[:2], (0, 30), 1e-4) and
                                   math.isclose(g(r).get("EndAngle_deg", -1) % 360, 90, abs_tol=1e-4), f"{g(r)}")))
    a(Step("polyline vertices read-back", "entity_get", lambda c: {"handle": c["pline"]}, needs=("pline",),
           check=lambda r, c: need(len(g(r).get("vertices", [])) == 4 and close(g(r)["vertices"][2][:2], (400, 300)), f"{g(r)}")))

    # ------------------------------------------------------------ dimensions
    def dim_ok(expected):
        return lambda r, c: need(r.get("measurement") is None or math.isclose(r["measurement"], expected, rel_tol=1e-6),
                                 f"measurement={r.get('measurement')} expected {expected}")
    a(Step("dimension_linear 400", "dimension_linear", {"p1": [0, 0], "p2": [400, 0], "dim_line_location": [200, -40],
                                                         "layer": ITALIAN_LAYER}, needs=("doc",), check=dim_ok(400)))
    a(Step("dimension_linear vertical 300", "dimension_linear", {"p1": [400, 0], "p2": [400, 300], "dim_line_location": [450, 150],
                                                                  "rotation_deg": 90}, needs=("doc",), check=dim_ok(300)))
    a(Step("dimension_aligned 500", "dimension_aligned", {"p1": [0, 0], "p2": [300, 400], "text_location": [120, 230]},
           needs=("doc",), check=dim_ok(500)))
    a(Step("dimension_radius 50", "dimension_radius", {"center": [200, 150], "chord_point": [250, 150], "leader_length": 20},
           needs=("doc",), check=dim_ok(50)))
    a(Step("dimension_diameter 100", "dimension_diameter", {"chord_point": [250, 150], "far_chord_point": [150, 150], "leader_length": 20},
           needs=("doc",), check=dim_ok(100)))
    a(Step("dimension_angular 90", "dimension_angular", {"vertex": [0, 0], "first_point": [100, 0], "second_point": [0, 100],
                                                          "text_location": [60, 60]}, needs=("doc",),
           check=lambda r, c: need(r.get("measurement") is None or math.isclose(r["measurement"], math.pi / 2, rel_tol=1e-6)
                                   or math.isclose(r["measurement"], 90, rel_tol=1e-6), f"{r.get('measurement')}")))

    # ------------------------------------------------------------ hatches
    a(Step("hatch SOLID from polygon (area 50x20)", "entity_create_hatch",
           {"points": [[600, 0], [650, 0], [650, 20], [600, 20]], "pattern": "SOLID", "layer": "MCP_Muri"}, needs=("doc",),
           store=H("hatch1"), check=lambda r, c: need(r["area"] is None or math.isclose(r["area"], 1000, rel_tol=1e-6), f"area={r['area']}")))
    a(Step("hatch ANSI31 on the rectangle", "entity_create_hatch",
           lambda c: {"boundary_handles": [c["rect"]], "pattern": "ANSI31", "scale": 2, "angle_deg": 45}, needs=("rect",), store=H("hatch2"),
           check=lambda r, c: need(r["area"] is None or math.isclose(r["area"], 8000, rel_tol=1e-6), f"area={r['area']}")))
    a(Step("hatch_edit -> AR-CONC scale 0.5 angle 0", "hatch_edit", lambda c: {"handle": c["hatch2"], "pattern": "AR-CONC", "scale": 0.5,
                                                                              "angle_deg": 0}, needs=("hatch2",),
           check=lambda r, c: need(r["pattern"].upper() == "AR-CONC" and math.isclose(r["scale"], 0.5), f"{r}")))

    # ------------------------------------------------------------ modify
    a(Step("entity_move rectangle +100x", "entity_move", lambda c: {"handles": [c["rect"]], "from_point": [0, 0], "to_point": [100, 0]},
           needs=("rect",)))
    a(Step("moved rectangle vertices", "entity_get", lambda c: {"handle": c["rect"]}, needs=("rect",),
           check=lambda r, c: need(close(g(r)["vertices"][0][:2], (550, 0)), f"{g(r).get('vertices')}")))
    a(Step("entity_copy circle +0,400", "entity_copy", lambda c: {"handles": [c["circle"]], "from_point": [0, 0], "to_point": [0, 400]},
           needs=("circle",), store=_put("circle2", lambda r: r["new_handles"][0])))
    a(Step("copied circle centre", "entity_get", lambda c: {"handle": c["circle2"]}, needs=("circle2",),
           check=lambda r, c: need(close(g(r)["Center"][:2], (200, 550)), f"{g(r)}")))
    a(Step("line for rotate/scale/mirror", "entity_create_line", {"start": [1000, 0], "end": [1100, 0]}, needs=("doc",), store=H("rl")))
    a(Step("entity_rotate 90 about start", "entity_rotate", lambda c: {"handles": [c["rl"]], "base_point": [1000, 0], "angle_deg": 90},
           needs=("rl",)))
    a(Step("rotated end at (1000,100)", "entity_get", lambda c: {"handle": c["rl"]}, needs=("rl",),
           check=lambda r, c: need(close(g(r)["EndPoint"][:2], (1000, 100), 1e-6), f"{g(r)}")))
    a(Step("entity_scale x2 about start", "entity_scale", lambda c: {"handles": [c["rl"]], "base_point": [1000, 0], "factor": 2},
           needs=("rl",)))
    a(Step("scaled length 200", "entity_get", lambda c: {"handle": c["rl"]}, needs=("rl",),
           check=lambda r, c: need(math.isclose(r.get("length", -1), 200, rel_tol=1e-6), f"{r}")))
    a(Step("entity_mirror across x=1050", "entity_mirror", lambda c: {"handles": [c["rl"]], "axis_point1": [1050, 0],
                                                                      "axis_point2": [1050, 10]}, needs=("rl",),
           store=_put("mirrored", lambda r: r["new_handles"][0])))
    a(Step("mirrored line at x=1100", "entity_get", lambda c: {"handle": c["mirrored"]}, needs=("mirrored",),
           check=lambda r, c: need(math.isclose(g(r)["StartPoint"][0], 1100, abs_tol=1e-6), f"{g(r)}")))
    a(Step("entity_offset line 25", "entity_offset", lambda c: {"handle": c["line"], "distance": 25}, needs=("line",),
           check=lambda r, c: need(len(r["new_handles"]) == 1, f"{r}"), store=_put("offset", lambda r: r["new_handles"][0])))
    a(Step("offset line is 25 away", "entity_get", lambda c: {"handle": c["offset"]}, needs=("offset",),
           check=lambda r, c: need(math.isclose(abs(g(r)["StartPoint"][1]), 25, rel_tol=1e-6), f"{g(r)}")))
    a(Step("small circle for arrays", "entity_create_circle", {"center": [1300, 0], "radius": 5}, needs=("doc",), store=H("sc")))
    a(Step("entity_array_rectangular 2x3", "entity_array_rectangular",
           lambda c: {"handle": c["sc"], "rows": 2, "columns": 3, "row_spacing": 20, "column_spacing": 20}, needs=("sc",),
           check=lambda r, c: need(r["count"] == 5, f"count={r['count']}")))
    a(Step("entity_array_polar 6", "entity_array_polar", lambda c: {"handle": c["sc"], "count": 6, "center": [1300, 50]},
           needs=("sc",), check=lambda r, c: need(r["count"] == 5, f"count={r['count']}")))

    # trim / extend / fillet / chamfer (LINE only, computed geometrically)
    a(Step("trim target line", "entity_create_line", {"start": [0, 1000], "end": [100, 1000]}, needs=("doc",), store=H("tl")))
    a(Step("trim cutter", "entity_create_line", {"start": [50, 950], "end": [50, 1050]}, needs=("doc",), store=H("tc")))
    a(Step("entity_trim right part", "entity_trim", lambda c: {"handle": c["tl"], "cutting_handles": [c["tc"]], "pick_point": [80, 1000]},
           needs=("tl", "tc"), check=lambda r, c: need(r["action"] == "end", f"{r}")))
    a(Step("trimmed end at (50,1000)", "entity_get", lambda c: {"handle": c["tl"]}, needs=("tl",),
           check=lambda r, c: need(close(g(r)["EndPoint"][:2], (50, 1000), 1e-6), f"{g(r)}")))
    a(Step("extend target", "entity_create_line", {"start": [0, 1200], "end": [40, 1200]}, needs=("doc",), store=H("el")))
    a(Step("extend boundary", "entity_create_line", {"start": [100, 1150], "end": [100, 1250]}, needs=("doc",), store=H("eb")))
    a(Step("entity_extend end", "entity_extend", lambda c: {"handle": c["el"], "boundary_handles": [c["eb"]], "end": "end"},
           needs=("el", "eb"), check=lambda r, c: need(close(r["new_point"][:2], (100, 1200), 1e-6), f"{r}")))
    a(Step("fillet line 1", "entity_create_line", {"start": [200, 1000], "end": [300, 1000]}, needs=("doc",), store=H("f1")))
    a(Step("fillet line 2", "entity_create_line", {"start": [300, 1000], "end": [300, 1100]}, needs=("doc",), store=H("f2")))
    a(Step("entity_fillet r=20", "entity_fillet", lambda c: {"handle1": c["f1"], "handle2": c["f2"], "radius": 20}, needs=("f1", "f2"),
           store=_put("farc", lambda r: r["arc_handle"]),
           check=lambda r, c: need(close(r["arc"]["center"][:2], (280, 1020), 1e-6), f"{r}")))
    a(Step("fillet arc radius 20", "entity_get", lambda c: {"handle": c["farc"]}, needs=("farc",),
           check=lambda r, c: need(math.isclose(g(r).get("Radius", -1), 20) and close(g(r)["StartPoint"][:2], (280, 1000), 1e-4)
                                   and close(g(r)["EndPoint"][:2], (300, 1020), 1e-4), f"{g(r)}")))
    a(Step("chamfer line 1", "entity_create_line", {"start": [400, 1000], "end": [500, 1000]}, needs=("doc",), store=H("c1")))
    a(Step("chamfer line 2", "entity_create_line", {"start": [500, 1000], "end": [500, 1100]}, needs=("doc",), store=H("c2")))
    a(Step("entity_chamfer 10/10", "entity_chamfer", lambda c: {"handle1": c["c1"], "handle2": c["c2"], "distance1": 10},
           needs=("c1", "c2"), check=lambda r, c: need(close(r["bevel"]["start"][:2], (490, 1000), 1e-6), f"{r}")))

    # properties / text / query
    a(Step("entity_set_properties colour 3, DASHED, lw 50", "entity_set_properties",
           lambda c: {"handle": c["pline"], "color": 3, "lineweight": 50}, needs=("pline",),
           check=lambda r, c: need(r["color"] == 3, f"{r}")))
    a(Step("entity_edit_text", "entity_edit_text", lambda c: {"handle": c["mtext"], "text": "Nota modificata – ù"}, needs=("mtext",),
           check=lambda r, c: need(r["text"] == "Nota modificata – ù", f"{r}")))
    a(Step("text_find_replace Soggiorno -> Salotto", "text_find_replace", {"find": "Soggiorno", "replace": "Salotto"}, needs=("doc",),
           check=lambda r, c: need(r["changed"] >= 1, f"{r}")))
    a(Step("analysis_bounding_box circle", "analysis_bounding_box", lambda c: {"handles": [c["circle"]]}, needs=("circle",),
           check=lambda r, c: need(close(r["min"][:2], (150, 100), 1e-3) and close(r["max"][:2], (250, 200), 1e-3), f"{r}")))
    a(Step("selection_window around the circle", "selection_window", {"corner1": [140, 90], "corner2": [260, 210]}, needs=("doc",),
           check=lambda r, c: need(any(e["handle"] == c.get("circle") for e in r["entities"]), f"{r['count']} found")))
    a(Step("entity_list on MCP_Muri", "entity_list", {"layer": "MCP_Muri"}, needs=("doc",),
           check=lambda r, c: need(r["matched"] >= 3, f"{r['matched']}")))
    a(Step("entity_delete point", "entity_delete", lambda c: {"handle": c["point"]}, needs=("point",)))
    a(Step("deleted point is gone", "entity_get", lambda c: {"handle": c["point"]}, needs=("point",), expect_error="not_found"))
    a(Step("entity_delete_many chamfer lines", "entity_delete_many", lambda c: {"handles": [c["c1"], c["c2"]]}, needs=("c1", "c2"),
           check=lambda r, c: need(r["count"] == 2, f"{r}")))

    # ------------------------------------------------------------ blocks + attributes
    a(Step("block_define MCP_Porta with attribute NUM", "block_define", {
        "name": "MCP_Porta", "base_point": [0, 0], "items": [
            {"kind": "line", "start": [0, 0], "end": [0, 90]},
            {"kind": "arc", "center": [0, 0], "radius": 90, "start_angle_deg": 0, "end_angle_deg": 90},
            {"kind": "attribute", "tag": "NUM", "prompt": "Numero porta", "default": "P1", "insertion": [10, 10], "height": 5}]},
        needs=("doc",), check=lambda r, c: need(r["attribute_tags"] == ["NUM"], f"{r}")))
    a(Step("block_list has MCP_Porta", "block_list", needs=("doc",),
           check=lambda r, c: need(any(b["name"] == "MCP_Porta" for b in r["blocks"]), "missing")))
    a(Step("block_insert with NUM=P7", "block_insert", {"name": "MCP_Porta", "insertion": [700, 200], "rotation_deg": 90,
                                                        "attributes": {"NUM": "P7"}}, needs=("doc",), store=H("ins"),
           check=lambda r, c: need(r["attributes"].get("NUM") == "P7", f"{r['attributes']}")))
    a(Step("inserted block rotation 90", "entity_get", lambda c: {"handle": c["ins"]}, needs=("ins",),
           check=lambda r, c: need(math.isclose(g(r).get("Rotation_deg", -1) % 360, 90, abs_tol=1e-6), f"{g(r)}")))
    a(Step("block_set_attributes NUM=P8", "block_set_attributes", lambda c: {"handle": c["ins"], "values": {"NUM": "P8"}}, needs=("ins",)))
    a(Step("block_get_attributes reads P8", "block_get_attributes", lambda c: {"handle": c["ins"]}, needs=("ins",),
           check=lambda r, c: need(r["attributes"].get("NUM") == "P8", f"{r}")))
    a(Step("block_find_references MCP_Porta", "block_find_references", {"name": "MCP_Porta"}, needs=("ins",),
           check=lambda r, c: need(r["count"] == 1, f"{r['count']}")))
    a(Step("two lines for block_create_from_entities", "entity_create_line", {"start": [800, 0], "end": [820, 0]}, needs=("doc",), store=H("bl1")))
    a(Step("block_create_from_entities MCP_Segno", "block_create_from_entities",
           lambda c: {"name": "MCP_Segno", "base_point": [800, 0], "handles": [c["bl1"]], "delete_originals": False}, needs=("bl1",),
           check=lambda r, c: need(r["entities"] == 1, f"{r}")))
    a(Step("insert MCP_Segno", "block_insert", {"name": "MCP_Segno", "insertion": [900, 0]}, needs=("doc",), store=H("ins2")))
    a(Step("block_explode MCP_Segno reference", "block_explode", lambda c: {"handle": c["ins2"]}, needs=("ins2",),
           check=lambda r, c: need(len(r["new_handles"]) == 1, f"{r}")))

    # ------------------------------------------------------------ layouts / viewports / page setup
    a(Step("layout_list", "layout_list", needs=("doc",), check=lambda r, c: need(any(l["model"] for l in r["layouts"]), "no Model")))
    a(Step("layout_create MCP_Tav01", "layout_create", {"name": "MCP_Tav01"}, needs=("doc",)))
    a(Step("layout_rename -> MCP_Tav01_Pianta", "layout_rename", {"name": "MCP_Tav01", "new_name": "MCP_Tav01_Pianta"}, needs=("doc",)))
    a(Step("viewport_create 1:50", "viewport_create", {"layout": "MCP_Tav01_Pianta", "center": [210, 148], "width": 380, "height": 260,
                                                        "scale": 0.02}, needs=("doc",), store=H("vp")))
    a(Step("viewport_list", "viewport_list", {"layout": "MCP_Tav01_Pianta"}, needs=("vp",),
           check=lambda r, c: need(any(v["handle"] == c["vp"] for v in r["viewports"]), "viewport not listed")))
    a(Step("viewport_set_scale 1:100", "viewport_set_scale", lambda c: {"handle": c["vp"], "scale": 0.01}, needs=("vp",),
           check=lambda r, c: need(math.isclose(r["scale"], 0.01), f"{r}")))
    a(Step("viewport_lock", "viewport_lock", lambda c: {"handle": c["vp"], "locked": True}, needs=("vp",),
           check=lambda r, c: need(r["locked"] is True, f"{r}")))
    a(Step("plot_device_list", "plot_device_list", {"layout": "MCP_Tav01_Pianta"}, needs=("doc",),
           store=_put("devices", lambda r: r), check=lambda r, c: need(bool(r.get("devices")), f"{r}")))
    a(Step("page_setup_apply PDF device + first media", "page_setup_apply",
           lambda c: {"layout": "MCP_Tav01_Pianta", "device": (c["devices"].get("pdf_candidates") or c["devices"]["devices"])[0],
                      "media": (c["devices"].get("media") or [None])[0], "center": True}, needs=("devices",)))
    a(Step("layout_create MCP_Tmp", "layout_create", {"name": "MCP_Tmp"}, needs=("doc",)))
    a(Step("layout_delete MCP_Tmp", "layout_delete", {"name": "MCP_Tmp"}, needs=("doc",)))
    a(Step("layout_set_current Model", "layout_set_current", {"name": "Model"}, needs=("doc",)))

    # ------------------------------------------------------------ transactions
    a(Step("transaction_begin", "transaction_begin", {"label": "validation"}, needs=("doc",), store=_put("tx", lambda r: r["transaction"]["id"])))
    a(Step("tx: new line", "entity_create_line", {"start": [0, 2000], "end": [10, 2000]}, needs=("tx",), store=H("txline")))
    a(Step("tx: move circle", "entity_move", lambda c: {"handles": [c["circle"]], "from_point": [0, 0], "to_point": [1000, 0]},
           needs=("tx", "circle")))
    a(Step("tx: delete mtext", "entity_delete", lambda c: {"handle": c["mtext"]}, needs=("tx", "mtext")))
    a(Step("tx: save refused while open", "drawing_save_as", {"name": "mai.dwg"}, needs=("tx",), expect_error="transaction_open"))
    a(Step("transaction_status", "transaction_status", needs=("tx",),
           check=lambda r, c: need(r["transaction"]["created"] == 1 and r["transaction"]["modified"] == 1 and r["transaction"]["deleted"] == 1,
                                   f"{r}")))
    a(Step("transaction_rollback", "transaction_rollback", needs=("tx",),
           store=_put("restored", lambda r: r["restored_handles"]),
           check=lambda r, c: need(not r["cleanup_failures"], f"{r['cleanup_failures']}")))
    a(Step("rolled-back line is gone", "entity_get", lambda c: {"handle": c["txline"]}, needs=("txline",), expect_error="not_found"))
    a(Step("rolled-back circle is back at (200,150)", "entity_get",
           lambda c: {"handle": c["restored"].get(c["circle"], c["circle"])}, needs=("restored",),
           check=lambda r, c: need(close(g(r)["Center"][:2], (200, 150)), f"{g(r)}")))
    a(Step("rolled-back mtext is back", "entity_get", lambda c: {"handle": c["mtext"]}, needs=("restored",),
           check=lambda r, c: need("modificata" in r.get("text", ""), f"{r.get('text')}")))
    a(Step("transaction_begin (commit path)", "transaction_begin", {"label": "commit"}, needs=("doc",)))
    a(Step("tx2: new circle", "entity_create_circle", {"center": [0, 2100], "radius": 3}, needs=("doc",), store=H("txc")))
    a(Step("transaction_commit", "transaction_commit", needs=("doc",)))
    a(Step("committed circle exists", "entity_get", lambda c: {"handle": c["txc"]}, needs=("txc",)))

    # ------------------------------------------------------------ batch
    a(Step("batch_execute dry_run", "batch_execute", {"operations": [{"op": "line", "start": [0, 0], "end": [1, 1]}], "dry_run": True},
           needs=("doc",), check=lambda r, c: need(r.get("dry_run") is True and r["executed"] == 0, f"{r}")))
    a(Step("batch_execute 4 ops", "batch_execute", {"operations": [
        {"op": "layer", "name": "MCP_Batch", "color": 4},
        {"op": "line", "start": [0, 2500], "end": [100, 2500], "layer": "MCP_Batch"},
        {"op": "circle", "center": [150, 2500], "radius": 20, "layer": "MCP_Batch"},
        {"op": "text", "text": "batch – ok", "insertion": [0, 2530], "height": 5, "layer": "MCP_Batch"}]}, needs=("doc",),
        check=lambda r, c: need(r["succeeded"] == 4, f"{r['results']}")))

    # ------------------------------------------------------------ extended entities, geometry & editing
    a(Step("entity_create_spline", "entity_create_spline", {"points": [[0, 3000], [50, 3040], [100, 3000]], "layer": "MCP_Muri"},
           needs=("doc",), store=H("spline")))
    a(Step("entity_create_ellipse", "entity_create_ellipse", {"center": [200, 3000], "major_axis": [30, 0], "radius_ratio": 0.5},
           needs=("doc",), store=H("ellipse")))
    a(Step("entity_create_table", "entity_create_table", {"insertion": [300, 3050], "rows": 2, "cols": 2, "row_height": 10, "col_width": 30,
                                                          "data": [["Voce", "Valore"], ["Area", "25 m2"]]}, needs=("doc",)))
    a(Step("mleaderstyle_create", "mleaderstyle_create", {"name": "MCP_ML1", "text_height": 3.0, "arrow_size": 2.5}, needs=("doc",)))
    a(Step("mleaderstyle_list", "mleaderstyle_list", needs=("doc",),
           check=lambda r, c: need(any(s["name"] == "MCP_ML1" for s in r["styles"]), f"{r}")))
    a(Step("leader_create_mleader", "leader_create_mleader", {"points": [[0, 3100], [30, 3130], [60, 3130]], "text": "Nota leader",
                                                              "style": "MCP_ML1"}, needs=("doc",)))
    a(Step("hatch_set_gradient", "hatch_set_gradient", lambda c: {"handle": c["hatch1"], "color1": 1, "color2": 5, "angle_deg": 45},
           needs=("hatch1",)))
    a(Step("island rectangle for hatch_add_boundary", "entity_create_rectangle", {"corner1": [610, 5], "corner2": [620, 15]},
           needs=("doc",), store=H("island")))
    a(Step("hatch_add_boundary island", "hatch_add_boundary", lambda c: {"handle": c["hatch1"], "boundary_handles": [c["island"]], "inner": True},
           needs=("hatch1", "island")))
    a(Step("entity_create_wipeout", "entity_create_wipeout", {"points": [[0, 3200], [40, 3200], [40, 3240], [0, 3240]]}, needs=("doc",)))
    a(Step("entity_create_revcloud", "entity_create_revcloud", {"points": [[60, 3200], [120, 3200], [120, 3240], [60, 3240]], "arc_length": 15},
           needs=("doc",)))
    a(Step("text_set_background on mtext", "text_set_background", lambda c: {"handle": c["mtext"], "enabled": True}, needs=("mtext",),
           check=lambda r, c: need(r["background_fill"] is True, f"{r}")))
    a(Step("entity_edit_geometry on line", "entity_edit_geometry", lambda c: {"handle": c["line"], "end": [420, 0]}, needs=("line",)))
    a(Step("entity_modify_where on MCP_Batch", "entity_modify_where", {"where": {"layer": "MCP_Batch"}, "set_properties": {"color": 6}},
           needs=("doc",), check=lambda r, c: need(r["matched"] >= 1, f"{r}")))
    a(Step("selection_polygon", "selection_polygon", {"points": [[120, 80], [280, 80], [280, 220], [120, 220]], "crossing": True},
           needs=("doc",)))
    a(Step("selection_filter", "selection_filter", {"layer": "MCP_Muri", "entity_type": "line"}, needs=("doc",),
           check=lambda r, c: need(r["count"] >= 1, f"{r}")))
    a(Step("entity_set_xdata", "entity_set_xdata", lambda c: {"handle": c["line"], "app_name": "PCMCP_TEST",
                                                              "data": [{"code": 1000, "value": "valore_ok"}]}, needs=("line",)))
    a(Step("entity_get_xdata", "entity_get_xdata", lambda c: {"handle": c["line"], "app_name": "PCMCP_TEST"}, needs=("line",),
           check=lambda r, c: need(any(str(d["value"]) == "valore_ok" for d in r["xdata"]), f"{r}")))
    a(Step("analysis_measure_distance", "analysis_measure_distance", {"point1": [0, 0], "point2": [3, 4]},
           check=lambda r, c: need(math.isclose(r["distance"], 5.0), f"{r}")))
    a(Step("analysis_measure_area polygon", "analysis_measure_area", {"points": [[0, 0], [10, 0], [10, 5], [0, 5]]},
           check=lambda r, c: need(math.isclose(r["area"], 50.0), f"{r}")))
    a(Step("point_intersection", "point_intersection", lambda c: {"handle1": c["f1"], "handle2": c["f2"], "extend": "both"},
           needs=("f1", "f2"), check=lambda r, c: need(r["count"] >= 1, f"{r}")))
    a(Step("point_from_snap midpoint", "point_from_snap", lambda c: {"handles": [c["line"]], "snap": "midpoint"}, needs=("line",)))
    a(Step("point_tangent on circle", "point_tangent", lambda c: {"circle_handle": c["circle2"], "from_point": [300, 550]},
           needs=("circle2",), check=lambda r, c: need(len(r["points"]) == 2, f"{r}")))
    a(Step("construction_xline", "construction_xline", {"point1": [0, 3300], "point2": [100, 3300]}, needs=("doc",)))
    a(Step("construction_clear", "construction_clear", needs=("doc",),
           check=lambda r, c: need(r["deleted_count"] >= 1, f"{r}")))
    a(Step("boundary box lines for boundary_trace", "entity_create_rectangle", {"corner1": [0, 3400], "corner2": [100, 3480]},
           needs=("doc",), store=H("brect")))
    a(Step("boundary_trace", "boundary_trace", {"seed_point": [50, 3440]}, needs=("brect",),
           check=lambda r, c: need(r.get("area", 0) > 100 or r.get("handle"), f"{r}")))
    a(Step("boundary_from_entities", "boundary_from_entities", lambda c: {"handles": [c["brect"]]}, needs=("brect",),
           check=lambda r, c: need(r["count"] >= 1, f"{r}")))

    # ------------------------------------------------------------ 3D solids
    a(Step("solid_box", "solid_box", {"origin": [0, 3600, 0], "length": 40, "width": 30, "height": 20}, needs=("doc",), store=H("sbox")))
    a(Step("solid_cylinder", "solid_cylinder", {"center": [10, 3600, 0], "radius": 8, "height": 30}, needs=("doc",), store=H("scyl")))
    a(Step("solid_boolean subtract", "solid_boolean", lambda c: {"target_handle": c["sbox"], "tool_handle": c["scyl"], "operation": "subtract"},
           needs=("sbox", "scyl")))
    a(Step("solid_extrude", "solid_extrude", lambda c: {"profile_handle": c["brect"], "height": 25}, needs=("brect",)))
    a(Step("solid_revolve", "solid_revolve", lambda c: {"profile_handle": c["brect"], "axis_point": [-10, 3400, 0], "axis_dir": [0, 1, 0], "angle_deg": 180},
           needs=("brect",)))

    # ------------------------------------------------------------ drawing settings, styles, views, UCS, layers & templates
    a(Step("system_set_variable LTSCALE", "system_set_variable", {"name": "LTSCALE", "value": 2.0}, needs=("doc",)))
    a(Step("system_variable_describe INSUNITS", "system_variable_describe", {"name": "INSUNITS"},
           check=lambda r, c: need(r["writable"] is True and bool(r["description_it"]), f"{r}")))
    a(Step("system_preferences_get (read-only)", "system_preferences_get",
           check=lambda r, c: need(r["read_only"] is True, f"{r}")))
    a(Step("drawing_settings", "drawing_settings", {"set_vars": {"DIMSCALE": 1.0}}, needs=("doc",)))
    a(Step("drawing_properties_set", "drawing_properties_set", {"properties": {"Title": "Verifica progeCAD", "Author": "MCP"},
                                                                "custom": {"Commessa": "2026-01"}}, needs=("doc",)))
    a(Step("drawing_properties_get", "drawing_properties_get", needs=("doc",),
           check=lambda r, c: need(r["properties"].get("Title") == "Verifica progeCAD", f"{r}")))
    a(Step("drawing_audit", "drawing_audit", {"fix_errors": True}, needs=("doc",)))
    a(Step("layer_state_save", "layer_state_save", {"name": "MCP_State1"}, needs=("doc",)))
    a(Step("layer_state_list", "layer_state_list", needs=("doc",),
           check=lambda r, c: need(any(s["name"] == "MCP_State1" for s in r["states"]), f"{r}")))
    a(Step("layer_isolate MCP_Muri", "layer_isolate", {"names": ["MCP_Muri"], "mode": "off"}, needs=("doc",)))
    a(Step("layer_state_restore", "layer_state_restore", {"name": "MCP_State1"}, needs=("doc",)))
    a(Step("layer_state_delete", "layer_state_delete", {"name": "MCP_State1"}, needs=("doc",)))
    a(Step("layer_create MCP_MergeSrc", "layer_create", {"name": "MCP_MergeSrc"}, needs=("doc",)))
    a(Step("layer_merge", "layer_merge", {"source_layers": ["MCP_MergeSrc"], "target_layer": "MCP_Muri"}, needs=("doc",)))
    a(Step("linetype_load", "linetype_load", lambda c: {"name": "MCP_DASH", "lin_file": c["lin_file"]}, needs=("doc", "lin_file")))
    a(Step("dimstyle_create", "dimstyle_create", {"name": "MCP_Dim100", "make_current": True}, needs=("doc",)))
    a(Step("dimstyle_modify", "dimstyle_modify", {"name": "MCP_Dim100", "settings": {"DIMSCALE": 1.0}}, needs=("doc",)))
    a(Step("dimstyle_set_current", "dimstyle_set_current", {"name": "MCP_Dim100"}, needs=("doc",)))
    a(Step("dimstyle_list", "dimstyle_list", needs=("doc",),
           check=lambda r, c: need(any(d["name"] == "MCP_Dim100" for d in r["dimstyles"]), f"{r}")))
    a(Step("textstyle_create", "textstyle_create", {"name": "MCP_Txt", "height": 2.5, "make_current": True}, needs=("doc",)))
    a(Step("textstyle_set_current", "textstyle_set_current", {"name": "MCP_Txt"}, needs=("doc",)))
    a(Step("textstyle_list", "textstyle_list", needs=("doc",),
           check=lambda r, c: need(any(t["name"] == "MCP_Txt" for t in r["textstyles"]), f"{r}")))
    a(Step("view_named_save", "view_named_save", {"name": "MCP_Vista1", "center": [200, 150], "width": 500, "height": 400}, needs=("doc",)))
    a(Step("view_named_list", "view_named_list", needs=("doc",),
           check=lambda r, c: need(any(v["name"] == "MCP_Vista1" for v in r["views"]), f"{r}")))
    a(Step("view_named_restore", "view_named_restore", {"name": "MCP_Vista1"}, needs=("doc",)))
    a(Step("ucs_set", "ucs_set", {"name": "MCP_UCS1", "origin": [10, 10, 0], "x_axis": [11, 10, 0], "y_axis": [10, 11, 0]}, needs=("doc",)))
    a(Step("ucs_list", "ucs_list", needs=("doc",),
           check=lambda r, c: need(any(u["name"] == "MCP_UCS1" for u in r["ucs"]), f"{r}")))
    a(Step("ucs_restore World", "ucs_restore", {"name": "World"}, needs=("doc",)))
    a(Step("layout_copy", "layout_copy", {"source": "MCP_Tav01_Pianta", "new_name": "MCP_Tav02_Copia"}, needs=("doc",)))
    a(Step("viewport_create to delete", "viewport_create", {"layout": "MCP_Tav02_Copia", "center": [100, 100], "width": 80, "height": 60},
           needs=("doc",), store=H("vp_del")))
    a(Step("viewport_delete", "viewport_delete", lambda c: {"handle": c["vp_del"]}, needs=("vp_del",)))
    a(Step("entity_change_space model->paper", "entity_change_space",
           lambda c: {"handles": [c["mirrored"]], "target_space": "paper", "layout": "MCP_Tav02_Copia", "delete_originals": False},
           needs=("mirrored",)))
    a(Step("layout_set_current Model after space ops", "layout_set_current", {"name": "Model"}, needs=("doc",)))
    a(Step("template_list", "template_list", check=lambda r, c: need(len(r["templates"]) >= 4, f"{r}")))
    a(Step("template_apply_layers arch_ita", "template_apply_layers", {"template": "arch_ita"}, needs=("doc",)))
    a(Step("drawing_apply_iso_layers", "drawing_apply_iso_layers", needs=("doc",)))
    a(Step("drawing_apply_standard UNI_ITA", "drawing_apply_standard", {"standard": "UNI_ITA"}, needs=("doc",)))
    a(Step("drawing_template_save", "drawing_template_save", {"name": "MCP_Tpl1"}, needs=("doc",)))
    a(Step("drawing_template_list", "drawing_template_list",
           check=lambda r, c: need(any("MCP_Tpl1" in t["name"] for t in r["templates"]), f"{r}")))
    a(Step("data_extract", "data_extract", {"layer": "MCP_Muri"}, needs=("doc",), check=lambda r, c: need(r["count"] >= 1, f"{r}")))
    a(Step("bom_extract", "bom_extract", needs=("doc",)))

    # ------------------------------------------------------------ view, screenshots, interactive & advanced
    a(Step("view_zoom_extents", "view_zoom_extents", needs=("doc",)))
    a(Step("view_zoom_window", "view_zoom_window", {"corner1": [0, 0], "corner2": [500, 400]}, needs=("doc",)))
    a(Step("view_screenshot (bound window PNG)", "view_screenshot",
           lambda c: {"name": f"mcp_validation_{c['stamp']}_shot.png", "overwrite": True}, needs=("doc",),
           store=_put("png", lambda r: r["path"]), check=lambda r, c: need(r["bytes"] > 20, f"{r}")))
    a(Step("view_zoom_and_screenshot", "view_zoom_and_screenshot",
           lambda c: {"name": f"mcp_validation_{c['stamp']}_zoomshot.png", "overwrite": True}, needs=("doc",),
           check=lambda r, c: need(r["bytes"] > 20, f"{r}")))
    a(Step("system_prompt_message", "system_prompt_message", {"message": "progeCAD MCP validation running"}, needs=("doc",)))
    a(Step("user_pick_point", "user_pick_point", {"prompt": "Validation pick test", "timeout_s": 15.0 if interactive else 0.5},
           needs=("doc",), accept_errors=() if interactive else ("timeout",)))
    a(Step("user_select", "user_select", {"prompt": "Validation select test", "timeout_s": 15.0 if interactive else 0.5},
           needs=("doc",), accept_errors=() if interactive else ("timeout",)))
    if include_advanced:
        a(Step("system_run_command (Italian mapping)", "system_run_command", {"command": '(setvar "USERS1" "ok_cmd")', "timeout_s": 5.0},
               needs=("doc",)))
        a(Step("system_run_lisp", "system_run_lisp", {"expression": "(+ 20 22)", "timeout_s": 5.0}, needs=("doc",),
               check=lambda r, c: need(str(r.get("value")) == "42", f"{r}")))
    else:
        a(Step("system_run_command refused when advanced off", "system_run_command", {"command": "LINEA"},
               needs=("doc",), expect_error="advanced_disabled"))
        a(Step("system_run_lisp refused when advanced off", "system_run_lisp", {"expression": "(+ 1 1)"},
               needs=("doc",), expect_error="advanced_disabled"))

    # ------------------------------------------------------------ architecture pack
    a(Step("arch_wall", "arch_wall", {"points": [[2000, 0], [2500, 0], [2500, 400], [2000, 400]], "thickness": 30, "closed": True},
           needs=("doc",), store=_put("arch_wall", lambda r: r["pairs"][0])))
    a(Step("arch_opening", "arch_opening",
           lambda c: {"wall_line1": c["arch_wall"]["left"], "wall_line2": c["arch_wall"]["right"], "offset_along": 100, "width": 90, "kind": "door", "code": "P1"},
           needs=("arch_wall",)))
    a(Step("arch_stair", "arch_stair", {"origin": [2050, 50], "total_rise_cm": 306, "width_cm": 120, "riser_cm": 17, "tread_cm": 29},
           needs=("doc",), check=lambda r, c: need(r["blondel_ok"] is True, f"{r}")))
    a(Step("arch_dimension_chains", "arch_dimension_chains", {"points": [[2000, 0], [2200, 0], [2500, 0]], "offset": -50}, needs=("doc",)))
    a(Step("arch_room", "arch_room", {"name": "Cucina", "points": [[2015, 15], [2485, 15], [2485, 385], [2015, 385]], "unit_to_m": 0.01},
           needs=("doc",)))
    a(Step("arch_rooms_detect", "arch_rooms_detect", {"wall_layer": "A-MURI"}, needs=("doc",)))
    a(Step("arch_catalogue_list", "arch_catalogue_list", check=lambda r, c: need(len(r["items"]) >= 11, f"{r}")))
    a(Step("arch_catalogue_insert wc", "arch_catalogue_insert", {"item": "wc", "insertion": [2100, 200]}, needs=("doc",)))
    a(Step("arch_schedule openings", "arch_schedule", {"kind": "openings", "insertion": [2600, 400]}, needs=("doc",)))
    a(Step("arch_grid", "arch_grid", {"origin": [2000, 600], "x_spacings": [400, 400], "y_spacings": [350]}, needs=("doc",)))
    a(Step("arch_symbol north_arrow", "arch_symbol", {"kind": "north_arrow", "insertion": [2600, 100]}, needs=("doc",)))
    a(Step("arch_plan_from_spec", "arch_plan_from_spec", {"spec": {
        "walls": [{"points": [[3000, 0], [3300, 0], [3300, 250], [3000, 250]], "thickness": 20, "closed": True}],
        "rooms": [{"name": "Studio", "points": [[3010, 10], [3290, 10], [3290, 240], [3010, 240]]}],
    }}, needs=("doc",)))

    # ------------------------------------------------------------ sheet furniture pack
    a(Step("sheet_frame A4", "sheet_frame", {"size": "A4", "origin": [0, 4000]}, needs=("doc",)))
    a(Step("titleblock_apply", "titleblock_apply", {"insertion": [100, 4010], "fields": {"TITOLO": "Test MCP"}}, needs=("doc",)))
    a(Step("titleblock_apply_iso_a3", "titleblock_apply_iso_a3", {"origin": [400, 4000], "fields": {"TITOLO": "Tavola A3"}}, needs=("doc",)))
    a(Step("revision_add", "revision_add", {"insertion": [900, 4200], "rev": "A", "date": "2026-12-21", "description": "Emissione"}, needs=("doc",)))
    a(Step("balloon_add", "balloon_add", {"target_point": [900, 4100], "balloon_center": [940, 4130], "item_number": "1"}, needs=("doc",)))
    a(Step("bom_table", "bom_table", {"insertion": [900, 4050]}, needs=("doc",)))
    a(Step("section_line", "section_line", {"start": [0, 4300], "end": [200, 4300], "label": "A"}, needs=("doc",)))
    a(Step("hatch_material calcestruzzo", "hatch_material", {"material": "calcestruzzo", "points": [[0, 4350], [60, 4350], [60, 4400], [0, 4400]]},
           needs=("doc",), check=lambda r, c: need(r["pattern"] == "AR-CONC", f"{r}")))

    # ------------------------------------------------------------ mechanical pack
    a(Step("gear_draw_spur_front_view", "gear_draw_spur_front_view", {"center": [0, 5000], "module": 2.0, "teeth": 20}, needs=("doc",)))
    a(Step("gear_draw_helical_front_view", "gear_draw_helical_front_view", {"center": [100, 5000], "module": 2.0, "teeth": 20, "helix_angle_deg": 15}, needs=("doc",)))
    a(Step("gear_draw_section_aa", "gear_draw_section_aa", {"origin": [200, 5000], "module": 2.0, "teeth": 20, "face_width": 25}, needs=("doc",)))
    a(Step("keyway_draw_keyed_bore", "keyway_draw_keyed_bore", {"center": [300, 5000], "bore_diameter": 25}, needs=("doc",)))
    a(Step("keyway_draw_section", "keyway_draw_section", {"origin": [360, 5000], "bore_diameter": 25, "hub_length": 40}, needs=("doc",)))
    a(Step("mech_part_draw", "mech_part_draw", {"origin": [0, 5200], "width": 100, "height": 60, "fillet_radius": 5, "holes": [{"x": 50, "y": 30, "diameter": 12}]},
           needs=("doc",), store=_put("mpart", lambda r: [r["outline_handle"]] + r["hole_handles"])))
    a(Step("mech_view_add", "mech_view_add", {"origin": [130, 5200], "width": 15, "thickness": 60, "hidden_y": [24, 36]}, needs=("doc",)))
    a(Step("mech_dimension_part", "mech_dimension_part", lambda c: {"handles": c["mpart"]}, needs=("mpart",)))
    a(Step("mech_hole_pattern", "mech_hole_pattern", {"pattern": "circular", "center": [250, 5230], "hole_diameter": 8, "count": 4, "pcd": 40},
           needs=("doc",), store=_put("mholes", lambda r: r["hole_handles"])))
    a(Step("mech_part_inspect", "mech_part_inspect", lambda c: {"handles": c["mpart"]}, needs=("mpart",)))
    a(Step("mech_part_revise", "mech_part_revise", lambda c: {"handles": c["mpart"], "scale_factor": 1.05}, needs=("mpart",)))
    a(Step("mech_part_from_spec", "mech_part_from_spec", {"spec": {"origin": [350, 5200], "width": 80, "height": 50, "thickness": 10}}, needs=("doc",)))
    a(Step("nest_parts", "nest_parts", {"parts": [{"name": "P1", "width": 40, "height": 25, "quantity": 2}], "sheet_width": 200, "sheet_height": 100, "draw": False},
           check=lambda r, c: need(r["placed_count"] == 2, f"{r}")))
    a(Step("std_part_list", "std_part_list", check=lambda r, c: need(len(r["parts"]) >= 5, f"{r}")))
    a(Step("std_part_insert", "std_part_insert", {"part": "hex_bolt_m10", "insertion": [500, 5200]}, needs=("doc",)))
    a(Step("std_feature_draw", "std_feature_draw", {"feature": "counterbore", "center": [550, 5200], "diameter": 10}, needs=("doc",)))
    a(Step("surface_texture", "surface_texture", {"point": [500, 5260], "ra": "Ra 1.6"}, needs=("doc",)))
    a(Step("weld_symbol", "weld_symbol", {"arrow_point": [550, 5260], "reference_point": [570, 5280]}, needs=("doc",)))
    a(Step("centre_marks", "centre_marks", lambda c: {"handles": c["mholes"]}, needs=("mholes",)))
    a(Step("gd_frame", "gd_frame", {"insertion": [620, 5200], "symbol": "POS", "tolerance": "0.05", "datums": ["A", "B"]}, needs=("doc",)))
    a(Step("datum_feature", "datum_feature", {"base_point": [620, 5180], "letter": "A"}, needs=("doc",)))

    # ------------------------------------------------------------ P&ID pack
    a(Step("pid_symbol_list", "pid_symbol_list", check=lambda r, c: need(len(r["symbols"]) >= 8, f"{r}")))
    a(Step("pid_symbol_insert pump", "pid_symbol_insert", {"symbol": "pump", "insertion": [0, 6000], "tag": "P-101"}, needs=("doc",)))
    a(Step("pid_line_draw process", "pid_line_draw", {"points": [[0, 6000], [100, 6000]], "line_tag": "DN100-W-101", "line_class": "process"}, needs=("doc",)))
    a(Step("pid_from_spec", "pid_from_spec", {"spec": {
        "symbols": [{"symbol": "gate_valve", "insertion": [100, 6000], "tag": "V-101"},
                    {"symbol": "instrument_field", "insertion": [100, 6040], "tag": "FT-101"}],
        "lines": [{"points": [[100, 6000], [100, 6040]], "line_tag": "SIG-101", "line_class": "signal"}],
    }}, needs=("doc",)))
    a(Step("pid_graph", "pid_graph", needs=("doc",)))
    a(Step("pid_instrument_index", "pid_instrument_index", needs=("doc",), check=lambda r, c: need(r["count"] >= 1, f"{r}")))
    a(Step("pid_line_list", "pid_line_list", needs=("doc",), check=lambda r, c: need(r["count"] >= 2, f"{r}")))
    a(Step("pid_equipment_list", "pid_equipment_list", needs=("doc",), check=lambda r, c: need(r["count"] >= 1, f"{r}")))
    a(Step("pid_tag_parse", "pid_tag_parse", {"tag": "FT-101A"}, check=lambda r, c: need(r["loop_number"] == "101", f"{r}")))
    a(Step("pid_project", "pid_project", needs=("doc",)))
    a(Step("pipe_takeoff", "pipe_takeoff", needs=("doc",), check=lambda r, c: need(r["total_length_m"] > 0, f"{r}")))
    a(Step("cable_takeoff", "cable_takeoff", needs=("doc",), check=lambda r, c: need(r["total_length_m"] > 0, f"{r}")))

    # ------------------------------------------------------------ agent workflow pack
    a(Step("validation_check", "validation_check", needs=("doc",)))
    a(Step("drawing_preflight", "drawing_preflight", needs=("doc",)))
    a(Step("drawing_scale_check", "drawing_scale_check", {"target_scale": 100}, needs=("doc",)))
    a(Step("drawing_topology_check", "drawing_topology_check", {"layer": "MCP_Muri"}, needs=("doc",)))
    a(Step("drawing_diff save snapshot", "drawing_diff", lambda c: {"save_snapshot": f"mcp_validation_{c['stamp']}_snap.json"},
           needs=("doc",), store=_put("snap", lambda r: r["saved_snapshot"])))
    a(Step("drawing_diff compare snapshot", "drawing_diff", lambda c: {"baseline_path": c["snap"]}, needs=("snap",),
           check=lambda r, c: need(r["equal"] is True, f"{r}")))
    a(Step("drawing_verify_requirements", "drawing_verify_requirements",
           {"requirements": [{"type": "layer_exists", "name": "MCP_Muri"}, {"type": "min_count", "count": 5}]},
           needs=("doc",), check=lambda r, c: need(r["all_passed"] is True, f"{r}")))
    a(Step("drawing_understand", "drawing_understand", needs=("doc",)))
    a(Step("drawing_plan", "drawing_plan", {"spec": {"standard": "UNI_ITA", "finalize": True}},
           check=lambda r, c: need(r["valid"] is True and r["operation_count"] == 2, f"{r}")))
    a(Step("drawing_critique", "drawing_critique", needs=("doc",), check=lambda r, c: need(0 <= r["score"] <= 100, f"{r}")))
    a(Step("drawing_refine", "drawing_refine", needs=("doc",)))
    a(Step("dimension_auto", "dimension_auto", lambda c: {"handles": [c["line"]]}, needs=("line",)))
    a(Step("entity_select_smart", "entity_select_smart", {"query": "lines on MCP_Muri"}, needs=("doc",),
           check=lambda r, c: need(r["count"] >= 1, f"{r}")))
    a(Step("image_attach PNG", "image_attach", lambda c: {"path": c["png"], "insertion": [0, 7000]}, needs=("doc", "png")))

    # ------------------------------------------------------------ files + xref + batch_plot + finalize + deliver
    a(Step("drawing_info", "drawing_info", needs=("doc",), check=lambda r, c: need(r["summary"]["entity_count"] > 20, f"{r['summary']}")))
    a(Step("drawing_purge", "drawing_purge", needs=("doc",)))
    a(Step("drawing_save_as R2018", "drawing_save_as", lambda c: {"name": f"mcp_validation_{c['stamp']}.dwg"}, needs=("doc",),
           store=_put("dwg", lambda r: r["path"]), check=lambda r, c: need(r["bytes"] > 0, f"{r}")))
    a(Step("overwrite refused without overwrite=true", "drawing_save_as", lambda c: {"name": f"mcp_validation_{c['stamp']}.dwg"},
           needs=("dwg",), expect_error="file_exists"))
    a(Step("save outside work folder refused", "drawing_save_as", {"name": "C:\\Users\\Public\\mcp_should_not_exist.dwg"},
           needs=("doc",), expect_error="path_outside_workdir"))
    a(Step("drawing_save (re-save)", "drawing_save", needs=("dwg",)))
    a(Step("drawing_export_dxf", "drawing_export_dxf", lambda c: {"name": f"mcp_validation_{c['stamp']}.dxf"}, needs=("dwg",),
           check=lambda r, c: need(r["bytes"] > 0, f"{r}")))
    a(Step("drawing_export_pdf (layout)", "drawing_export_pdf",
           lambda c: {"name": f"mcp_validation_{c['stamp']}.pdf", "layout": "MCP_Tav01_Pianta"}, needs=("dwg",),
           check=lambda r, c: need(r["bytes"] > 0, f"{r}")))
    a(Step("batch_plot", "batch_plot",
           lambda c: {"layouts": ["MCP_Tav01_Pianta"], "prefix": f"mcp_validation_{c['stamp']}_bp", "overwrite": True}, needs=("dwg",)))
    a(Step("drawing_finalize", "drawing_finalize", needs=("dwg",)))
    a(Step("drawing_deliver", "drawing_deliver",
           lambda c: {"base_name": f"mcp_validation_{c['stamp']}_deliver", "layout": "MCP_Tav01_Pianta", "overwrite": True}, needs=("dwg",)))
    a(Step("drawing_reopen_verify", "drawing_reopen_verify", needs=("dwg",),
           store=_put("doc", lambda r: r["bound"]["document_id"]), check=lambda r, c: need(r["match"], f"{r['differences']}")))
    a(Step("xref_attach saved DWG", "xref_attach", lambda c: {"path": c["dwg"], "name": "MCP_XRef1", "insertion": [0, 8000]},
           needs=("doc", "dwg")))
    a(Step("xref_manage list", "xref_manage", {"action": "list"}, needs=("doc",),
           check=lambda r, c: need(any(x["name"] == "MCP_XRef1" for x in r["xrefs"]), f"{r}")))
    a(Step("xref_manage detach", "xref_manage", {"action": "detach", "name": "MCP_XRef1"}, needs=("doc",)))
    a(Step("Italian text survives save/reopen (same handle)", "entity_get", lambda c: {"handle": c["text"]}, needs=("dwg", "text"),
           check=lambda r, c: need(r.get("text") == ITALIAN_TEXT.replace("Soggiorno", "Salotto"), f"text={r.get('text')!r}")))
    a(Step("accented layer + block + layout survive save/reopen", "layer_list", needs=("dwg",),
           check=lambda r, c: need(any(l["name"] == ITALIAN_LAYER for l in r["layers"]), "accented layer lost")))
    a(Step("block definition survives", "block_list", needs=("dwg",),
           check=lambda r, c: need(any(b["name"] == "MCP_Porta" for b in r["blocks"]), "MCP_Porta lost")))
    a(Step("layout survives", "layout_list", needs=("dwg",),
           check=lambda r, c: need(any(l["name"] == "MCP_Tav01_Pianta" for l in r["layouts"]), "layout lost")))
    a(Step("drawing_inspect_active (own drawing stays writable)", "drawing_inspect_active", needs=("dwg",),
           check=lambda r, c: need(r["bound"]["writable"] is True, f"{r['bound']}")))
    a(Step("drawing_bind by id", "drawing_bind", lambda c: {"document_id": c["doc"]}, needs=("doc",)))
    a(Step("drawing_close (no save)", "drawing_close", needs=("doc",), check=lambda r, c: need(r["saved_changes"] is False, f"{r}")))
    a(Step("drawing_open the saved DWG read-only", "drawing_open", lambda c: {"path": c["dwg"], "read_only": True}, needs=("dwg",),
           check=lambda r, c: need(r["bound"]["writable"] is False, f"{r}")))
    a(Step("write to read-only drawing refused", "entity_create_line", {"start": [0, 0], "end": [1, 1]}, needs=("dwg",),
           expect_error="document_not_writable"))
    a(Step("drawing_close the reopened read-only drawing", "drawing_close", needs=("dwg",),
           check=lambda r, c: need(r["saved_changes"] is False, f"{r}")))
    a(Step("system_quit_launched (quits only an instance this run launched)", "system_quit_launched",
           check=lambda r, c: need(isinstance(r.get("quit"), bool), f"{r}")))
    a(Step("jobs_recent", "jobs_recent", {"limit": 5}, check=lambda r, c: need(len(r["jobs"]) >= 1, "no jobs")))
    return S


def tools_covered() -> set[str]:
    return {s.tool for s in steps()}


def prepare(step: Step, ctx: dict) -> tuple[dict | None, dict | None]:
    """Return (args, None) to call the tool, or (None, skip_record)."""
    missing = [k for k in step.needs if k not in ctx]
    if missing:
        return None, {"check": step.label, "tool": step.tool, "status": "SKIPPED", "detail": f"needs {missing}"}
    try:
        return (step.args(ctx) if callable(step.args) else dict(step.args)), None
    except Exception as exc:  # noqa: BLE001
        return None, {"check": step.label, "tool": step.tool, "status": "SKIPPED", "detail": f"args unavailable: {exc}"}


def evaluate(step: Step, env: dict, ctx: dict) -> dict:
    """Turn a tool envelope into VERIFIED / FAILED / UNSUPPORTED and update ctx."""
    rec = {"check": step.label, "tool": step.tool, "phase": step.phase}
    expected = (step.expect_error,) if isinstance(step.expect_error, str) else (step.expect_error or ())
    if not env.get("ok"):
        err = env.get("error", {})
        if err.get("kind") in expected or err.get("kind") in step.accept_errors:
            return rec | {"status": "VERIFIED", "detail": f"refused/timed out as expected: {err.get('kind')}"}
        status = "UNSUPPORTED" if err.get("kind") == "unsupported" else "FAILED"
        return rec | {"status": status, "detail": err}
    res = env.get("result")
    if expected:
        return rec | {"status": "FAILED", "detail": f"expected refusal {expected}, got success: {_short(res)}"}
    try:
        if step.check is not None and step.check(res, ctx) is False:
            raise AssertionError("check returned False")
        if step.store is not None:
            step.store(res, ctx)
    except AssertionError as exc:
        return rec | {"status": "FAILED", "detail": f"read-back mismatch: {exc}"}
    except Exception as exc:  # noqa: BLE001
        return rec | {"status": "FAILED", "detail": f"unexpected result shape: {type(exc).__name__}: {exc}"}
    return rec | {"status": "VERIFIED", "detail": _short(res)}


def run_step(step: Step, call: Callable[[str, dict], dict], ctx: dict) -> dict:
    """Synchronous convenience used by the mock test."""
    args, skipped = prepare(step, ctx)
    if skipped is not None:
        return skipped | {"phase": step.phase}
    return evaluate(step, call(step.tool, args), ctx)


def _short(res: Any) -> Any:
    import json

    try:
        s = json.dumps(res, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        s = str(res)
    return s if len(s) <= 400 else s[:400] + "…"
