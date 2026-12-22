"""stdio MCP server for progeCAD Professional.

Tool names follow U-C4N/Autocad-MCP's ``<domain>_<verb>`` vocabulary
(``drawing_new``, ``entity_create_line``, ``dimension_linear`` ...) so clients
that know that server find the same names here, but the implementation is a
separate, progeCAD-only backend (see docs/COVERAGE.md).

Every tool returns ``{"ok": true, "result": ..., "job": {...}}`` or
``{"ok": false, "error": {"kind", "message", "hint_it", "details"}, "job": {...}}``.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import sys
import typing
from typing import Any, Callable, Optional

from mcp.server.fastmcp import FastMCP

from . import __version__
from .backend import ProgeCadBackend
from .config import load
from .errors import CadError
from .jobs import JobLog
from .registry import marked_tools

log = logging.getLogger("progecad_mcp")

Point = list[float]

INSTRUCTIONS = """progeCAD Professional (Italian edition supported) via its IntelliCAD ActiveX API.
Never controls AutoCAD. Writes only into drawings this server created (drawing_new) or opened
from its own work folder, and saves/exports only into that folder. Start with system_status, then
drawing_new. Coordinates are drawing units; angles are degrees; colors are ACI 0..256
(256 = DaLayer/ByLayer). Entities are addressed by handle. Use transaction_begin /
transaction_commit / transaction_rollback around multi-step edits. On a new seat run adapter_probe
once (it measures the API assumptions on a scratch drawing). Every result carries a `job` record."""


def build_server(backend: ProgeCadBackend | None = None, jobs: JobLog | None = None) -> FastMCP:
    settings = load()
    be = backend or ProgeCadBackend(settings)
    jl = jobs or JobLog(be.settings.jobs_file)
    mcp = FastMCP("progecad-mcp", instructions=INSTRUCTIONS)
    try:
        mcp._mcp_server.version = __version__  # serverInfo.version (SDK default is its own version)
    except AttributeError:
        pass

    async def run(tool: str, args: dict[str, Any], fn: Callable[[], Any]) -> dict:
        job = jl.start(tool, args)
        try:
            result = await asyncio.to_thread(fn)
        except CadError as exc:
            out = exc.to_dict()
            out["job"] = jl.finish(job, status="failed", error=out["error"], target=_target(be))
            return out
        except Exception as exc:  # last-resort barrier: never crash the stdio session
            log.exception("unexpected error in %s", tool)
            err = {"kind": "com_error", "message": f"unexpected {type(exc).__name__}: {exc}", "hint_it": "Errore imprevisto."}
            return {"ok": False, "error": err, "job": jl.finish(job, status="failed", error=err, target=_target(be))}
        return {"ok": True, "result": result, "job": jl.finish(job, status="succeeded", target=_target(be), metrics=_metrics(result))}

    # ================================================================ system
    @mcp.tool()
    async def system_status() -> dict:
        """Discover progeCAD (registry, read-only), report whether it runs, its version/edition/language,
        open drawings (names only), the bound drawing, open transaction and adapter profile.
        Never launches progeCAD, never touches AutoCAD."""
        return await run("system_status", {}, lambda: {**be.status(), "server_version": __version__})

    @mcp.tool()
    async def system_launch() -> dict:
        """Attach to a running progeCAD, or start one if PROGECAD_MCP_ALLOW_LAUNCH=1."""
        return await run("system_launch", {}, be.launch)

    @mcp.tool()
    async def system_quit_launched() -> dict:
        """Quit progeCAD only if this server launched it and only session drawings are open (closed unsaved)."""
        return await run("system_quit_launched", {}, be.quit_launched)

    @mcp.tool()
    async def system_get_variable(name: str) -> dict:
        """Read one system variable of the bound drawing (read-only)."""
        return await run("system_get_variable", {"name": name}, lambda: be.system_get_variable(name))

    @mcp.tool()
    async def jobs_recent(limit: int = 20) -> dict:
        """Recent job records of this server session (schema progecad-mcp.job/1), newest last."""
        return {"ok": True, "result": {"jobs": jl.recent(max(1, min(limit, 200))), "jobs_file": str(jl.path), "session_id": jl.session_id}}

    # ================================================================ adapter (API assumptions)
    @mcp.tool()
    async def adapter_get_profile() -> dict:
        """Current API-assumption profile (point creation, angle unit, colour assignment, VARIANT arrays,
        hatch boundary, PDF/export method) and the list of options for each."""
        return await run("adapter_get_profile", {}, be.adapter_get_profile)

    @mcp.tool()
    async def adapter_set_profile(changes: dict, persist: bool = False, verified: bool = False) -> dict:
        """Change assumption settings for every tool at once, e.g. {"angle_unit": "degrees"}.
        persist=true writes adapter_profile.json in the work folder; verified=true only for
        values measured on a live seat (adapter_probe does this for you)."""
        return await run("adapter_set_profile", {"changes": changes, "persist": persist, "verified": verified},
                         lambda: be.adapter_set_profile(changes, persist, verified))

    @mcp.tool()
    async def adapter_probe(apply: bool = False, persist: bool = False, include_exports: bool = True) -> dict:
        """Measure every API assumption on a scratch drawing of its own (closed unsaved afterwards) and
        recommend a profile. apply=true activates it; persist=true also saves it in the work folder."""
        args = {"apply": apply, "persist": persist, "include_exports": include_exports}
        return await run("adapter_probe", args, lambda: be.adapter_probe(apply, persist, include_exports))

    # ================================================================ drawings
    @mcp.tool()
    async def drawing_new() -> dict:
        """Create a new drawing in progeCAD (Documents.Add) and bind it as the writable target."""
        return await run("drawing_new", {}, be.drawing_new)

    @mcp.tool()
    async def drawing_open(path: str, read_only: bool = False) -> dict:
        """Open a .dwg/.dxf from the server's work folder (drawings/) and bind it. Paths outside are refused."""
        return await run("drawing_open", {"path": path, "read_only": read_only}, lambda: be.drawing_open(path, read_only))

    @mcp.tool()
    async def drawing_inspect_active() -> dict:
        """Read-only summary of the drawing currently active in progeCAD (may be a personal drawing).
        Binds it read-only: every write tool refuses until drawing_new/drawing_open/drawing_bind."""
        return await run("drawing_inspect_active", {}, be.drawing_inspect_active)

    @mcp.tool()
    async def drawing_bind(document_id: str) -> dict:
        """Re-bind a drawing this session created/opened earlier, by its document_id."""
        return await run("drawing_bind", {"document_id": document_id}, lambda: be.drawing_bind(document_id))

    @mcp.tool()
    async def drawing_info() -> dict:
        """Bound drawing: identity, entity counts by type and layer, layer names, units sysvars."""
        return await run("drawing_info", {}, be.drawing_info)

    @mcp.tool()
    async def drawing_save_as(name: str, dwg_version: str = "2018", overwrite: bool = False) -> dict:
        """Save the bound drawing as .dwg inside the work folder (bare names go to drawings/).
        Never overwrites a file this server did not produce."""
        return await run("drawing_save_as", {"name": name, "dwg_version": dwg_version, "overwrite": overwrite},
                         lambda: be.drawing_save_as(name, dwg_version, overwrite))

    @mcp.tool()
    async def drawing_save() -> dict:
        """Re-save the bound drawing to the work-folder file it was saved as/opened from."""
        return await run("drawing_save", {}, be.drawing_save)

    @mcp.tool()
    async def drawing_close(document_id: Optional[str] = None) -> dict:
        """Close a session-owned drawing WITHOUT saving. Personal drawings are never closed."""
        return await run("drawing_close", {"document_id": document_id}, lambda: be.drawing_close(document_id))

    @mcp.tool()
    async def drawing_reopen_verify() -> dict:
        """Close the saved bound drawing, reopen it from disk, and compare entity/layer counts."""
        return await run("drawing_reopen_verify", {}, be.drawing_reopen_verify)

    @mcp.tool()
    async def drawing_purge() -> dict:
        """Purge unused layers/blocks/styles from the bound (session-owned) drawing (Document.PurgeAll)."""
        return await run("drawing_purge", {}, be.drawing_purge)

    @mcp.tool()
    async def drawing_export_pdf(name: str, layout: Optional[str] = None, device: Optional[str] = None,
                                 overwrite: bool = False) -> dict:
        """Plot/export the bound drawing (or one layout) to a PDF inside the work folder. device defaults to the
        first plot device whose name contains 'PDF' (see plot_device_list)."""
        args = {"name": name, "layout": layout, "device": device, "overwrite": overwrite}
        return await run("drawing_export_pdf", args, lambda: be.drawing_export_pdf(name, layout, device, overwrite))

    @mcp.tool()
    async def drawing_export_dxf(name: str, overwrite: bool = False) -> dict:
        """Export the bound drawing to DXF inside the work folder (Document.Export)."""
        return await run("drawing_export_dxf", {"name": name, "overwrite": overwrite}, lambda: be.drawing_export_dxf(name, overwrite))

    # ================================================================ layers / linetypes
    @mcp.tool()
    async def layer_list() -> dict:
        """Layers of the bound drawing with on/frozen/locked/color/linetype and the current layer."""
        return await run("layer_list", {}, be.layer_list)

    @mcp.tool()
    async def layer_create(name: str, color: Optional[int] = None, make_current: bool = False,
                           linetype: Optional[str] = None) -> dict:
        """Create (or reuse) a layer; accented Italian names are fine (e.g. 'Quote_Facciata', 'Arredi_àèì')."""
        args = {"name": name, "color": color, "make_current": make_current, "linetype": linetype}
        return await run("layer_create", args, lambda: be.layer_create(name, color, make_current, linetype))

    @mcp.tool()
    async def layer_set_properties(name: str, on: Optional[bool] = None, frozen: Optional[bool] = None,
                                   locked: Optional[bool] = None, color: Optional[int] = None,
                                   linetype: Optional[str] = None) -> dict:
        """Change on/frozen/locked/color/linetype of a layer in the bound drawing."""
        args = {"name": name, "on": on, "frozen": frozen, "locked": locked, "color": color, "linetype": linetype}
        return await run("layer_set_properties", args, lambda: be.layer_set_properties(name, on, frozen, locked, color, linetype))

    @mcp.tool()
    async def layer_set_current(name: str) -> dict:
        """Make a layer current."""
        return await run("layer_set_current", {"name": name}, lambda: be.layer_set_current(name))

    @mcp.tool()
    async def layer_rename(name: str, new_name: str) -> dict:
        """Rename a layer (not layer 0)."""
        return await run("layer_rename", {"name": name, "new_name": new_name}, lambda: be.layer_rename(name, new_name))

    @mcp.tool()
    async def layer_delete(name: str) -> dict:
        """Delete an empty, non-current layer."""
        return await run("layer_delete", {"name": name}, lambda: be.layer_delete(name))

    @mcp.tool()
    async def linetype_list() -> dict:
        """Linetypes loaded in the bound drawing."""
        return await run("linetype_list", {}, be.linetype_list)

    # ================================================================ creation
    @mcp.tool()
    async def entity_create_line(start: Point, end: Point, layer: Optional[str] = None, color: Optional[int] = None) -> dict:
        """Native LINE from start [x,y(,z)] to end."""
        return await run("entity_create_line", {"start": start, "end": end, "layer": layer, "color": color},
                         lambda: be.create_line(start, end, layer, color))

    @mcp.tool()
    async def entity_create_circle(center: Point, radius: float, layer: Optional[str] = None, color: Optional[int] = None) -> dict:
        """Native CIRCLE."""
        return await run("entity_create_circle", {"center": center, "radius": radius, "layer": layer, "color": color},
                         lambda: be.create_circle(center, radius, layer, color))

    @mcp.tool()
    async def entity_create_arc(center: Point, radius: float, start_angle_deg: float, end_angle_deg: float,
                                layer: Optional[str] = None, color: Optional[int] = None) -> dict:
        """Native ARC, counter-clockwise from start to end angle (degrees)."""
        args = {"center": center, "radius": radius, "start_angle_deg": start_angle_deg, "end_angle_deg": end_angle_deg, "layer": layer, "color": color}
        return await run("entity_create_arc", args, lambda: be.create_arc(center, radius, start_angle_deg, end_angle_deg, layer, color))

    @mcp.tool()
    async def entity_create_polyline(points: list[Point], closed: bool = False, layer: Optional[str] = None,
                                     color: Optional[int] = None) -> dict:
        """Native lightweight POLYLINE through 2D vertices."""
        args = {"points": points, "closed": closed, "layer": layer, "color": color}
        return await run("entity_create_polyline", args, lambda: be.create_polyline(points, closed, layer, color))

    @mcp.tool()
    async def entity_create_rectangle(corner1: Point, corner2: Point, layer: Optional[str] = None, color: Optional[int] = None) -> dict:
        """Closed lightweight polyline rectangle from two opposite corners."""
        args = {"corner1": corner1, "corner2": corner2, "layer": layer, "color": color}
        return await run("entity_create_rectangle", args, lambda: be.create_rectangle(corner1, corner2, layer, color))

    @mcp.tool()
    async def entity_create_point(location: Point, layer: Optional[str] = None, color: Optional[int] = None) -> dict:
        """Native POINT entity."""
        return await run("entity_create_point", {"location": location, "layer": layer, "color": color},
                         lambda: be.create_point(location, layer, color))

    @mcp.tool()
    async def entity_create_text(text: str, insertion: Point, height: float, rotation_deg: float = 0.0,
                                 layer: Optional[str] = None, color: Optional[int] = None) -> dict:
        """Single-line TEXT (Unicode, Italian accents OK)."""
        args = {"text": text, "insertion": insertion, "height": height, "rotation_deg": rotation_deg, "layer": layer, "color": color}
        return await run("entity_create_text", args, lambda: be.create_text(text, insertion, height, rotation_deg, layer, color))

    @mcp.tool()
    async def entity_create_mtext(text: str, insertion: Point, width: float, height: Optional[float] = None,
                                  layer: Optional[str] = None, color: Optional[int] = None) -> dict:
        """Multiline MTEXT in a box of the given width."""
        args = {"text": text, "insertion": insertion, "width": width, "height": height, "layer": layer, "color": color}
        return await run("entity_create_mtext", args, lambda: be.create_mtext(text, insertion, width, height, layer, color))

    @mcp.tool()
    async def entity_create_hatch(boundary_handles: Optional[list[str]] = None, points: Optional[list[Point]] = None,
                                  pattern: str = "ANSI31", scale: float = 1.0, angle_deg: float = 0.0,
                                  associative: bool = True, layer: Optional[str] = None, color: Optional[int] = None,
                                  keep_boundary: bool = True) -> dict:
        """Native HATCH from closed boundary entities (boundary_handles) or a polygon (points; a closed
        polyline boundary is created). Patterns: ANSI31, SOLID, AR-CONC, AR-B816, ... (predefined)."""
        args = {"boundary_handles": boundary_handles, "points": points, "pattern": pattern, "scale": scale, "angle_deg": angle_deg,
                "associative": associative, "layer": layer, "color": color, "keep_boundary": keep_boundary}
        return await run("entity_create_hatch", args, lambda: be.hatch_create(boundary_handles, points, pattern, scale, angle_deg,
                                                                              associative, layer, color, keep_boundary))

    @mcp.tool()
    async def hatch_edit(handle: str, pattern: Optional[str] = None, scale: Optional[float] = None,
                         angle_deg: Optional[float] = None) -> dict:
        """Change a hatch's pattern, scale or angle."""
        args = {"handle": handle, "pattern": pattern, "scale": scale, "angle_deg": angle_deg}
        return await run("hatch_edit", args, lambda: be.hatch_edit(handle, pattern, scale, angle_deg))

    # ================================================================ dimensions
    @mcp.tool()
    async def dimension_linear(p1: Point, p2: Point, dim_line_location: Point, rotation_deg: float = 0.0,
                               layer: Optional[str] = None, color: Optional[int] = None) -> dict:
        """Rotated linear dimension (AddDimRotated); rotation 0 = horizontal, 90 = vertical."""
        args = {"p1": p1, "p2": p2, "dim_line_location": dim_line_location, "rotation_deg": rotation_deg, "layer": layer, "color": color}
        return await run("dimension_linear", args, lambda: be.dim_linear(p1, p2, dim_line_location, rotation_deg, layer, color))

    @mcp.tool()
    async def dimension_aligned(p1: Point, p2: Point, text_location: Point, layer: Optional[str] = None,
                                color: Optional[int] = None) -> dict:
        """Aligned dimension (AddDimAligned)."""
        args = {"p1": p1, "p2": p2, "text_location": text_location, "layer": layer, "color": color}
        return await run("dimension_aligned", args, lambda: be.dim_aligned(p1, p2, text_location, layer, color))

    @mcp.tool()
    async def dimension_angular(vertex: Point, first_point: Point, second_point: Point, text_location: Point,
                                layer: Optional[str] = None, color: Optional[int] = None) -> dict:
        """Angular dimension (AddDimAngular)."""
        args = {"vertex": vertex, "first_point": first_point, "second_point": second_point, "text_location": text_location, "layer": layer, "color": color}
        return await run("dimension_angular", args, lambda: be.dim_angular(vertex, first_point, second_point, text_location, layer, color))

    @mcp.tool()
    async def dimension_radius(center: Point, chord_point: Point, leader_length: float = 0.0,
                               layer: Optional[str] = None, color: Optional[int] = None) -> dict:
        """Radius dimension (AddDimRadial)."""
        args = {"center": center, "chord_point": chord_point, "leader_length": leader_length, "layer": layer, "color": color}
        return await run("dimension_radius", args, lambda: be.dim_radial(center, chord_point, leader_length, layer, color))

    @mcp.tool()
    async def dimension_diameter(chord_point: Point, far_chord_point: Point, leader_length: float = 0.0,
                                 layer: Optional[str] = None, color: Optional[int] = None) -> dict:
        """Diameter dimension (AddDimDiametric)."""
        args = {"chord_point": chord_point, "far_chord_point": far_chord_point, "leader_length": leader_length, "layer": layer, "color": color}
        return await run("dimension_diameter", args, lambda: be.dim_diametric(chord_point, far_chord_point, leader_length, layer, color))

    # ================================================================ query / properties
    @mcp.tool()
    async def entity_list(layer: Optional[str] = None, entity_type: Optional[str] = None, limit: int = 200) -> dict:
        """List model-space entities (handle, type, layer, color) of the bound drawing, optionally filtered."""
        args = {"layer": layer, "entity_type": entity_type, "limit": limit}
        return await run("entity_list", args, lambda: be.entity_list(layer, entity_type, limit))

    @mcp.tool()
    async def entity_get(handle: str) -> dict:
        """Properties and geometry of one entity by handle (points, radius, angles in degrees, text, vertices ...)."""
        return await run("entity_get", {"handle": handle}, lambda: be.entity_get(handle))

    @mcp.tool()
    async def entity_set_properties(handle: str, layer: Optional[str] = None, color: Optional[int] = None,
                                    linetype: Optional[str] = None, lineweight: Optional[int] = None) -> dict:
        """Set layer, ACI color, linetype and/or lineweight (hundredths of mm, -1 ByLayer) of an entity."""
        args = {"handle": handle, "layer": layer, "color": color, "linetype": linetype, "lineweight": lineweight}
        return await run("entity_set_properties", args, lambda: be.entity_set_properties(handle, layer, color, linetype, lineweight))

    @mcp.tool()
    async def entity_edit_text(handle: str, text: Optional[str] = None, height: Optional[float] = None,
                               rotation_deg: Optional[float] = None) -> dict:
        """Change the string, height or rotation of a TEXT/MTEXT/attribute."""
        args = {"handle": handle, "text": text, "height": height, "rotation_deg": rotation_deg}
        return await run("entity_edit_text", args, lambda: be.entity_edit_text(handle, text, height, rotation_deg))

    @mcp.tool()
    async def text_find_replace(find: str, replace: str, layer: Optional[str] = None, match_case: bool = True) -> dict:
        """Find and replace in every model-space TEXT/MTEXT of the bound drawing."""
        args = {"find": find, "replace": replace, "layer": layer, "match_case": match_case}
        return await run("text_find_replace", args, lambda: be.text_find_replace(find, replace, layer, match_case))

    @mcp.tool()
    async def analysis_bounding_box(handles: list[str]) -> dict:
        """Combined and per-entity bounding boxes (GetBoundingBox)."""
        return await run("analysis_bounding_box", {"handles": handles}, lambda: be.entity_bounding_box(handles))

    @mcp.tool()
    async def selection_window(corner1: Point, corner2: Point, crossing: bool = False, layer: Optional[str] = None,
                               limit: int = 500) -> dict:
        """Entities whose bounding box lies inside the window (crossing=true: touching it)."""
        args = {"corner1": corner1, "corner2": corner2, "crossing": crossing, "layer": layer, "limit": limit}
        return await run("selection_window", args, lambda: be.selection_window(corner1, corner2, crossing, layer, limit))

    # ================================================================ modify
    @mcp.tool()
    async def entity_move(handles: list[str], from_point: Point, to_point: Point) -> dict:
        """Move entities by the vector from_point -> to_point."""
        args = {"handles": handles, "from_point": from_point, "to_point": to_point}
        return await run("entity_move", args, lambda: be.entity_move(handles, from_point, to_point))

    @mcp.tool()
    async def entity_copy(handles: list[str], from_point: Point, to_point: Point) -> dict:
        """Copy entities by the vector from_point -> to_point; returns the new handles."""
        args = {"handles": handles, "from_point": from_point, "to_point": to_point}
        return await run("entity_copy", args, lambda: be.entity_copy(handles, from_point, to_point))

    @mcp.tool()
    async def entity_rotate(handles: list[str], base_point: Point, angle_deg: float) -> dict:
        """Rotate entities about base_point (degrees, counter-clockwise)."""
        args = {"handles": handles, "base_point": base_point, "angle_deg": angle_deg}
        return await run("entity_rotate", args, lambda: be.entity_rotate(handles, base_point, angle_deg))

    @mcp.tool()
    async def entity_scale(handles: list[str], base_point: Point, factor: float) -> dict:
        """Scale entities about base_point."""
        args = {"handles": handles, "base_point": base_point, "factor": factor}
        return await run("entity_scale", args, lambda: be.entity_scale(handles, base_point, factor))

    @mcp.tool()
    async def entity_mirror(handles: list[str], axis_point1: Point, axis_point2: Point, keep_original: bool = True) -> dict:
        """Mirror entities across the axis; keep_original=false deletes the sources."""
        args = {"handles": handles, "axis_point1": axis_point1, "axis_point2": axis_point2, "keep_original": keep_original}
        return await run("entity_mirror", args, lambda: be.entity_mirror(handles, axis_point1, axis_point2, keep_original))

    @mcp.tool()
    async def entity_offset(handle: str, distance: float) -> dict:
        """Offset a line/arc/circle/polyline; the sign of distance picks the side (Entity.Offset)."""
        return await run("entity_offset", {"handle": handle, "distance": distance}, lambda: be.entity_offset(handle, distance))

    @mcp.tool()
    async def entity_trim(handle: str, cutting_handles: list[str], pick_point: Point) -> dict:
        """Trim a LINE, ARC, CIRCLE or LWPOLYLINE at its intersections with cutting_handles, removing the part around pick_point."""
        args = {"handle": handle, "cutting_handles": cutting_handles, "pick_point": pick_point}
        return await run("entity_trim", args, lambda: be.entity_trim(handle, cutting_handles, pick_point))

    @mcp.tool()
    async def entity_extend(handle: str, boundary_handles: list[str], end: str = "auto", pick_point: Optional[Point] = None) -> dict:
        """Extend a LINE, ARC or LWPOLYLINE end ('start'/'end', or 'auto' = end nearest pick_point) to the nearest boundary."""
        args = {"handle": handle, "boundary_handles": boundary_handles, "end": end, "pick_point": pick_point}
        return await run("entity_extend", args, lambda: be.entity_extend(handle, boundary_handles, end, pick_point))

    @mcp.tool()
    async def entity_fillet(handle1: str, handle2: Optional[str] = None, radius: float = 0.0,
                            pick_point1: Optional[Point] = None, pick_point2: Optional[Point] = None,
                            layer: Optional[str] = None, vertex_index: Optional[int] = None) -> dict:
        """Fillet two LINEs (radius=0 sharp corner) or fillet vertices of an LWPOLYLINE (when handle2 is omitted or equals handle1)."""
        args = {"handle1": handle1, "handle2": handle2, "radius": radius, "pick_point1": pick_point1,
                "pick_point2": pick_point2, "layer": layer, "vertex_index": vertex_index}
        return await run("entity_fillet", args,
                         lambda: be.entity_fillet(handle1, handle2, radius, pick_point1, pick_point2, layer, vertex_index))

    @mcp.tool()
    async def entity_chamfer(handle1: str, handle2: Optional[str] = None, distance1: float = 1.0,
                             distance2: Optional[float] = None, pick_point1: Optional[Point] = None,
                             pick_point2: Optional[Point] = None, vertex_index: Optional[int] = None) -> dict:
        """Chamfer two LINEs or chamfer vertices of an LWPOLYLINE (when handle2 is omitted or equals handle1)."""
        args = {"handle1": handle1, "handle2": handle2, "distance1": distance1, "distance2": distance2,
                "pick_point1": pick_point1, "pick_point2": pick_point2, "vertex_index": vertex_index}
        return await run("entity_chamfer", args,
                         lambda: be.entity_chamfer(handle1, handle2, distance1, distance2, pick_point1, pick_point2, vertex_index))

    @mcp.tool()
    async def entity_array_rectangular(handle: str, rows: int, columns: int, row_spacing: float, column_spacing: float) -> dict:
        """Rectangular array of one entity."""
        args = {"handle": handle, "rows": rows, "columns": columns, "row_spacing": row_spacing, "column_spacing": column_spacing}
        return await run("entity_array_rectangular", args, lambda: be.entity_array_rectangular(handle, rows, columns, row_spacing, column_spacing))

    @mcp.tool()
    async def entity_array_polar(handle: str, count: int, center: Point, fill_angle_deg: float = 360.0, rotate_items: bool = True) -> dict:
        """Polar array of one entity (count includes the original)."""
        args = {"handle": handle, "count": count, "center": center, "fill_angle_deg": fill_angle_deg, "rotate_items": rotate_items}
        return await run("entity_array_polar", args, lambda: be.entity_array_polar(handle, count, center, fill_angle_deg, rotate_items))

    @mcp.tool()
    async def entity_delete(handle: str) -> dict:
        """Erase one entity (bound, writable drawing only)."""
        return await run("entity_delete", {"handle": handle}, lambda: be.entity_delete(handle))

    @mcp.tool()
    async def entity_delete_many(handles: list[str]) -> dict:
        """Erase several entities; all handles must exist or nothing is erased."""
        return await run("entity_delete_many", {"handles": handles}, lambda: be.entity_delete_many(handles))

    # ================================================================ blocks
    @mcp.tool()
    async def block_list(include_layouts: bool = False) -> dict:
        """Block definitions with entity counts and model-space reference counts."""
        return await run("block_list", {"include_layouts": include_layouts}, lambda: be.block_list(include_layouts))

    @mcp.tool()
    async def block_define(name: str, base_point: Point, items: list[dict], replace: bool = False) -> dict:
        """Define a block from geometry items: {kind: line|circle|arc|polyline|rectangle|point|text|mtext|attribute, ...same
        arguments as the entity tools...}. Attribute items: {kind: attribute, tag, prompt, default, insertion, height,
        mode: normal|invisible|constant|verify|preset}. Coordinates are relative to the block origin."""
        args = {"name": name, "base_point": base_point, "items": items, "replace": replace}
        return await run("block_define", args, lambda: be.block_define(name, base_point, items, replace))

    @mcp.tool()
    async def block_create_from_entities(name: str, base_point: Point, handles: list[str], delete_originals: bool = False) -> dict:
        """Define a block from existing entities (Block.AddItems)."""
        args = {"name": name, "base_point": base_point, "handles": handles, "delete_originals": delete_originals}
        return await run("block_create_from_entities", args, lambda: be.block_create_from_entities(name, base_point, handles, delete_originals))

    @mcp.tool()
    async def block_insert(name: str, insertion: Point, scale: float = 1.0, rotation_deg: float = 0.0,
                           attributes: Optional[dict[str, str]] = None, layer: Optional[str] = None,
                           color: Optional[int] = None) -> dict:
        """Insert a block reference; attributes {TAG: value} are filled in."""
        args = {"name": name, "insertion": insertion, "scale": scale, "rotation_deg": rotation_deg, "attributes": attributes,
                "layer": layer, "color": color}
        return await run("block_insert", args, lambda: be.block_insert(name, insertion, scale, rotation_deg, attributes, layer, color))

    @mcp.tool()
    async def block_get_attributes(handle: str) -> dict:
        """Attribute values {TAG: value} of a block reference."""
        return await run("block_get_attributes", {"handle": handle}, lambda: be.block_get_attributes(handle))

    @mcp.tool()
    async def block_set_attributes(handle: str, values: dict[str, str]) -> dict:
        """Set attribute values {TAG: value} on a block reference."""
        return await run("block_set_attributes", {"handle": handle, "values": values}, lambda: be.block_set_attributes(handle, values))

    @mcp.tool()
    async def block_explode(handle: str, delete_original: bool = True) -> dict:
        """Explode a block reference into its entities."""
        return await run("block_explode", {"handle": handle, "delete_original": delete_original},
                         lambda: be.block_explode(handle, delete_original))

    @mcp.tool()
    async def block_find_references(name: str) -> dict:
        """All model-space references of a block with insertion points and attributes."""
        return await run("block_find_references", {"name": name}, lambda: be.block_find_references(name))

    # ================================================================ layouts / plotting
    @mcp.tool()
    async def layout_list() -> dict:
        """Layouts (Model + paper) with device/media and the active one."""
        return await run("layout_list", {}, be.layout_list)

    @mcp.tool()
    async def layout_create(name: str, make_current: bool = False) -> dict:
        """Create a paper layout (e.g. 'Tav01_Pianta')."""
        return await run("layout_create", {"name": name, "make_current": make_current}, lambda: be.layout_create(name, make_current))

    @mcp.tool()
    async def layout_set_current(name: str) -> dict:
        """Activate a layout (or 'Model')."""
        return await run("layout_set_current", {"name": name}, lambda: be.layout_set_current(name))

    @mcp.tool()
    async def layout_rename(name: str, new_name: str) -> dict:
        """Rename a paper layout."""
        return await run("layout_rename", {"name": name, "new_name": new_name}, lambda: be.layout_rename(name, new_name))

    @mcp.tool()
    async def layout_delete(name: str) -> dict:
        """Delete a paper layout (one paper layout always remains)."""
        return await run("layout_delete", {"name": name}, lambda: be.layout_delete(name))

    @mcp.tool()
    async def viewport_create(layout: str, center: Point, width: float, height: float, scale: Optional[float] = None,
                              lock: bool = False) -> dict:
        """Paper-space viewport on a layout; scale is paper/model (1:50 -> 0.02)."""
        args = {"layout": layout, "center": center, "width": width, "height": height, "scale": scale, "lock": lock}
        return await run("viewport_create", args, lambda: be.viewport_create(layout, center, width, height, scale, lock))

    @mcp.tool()
    async def viewport_list(layout: str) -> dict:
        """Viewports on a layout with scale, size and lock state."""
        return await run("viewport_list", {"layout": layout}, lambda: be.viewport_list(layout))

    @mcp.tool()
    async def viewport_set_scale(handle: str, scale: float) -> dict:
        """Set a viewport's scale (paper/model, 1:100 -> 0.01)."""
        return await run("viewport_set_scale", {"handle": handle, "scale": scale}, lambda: be.viewport_set(handle, scale=scale))

    @mcp.tool()
    async def viewport_lock(handle: str, locked: bool = True) -> dict:
        """Lock or unlock a viewport's display."""
        return await run("viewport_lock", {"handle": handle, "locked": locked}, lambda: be.viewport_set(handle, lock=locked))

    @mcp.tool()
    async def plot_device_list(layout: Optional[str] = None) -> dict:
        """Plot devices, paper sizes and plot-style tables available to a layout (PDF candidates flagged)."""
        return await run("plot_device_list", {"layout": layout}, lambda: be.plot_device_list(layout))

    @mcp.tool()
    async def page_setup_apply(layout: str, device: Optional[str] = None, media: Optional[str] = None,
                               style_sheet: Optional[str] = None, center: Optional[bool] = None,
                               plot_with_lineweights: Optional[bool] = None) -> dict:
        """Set a layout's plot device, paper size (canonical media name), CTB/STB, centring and lineweights."""
        args = {"layout": layout, "device": device, "media": media, "style_sheet": style_sheet, "center": center,
                "plot_with_lineweights": plot_with_lineweights}
        return await run("page_setup_apply", args, lambda: be.page_setup_apply(layout, device, media, style_sheet, center, plot_with_lineweights))

    # ================================================================ transactions / batch
    @mcp.tool()
    async def transaction_begin(label: str = "") -> dict:
        """Start a rollback-able transaction on the bound drawing (one undo group). Save/close/export are
        refused until commit or rollback."""
        return await run("transaction_begin", {"label": label}, lambda: be.transaction_begin(label))

    @mcp.tool()
    async def transaction_commit() -> dict:
        """Keep every change made since transaction_begin."""
        return await run("transaction_commit", {}, be.transaction_commit)

    @mcp.tool()
    async def transaction_rollback() -> dict:
        """Undo every change made since transaction_begin (created entities removed, modified ones restored
        under new handles, deleted ones restored, created layers/blocks/layouts removed)."""
        return await run("transaction_rollback", {}, be.transaction_rollback)

    @mcp.tool()
    async def transaction_status() -> dict:
        """The open transaction, if any."""
        return await run("transaction_status", {}, be.transaction_status)

    @mcp.tool()
    async def batch_execute(operations: list[dict], stop_on_error: bool = True, dry_run: bool = False) -> dict:
        """Run many operations in one call. Each item: {"op": <line|circle|arc|polyline|rectangle|point|text|mtext|
        dim_aligned|dim_linear|dim_radial|dim_diametric|dim_angular|layer|hatch|block_insert|move|copy|rotate|offset|delete>,
        ...same arguments as the single tool}. Every item is validated before any runs; dry_run=true validates only.
        Not atomic by itself: wrap in transaction_begin/rollback for all-or-nothing."""
        return await run("batch_execute", {"operations": operations, "stop_on_error": stop_on_error, "dry_run": dry_run},
                         lambda: be.batch(operations, stop_on_error, dry_run))

    # ================================================================ declarative @tool packs (registry.py)
    for tname, (mname, _meta) in marked_tools(type(be)).items():
        _register_marked(mcp, run, be, tname, mname)

    mcp._progecad_backend = be  # for tests
    mcp._progecad_jobs = jl
    return mcp


