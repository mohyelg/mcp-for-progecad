# Install guide for AI agents

You are installing an unofficial MCP server that controls progeCAD Professional on the user's Windows PC.
Follow the steps in order. Commands are for PowerShell.

**Rules**

- Ask the user before you: install uv or Python, register the type library, start progeCAD, run the live validation, or edit any MCP client configuration.
- Never enable advanced mode (`PROGECAD_MCP_ADVANCED=1`) unless the user asks for it.
- Never open, move or change the user's own drawings.
- Do not download progeCAD files from anywhere, and do not try to get around a licence dialog.
- Stop and explain if a check fails and the fix is not listed here.

## 1. Check Windows

```powershell
[Environment]::OSVersion.VersionString
```

Not Windows: stop. The server cannot work.

## 2. Find progeCAD and confirm it is Professional

```powershell
$id = (Get-ItemProperty 'Registry::HKEY_CLASSES_ROOT\Icad.Application\CurVer' -ErrorAction SilentlyContinue).'(default)'
$clsid = (Get-ItemProperty "Registry::HKEY_CLASSES_ROOT\$id\CLSID" -ErrorAction SilentlyContinue).'(default)'
$id; (Get-ItemProperty "Registry::HKEY_CLASSES_ROOT\CLSID\$clsid\LocalServer32" -ErrorAction SilentlyContinue).'(default)'
Get-ChildItem Registry::HKEY_CLASSES_ROOT -Name | Where-Object { $_ -like 'progeCAD.dwg.drawing.*' }
```

Expect an `Icad.Application.<version>` name, a path ending in `pcad.exe`, and a name containing `.PRO.`, for example
`progeCAD.dwg.drawing.26.PRO.ITA.x64`.

- Nothing found: progeCAD is not installed or needs repair. Stop and tell the user.
- Another edition: stop. Only Professional is supported, and the vendor's licence forbids calling its free editions from other programs.
- No edition shown: ask the user to confirm it is Professional.

## 3. Check uv or Python

```powershell
uv --version
py -3 --version
git --version
```

- uv found: use it.
- No uv, but Python 3.10 or newer: use pip in step 4.
- Neither: ask the user, then install uv with `winget install --id=astral-sh.uv -e`, and open a new terminal.
- No Git: use the `.zip` address in step 4.

## 4. Install the package

```powershell
uv tool install git+https://github.com/mohyelg/mcp-for-progecad
```

Without Git: `uv tool install https://github.com/mohyelg/mcp-for-progecad/archive/refs/heads/main.zip`

With Python only: `py -3 -m pip install --user git+https://github.com/mohyelg/mcp-for-progecad`

Find the program and keep the full path for step 7:

```powershell
where.exe progecad-mcp
```

If it is not found, run `uv tool dir --bin` and look there. With pip, use `py` as the command and `-m progecad_mcp` as arguments.

## 5. Run the doctor

Ask the user to start progeCAD with the USB key inserted or the licence active. Then:

```powershell
progecad-mcp --doctor
```

Add `--json` for structured output. Exit code 0 means no blocking problem. `SKIP` means not checked, not passed.

| Check | If it fails |
|---|---|
| `com_class` | progeCAD needs repair with its installer. |
| `edition` | Not Professional: stop. |
| `type_library` | Go to step 6. |
| `licence` | A licence or USB-key dialog is open, or progeCAD is busy. Ask the user to fix it in progeCAD, then run the doctor again. |
| `licence` is `SKIP` | progeCAD is not running. Ask the user to start it. |
| `work_folder` | Choose another folder with `PROGECAD_MCP_WORKDIR`. |

`adapter_profile: WARN` is normal on a new installation.

## 6. Type library, only if the doctor reports it, and only with consent

Tell the user, in your own words:

> progeCAD's automation library is not registered on this PC. I can register the file that is already in your
> progeCAD folder. It affects only your Windows user, needs no administrator rights, and can be undone with
> `progecad-mcp unregister-typelib`. The alternative is ProgeSOFT's own tool, RegCAD.exe. May I go ahead?

```powershell
progecad-mcp register-typelib --dry-run
progecad-mcp register-typelib --yes      # only after the user says yes
progecad-mcp --doctor
```

Without `--yes` and without a terminal the command changes nothing and exits with code 3.
If the user says no, stop here. The server will not work without the library.

## 7. Add the server to the MCP client

Ask which client to use and show the change first. Back up the file before you edit it, merge with what is there,
and check that it still parses. Example:

```powershell
$cfg = "$env:APPDATA\Claude\claude_desktop_config.json"
if (Test-Path $cfg) { Copy-Item $cfg "$cfg.bak-$(Get-Date -Format yyyyMMdd-HHmmss)" }
```

Replace `FULL_PATH` with the path from step 4. In JSON and in double-quoted TOML, write `\\` for each `\`.

**Claude Desktop** (Settings > Developer > Edit Config opens the right file):

```json
{ "mcpServers": { "progecad": { "command": "FULL_PATH\\progecad-mcp.exe", "args": [] } } }
```

**Claude Code**

```powershell
claude mcp add --scope user progecad -- "FULL_PATH\progecad-mcp.exe"
```

**Codex** (`%USERPROFILE%\.codex\config.toml`):

```toml
[mcp_servers.progecad]
command = 'FULL_PATH\progecad-mcp.exe'
startup_timeout_sec = 30
tool_timeout_sec = 120
```

**Cursor** (`%USERPROFILE%\.cursor\mcp.json`):

```json
{ "mcpServers": { "progecad": { "command": "FULL_PATH\\progecad-mcp.exe", "args": [] } } }
```

**VS Code** (run *MCP: Open User Configuration*, or use `.vscode\mcp.json`):

```json
{ "servers": { "progecad": { "type": "stdio", "command": "FULL_PATH\\progecad-mcp.exe", "args": [] } } }
```

To let the server start progeCAD by itself, ask first, then add `"env": { "PROGECAD_MCP_ALLOW_LAUNCH": "1" }`.

This server has 236 tools. Some clients limit how many can be active; if so, let the user choose which to turn off.

## 8. Optional: calibrate this PC

Useful if progeCAD is not version 2026 Professional ITA, or if some tools fail. It tests every tool on disposable
drawings, takes several minutes and works visibly in progeCAD. It also tests raw commands and AutoLISP on those
drawings; add `--no-advanced` to skip that. Ask the user to save their work first, then:

```powershell
progecad-mcp validate --persist-profile
```

A few failures on another version are useful information, not a reason to reinstall. The report path is printed at the end.

## 9. Restart and test

Restart the MCP client. With progeCAD open, try this prompt:

> Check the progeCAD status. Then create a new drawing, draw a 100 x 50 rectangle on a layer called TEST, dimension
> both sides, save it as test.dwg and show me a screenshot.

The file goes to `%LOCALAPPDATA%\progecad-mcp\drawings`.

## Tell the user

- progeCAD can be unstable under automation. If it crashes, open it again: the server reconnects and returns to the last drawing it saved. Unsaved work is lost.
- The server does not change the user's own drawings. To work on one, put a copy in the work folder.
- Gradient hatches become solid on progeCAD 2026.
- To uninstall, see [README.md](README.md#uninstall).

This project is unofficial and not affiliated with ProgeSOFT.
