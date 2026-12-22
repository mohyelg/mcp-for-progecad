# MCP server for progeCAD (unofficial)

**Installing with an AI assistant? Give it [INSTALL_FOR_AI.md](INSTALL_FOR_AI.md).**

> **Beta.** All 236 tools were tested live on progeCAD 2026 Professional ITA before the code was packaged for release.
> The live retest of this packaged version is still pending. Work on copies of your drawings, and please report problems.

Lets an AI assistant draw, edit, check and export drawings in progeCAD Professional on your own Windows PC,
through the Model Context Protocol (MCP) and progeCAD's COM automation.

> This is an independent, unofficial project. It is not affiliated with, endorsed by or supported by ProgeSOFT.
> progeCAD is a trademark of ProgeSOFT. It requires your own licensed copy of progeCAD Professional; no progeCAD
> file is included. Tested on progeCAD 2026 Professional ITA.

## Requirements

- Windows 10 or 11
- progeCAD **Professional**, licensed, with the USB key inserted or the licence active
- Python 3.10 or newer, or [uv](https://docs.astral.sh/uv/), which can install Python for you
- An MCP client such as Claude Desktop, Claude Code, Codex, Cursor or VS Code

progeCAD's free editions are not supported. Their licence does not allow other programs to call them.

## Quick install

```powershell
uv tool install git+https://github.com/mohyelg/mcp-for-progecad
progecad-mcp --doctor
```

Or run it without installing: `uvx --from git+https://github.com/mohyelg/mcp-for-progecad progecad-mcp --doctor`.
With pip: `pip install git+https://github.com/mohyelg/mcp-for-progecad`. The `git+` form needs Git installed.

Then add the server to your MCP client:

```json
{ "mcpServers": { "progecad": { "command": "progecad-mcp" } } }
```

If the client cannot find the command, use the full path that `where.exe progecad-mcp` prints.
Client-specific steps are in [INSTALL_FOR_AI.md](INSTALL_FOR_AI.md#7-add-the-server-to-the-mcp-client).

Start progeCAD, restart the client, and try: *"Check the progeCAD status, then create a new drawing with a
100 x 50 rectangle and dimension it."*

## Tools

236 tools in these groups:

| Group | Tools | Examples |
|---|---:|---|
| System, adapter, advanced mode | 13 | status, launch, variables, adapter probe |
| Drawings, properties, templates | 22 | new, open, save as, purge, audit, DXF and PDF export |
| Layers and linetypes | 14 | create, properties, isolate, merge, layer states |
| Create and dimension | 26 | lines, arcs, polylines, text, tables, leaders, hatches, dimensions |
| Query and measure | 15 | list, select, distance, area, intersections, data extraction |
| Modify | 20 | move, copy, offset, array, trim, extend, fillet, chamfer |
| Blocks, hatches, references | 12 | define, insert, attributes, external references, images |
| Layouts and plotting | 15 | layouts, viewports, page setup, batch plot |
| Styles | 9 | dimension, text and multileader styles |
| Views and interaction | 13 | zoom, screenshot, named views, UCS, ask the user to pick |
| 3D solids | 5 | box, cylinder, extrude, revolve, boolean |
| Transactions and batch | 5 | begin, commit, roll back, batch |
| Workflow and checks | 14 | preflight, topology check, drawing diff, delivery package |
| Architecture | 12 | walls, openings, stairs, rooms, schedules, grids |
| Sheets | 8 | frames, title blocks, revisions, balloons, bill of materials |
| Mechanical | 21 | gears, keyways, hole patterns, welds, tolerances |
| Process and plant diagrams | 12 | symbols, lines, instrument lists, takeoffs |

The names follow [U-C4N/Autocad-MCP](https://github.com/U-C4N/Autocad-MCP). [docs/COVERAGE.md](docs/COVERAGE.md) compares the two.

## Safety

- **One drawing at a time.** The server writes only to the drawing it is bound to, even if you switch tabs in progeCAD.
- **Your drawings are not changed.** It can write only to drawings it created, or opened from its own work folder. It can look at your active drawing read-only.
- **It saves only in the work folder** and never overwrites a file it did not make. To work on one of your drawings, copy it into `drawings` in the work folder.
- **No raw commands or AutoLISP by default.** Advanced mode is opt-in and can bypass these limits. See [SECURITY.md](SECURITY.md).
- **It never controls AutoCAD**, even if AutoCAD is running.

## Settings

Set these as environment variables in the MCP client's server entry.

| Variable | Default | Meaning |
|---|---|---|
| `PROGECAD_MCP_WORKDIR` | `%LOCALAPPDATA%\progecad-mcp` | work folder: drawings, job log, adapter profile |
| `PROGECAD_MCP_ALLOW_LAUNCH` | `0` | `1` lets the server start progeCAD |
| `PROGECAD_MCP_ADVANCED` | `0` | `1` enables raw commands and AutoLISP |
| `PROGECAD_MCP_CALL_TIMEOUT` | `60` | seconds allowed for one operation |
| `PROGECAD_MCP_CALL_DELAY_MS` | `0` | pause between COM calls; try `30` if progeCAD is unstable |
| `PROGECAD_MCP_LAUNCH_TIMEOUT` | `120` | seconds to wait for progeCAD to start |
| `PROGECAD_MCP_PROGID` | automatic | choose one progeCAD version, e.g. `Icad.Application.26.0.x64` |
| `PROGECAD_MCP_ADAPTER_PROFILE` | in the work folder | another adapter profile file |
| `PROGECAD_MCP_SHIPPED_PROFILE` | `1` | `0` ignores the shipped default profile |

## Adapter profile

progeCAD versions differ in which COM members work, so each operation has fallback routes. The shipped profile was
measured on progeCAD 2026 Professional ITA. On another version, run `progecad-mcp validate --persist-profile` once with
progeCAD open. It uses disposable drawings. Details: [docs/ADAPTER_PROFILE.md](docs/ADAPTER_PROFILE.md).

## Known limits

On progeCAD 2026 Professional ITA:

- Gradient hatches become solid hatches.
- Wipeouts need advanced mode. Without it you get a solid mask and a frame.
- Trim, extend, fillet and chamfer are computed by the server and work on lines, arcs, circles and lightweight polylines only.
- Undo and redo are replaced by transactions.
- progeCAD's own preferences can be read but not changed.
- progeCAD can be unstable under automation. After a crash the server reconnects when progeCAD is open again and returns to the last drawing it saved. Unsaved work is lost, so ask for a save at each milestone.

Other versions and languages are untested. Please report what you find.

## Italian version

- Error messages carry an Italian hint (`hint_it`).
- Advanced mode translates common Italian command names to the international `_NAME` form.
- progeCAD's Italian dialogs for USB key, generated file and missing images are recognised.
- The current layer colour and linetype are called `DaLayer` in progeCAD ITA and `ByLayer` in the English version.

## Troubleshooting

Run `progecad-mcp --doctor` first. It changes nothing except creating the work folder.

| Problem | What to do |
|---|---|
| "Per favore inserisci la chiave USB", or another licence dialog | Insert the USB key or activate the licence, restart progeCAD, run the doctor again. |
| `TYPE_E_LIBNOTREGISTERED`, 0x8002801D, "Libreria non registrata" | See [Type library](#type-library). |
| "progeCAD is not running" | Start progeCAD, or set `PROGECAD_MCP_ALLOW_LAUNCH=1`. |
| "busy" | Finish or cancel the current command in progeCAD with Esc. |
| progeCAD crashes | Open it again and continue. Set `PROGECAD_MCP_CALL_DELAY_MS=30`. |
| progeCAD runs as administrator and is not found | Run progeCAD and the MCP client at the same privilege level. |

### Type library

On some PCs the installer registers progeCAD's COM class but not its automation library, so every call fails.
This command registers the `IcadAuto.dll` already in your progeCAD folder, for your Windows user only and without
administrator rights:

```powershell
progecad-mcp register-typelib --dry-run   # show what would change
progecad-mcp register-typelib             # asks before changing anything
progecad-mcp unregister-typelib           # undo
```

It never runs by itself. The vendor alternative is `RegCAD.exe` in the progeCAD folder, which this project has not tested.

## Uninstall

```powershell
progecad-mcp unregister-typelib   # first, and only if you used register-typelib
uv tool uninstall progecad-mcp    # or: pip uninstall progecad-mcp
```

Remove the `progecad` entry from your MCP client. The work folder `%LOCALAPPDATA%\progecad-mcp` holds drawings the
server made; check it before you delete it.

## Development

`scripts\setup.ps1` creates `.venv`, installs the package and runs the offline tests, which do not need progeCAD.
See [docs/VALIDATION.md](docs/VALIDATION.md) and [docs/API_NOTES.md](docs/API_NOTES.md).

## Licence

MIT, see [LICENSE](LICENSE). One file comes from U-C4N/Autocad-MCP, also MIT: see [third_party/NOTICES.md](third_party/NOTICES.md).

AutoCAD is a trademark of Autodesk, Inc. IntelliCAD is a trademark of the IntelliCAD Technology Consortium.