def _register_marked(mcp: FastMCP, run: Callable, be: ProgeCadBackend, tool_name: str, meth_name: str) -> None:
    raw_fn = getattr(type(be), meth_name)
    meth = getattr(be, meth_name)
    try:
        hints = typing.get_type_hints(raw_fn)
    except Exception:
        hints = {}
    orig_sig = inspect.signature(meth)
    new_params = []
    ann: dict[str, Any] = {}
    for p in orig_sig.parameters.values():
        tp = hints.get(p.name, Any if p.annotation is inspect.Parameter.empty else p.annotation)
        new_params.append(p.replace(annotation=tp))
        ann[p.name] = tp
    ann["return"] = dict
    new_sig = orig_sig.replace(parameters=new_params, return_annotation=dict)

    async def _wrapper(**kwargs: Any) -> dict:
        return await run(tool_name, kwargs, lambda: meth(**kwargs))

    _wrapper.__name__ = tool_name
    _wrapper.__doc__ = inspect.getdoc(raw_fn) or tool_name
    _wrapper.__signature__ = new_sig  # type: ignore[attr-defined]
    _wrapper.__annotations__ = ann
    mcp.tool(name=tool_name)(_wrapper)


def _target(be: ProgeCadBackend) -> dict | None:
    b = be.binding
    out = {"progid": be.candidate.progid if be.candidate else None,
           "app_version": be.app_info.get("version") if be.app_info else None,
           "adapter_verified": be.ad.profile.verified}
    if b is not None:
        out.update(document_id=b.doc_id, document=b.name, writable=b.writable, origin=b.origin)
    if be.tx is not None:
        out["transaction"] = be.tx["id"]
    return out


def _metrics(result: Any) -> dict | None:
    if not isinstance(result, dict):
        return None
    m = {}
    for k in ("entity_count", "executed", "succeeded", "failed", "bytes", "match", "returned", "matched", "count"):
        if k in result:
            m[k] = result[k]
    if isinstance(result.get("summary"), dict):
        m["entity_count"] = result["summary"].get("entity_count")
    if "handle" in result:
        m["handle"] = result["handle"]
    if "new_handles" in result:
        m["new_handles"] = len(result["new_handles"])
    return m or None


def main() -> None:
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)  # stdout belongs to the MCP protocol
    build_server().run("stdio")


if __name__ == "__main__":
    main()
