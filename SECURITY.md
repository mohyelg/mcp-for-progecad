# Security

## Reporting a problem

Use GitHub's private reporting: **Security > Report a vulnerability** on this repository.
Do not open a public issue for a security problem, and do not attach client drawings.

Only the latest version is supported.

## What the server can do

- It runs on your PC as your Windows user and talks to its MCP client over stdio. It opens no network port and sends no telemetry.
- Tool results go to your MCP client, which usually sends them to an AI provider. This can include text and geometry from the drawing you ask it to read.
- It writes only to drawings it created or opened in its work folder, and saves only there.
- `jobs\jobs.jsonl` in the work folder logs tool names, arguments and drawing names. It stays on your PC.

## Advanced mode

`PROGECAD_MCP_ADVANCED=1` enables raw progeCAD commands and AutoLISP. These can read, change or delete any
file your Windows user can, **outside the work-folder protection**. It is off by default. Turn it on only for
input you trust. A drawing can contain text written to mislead an AI.

`progecad-mcp validate` turns advanced mode on for its own run, on a disposable drawing. Add `--no-advanced` to avoid that.

## Registry

The server never writes to the registry. `register-typelib` writes to the current user's hive only, and only
when a person runs it or agrees to it. `unregister-typelib` removes the same entries.
