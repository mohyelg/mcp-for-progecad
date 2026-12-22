# Validation

## Result

The maintainer ran the full validation in December 2026 on a licensed progeCAD 2026 Professional ITA with a USB key:
302 of 302 checks passed, covering all 236 tools, with no crash in the final run. That run was made before the
source was packaged for release. Other versions, editions and languages are untested.

The offline tests use a mock of progeCAD's object model. They prove the server's logic, not that progeCAD behaves the same way.

## Run it yourself

```powershell
progecad-mcp validate                     # progeCAD already running
progecad-mcp validate --launch            # let the server start progeCAD, and close only that one
progecad-mcp validate --persist-profile   # also keep the measured adapter profile
```

| Option | Meaning |
|---|---|
| `--no-advanced` | do not test raw commands and AutoLISP |
| `--interactive` | wait for real clicks in the two pick tools |
| `--keep-open` | leave the test drawing open; close it without saving |
| `--resume DIR` | continue an interrupted run |
| `--pace-ms N` | pause between COM calls (default 30) |
| `--mock-server` | self-test without progeCAD; needs a source checkout |

## Offline tests

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
.venv\Scripts\python -m pytest -q
```
