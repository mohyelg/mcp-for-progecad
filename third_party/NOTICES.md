# Third-party notices

## U-C4N/Autocad-MCP (autocad-mcp-pro 1.8.1)

- Source: https://github.com/U-C4N/Autocad-MCP, commit fb2d517ed0442b3d44b3c8fe7dd6cfcc7c915896
- Licence: MIT, Copyright (c) 2026 Umutcan Edizsalan. Full text in `LICENSE.autocad-mcp-pro.txt`.
- Code used: `backends/message_filter.py`, copied unmodified to `src/progecad_mcp/message_filter.py` with an attribution header.
- Also used, as an interface reference: the tool names (`docs/ucan_tools.txt`, `docs/COVERAGE.md`) and the idea of typed refusals.

## Installed separately, not included here

- `mcp` (MIT) and `pywin32` (PSF), plus their own dependencies. pip or uv downloads them from PyPI.

## progeCAD

No progeCAD or ProgeSOFT file is included: no DLL, type library, help file, generated COM wrapper, template or
plot style. The software uses the copy of progeCAD the user has licensed and installed.
