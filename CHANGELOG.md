# Changelog

## 0.1.0 (unreleased)

First public version.

- 236 MCP tools for progeCAD Professional over COM automation, with no AutoCAD fallback.
- `progecad-mcp --doctor`: read-only check of the PC.
- `progecad-mcp register-typelib` and `unregister-typelib`: per-user, consent-gated type library registration.
- `progecad-mcp validate`: tests every tool on a disposable drawing and calibrates the adapter profile.
- Work folder defaults to `%LOCALAPPDATA%\progecad-mcp`. Advanced mode is off by default.
- Default adapter profile measured on progeCAD 2026 Professional ITA.
