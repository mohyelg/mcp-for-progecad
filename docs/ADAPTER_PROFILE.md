# Adapter profile

progeCAD versions differ in which COM members work. The adapter profile holds 24 settings that say which route
each kind of operation uses. If a route fails, the server tries the others and remembers the one that worked for
the rest of the session.

## Which profile is used

1. `%LOCALAPPDATA%\progecad-mcp\adapter_profile.json`, if you calibrated this PC.
2. Otherwise the shipped default, `src/progecad_mcp/default_adapter_profile.json`. It was measured on progeCAD 2026
   Professional ITA and says `"verified": false`, because it was not measured on your PC.

`PROGECAD_MCP_SHIPPED_PROFILE=0` skips the shipped default and starts from the built-in values.

## Calibrate your PC

Start progeCAD, save your own work, then run:

```powershell
progecad-mcp validate --persist-profile
```

It uses its own disposable drawings and writes the measured profile to your work folder. The report lands in
`validation\<timestamp>` there. Reports can contain the names of drawings you had open, so check them before sharing.

## Values that differ from the built-in ones on progeCAD 2026

| Setting | Shipped value | What you notice |
|---|---|---|
| `gradient_mode` | `solid_fallback` | gradient hatches become solid, in the first colour |
| `inner_loop_mode` | `apply_hatch_islands` | hatch islands use another route; the result is the same |
| `wipeout_mode` | `command` | needs advanced mode; without it, a solid mask and a frame are drawn |
| `export_name_mode` | `with_extension` | nothing |
| `lisp_result_mode` | `users1` | advanced mode only: AutoLISP results pass through the `USERS1` variable |

The `adapter_get_profile` tool lists every setting and its options.
