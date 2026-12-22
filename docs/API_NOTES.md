# progeCAD COM notes

Short facts this server relies on, in our own words. Member names are given so that they can be looked up in the
COM reference installed with progeCAD, which is the authority.

## Differences from AutoCAD that matter

| Topic | progeCAD | AutoCAD |
|---|---|---|
| COM class | `Icad.Application`, served by `pcad.exe` | `AutoCAD.Application` |
| Points | `Point` objects made with `Application.Library.CreatePoint` | arrays of doubles |
| Polyline vertices | a `Points` collection from `Library.CreatePoints` | flat array of doubles |
| Vectors (spline tangents, ellipse axis, UCS) | `Library.CreateVector` | arrays of doubles |
| `Document.Close` | saves unless told not to; the server always passes `False` | does not save silently |
| `Document.SaveAs` | version constant 12 means the 2018 DWG format | `acSaveAsType` |
| Colours | read a `Color` object, change it, assign it back | plain integer or `TrueColor` |
| Entity type | short `EntityName`, e.g. `Line`, `BlockInsert` | `ObjectName`, e.g. `AcDbLine` |
| `Offset` | gives a selection set | gives an array |
| Trim, extend, fillet, chamfer | no COM member; the server computes the geometry | same, through commands |

Angles are radians. Tools always take degrees and convert.

## Seen on progeCAD 2026 Professional ITA

- `Item(name)` on a collection returns nothing for a missing name instead of raising an error.
- `Document.Saved` is not reliable. The server reads the `DBMOD` variable.
- `Hatch.GradientColor1/2`, `Hatch.AppendInnerLoop` and `ModelSpace.AddWipeout` are not available. See [ADAPTER_PROFILE.md](ADAPTER_PROFILE.md).
- `Document.Export` to DXF needs the extension in the file name and a real selection set.
- Calling `Block.Detach` on an external reference can crash progeCAD. The server deletes the reference and then the block.
- Freezing the active layer while restoring layer states can crash progeCAD. The server switches layer first.
- Plotting to PDF ends with a "File generato" dialog. The server answers No, only in the progeCAD process it is using.
- Opening a drawing with a missing image can show "Immagini - File Non Caricati". The server chooses Ignore.
- A pending pick prompt is cancelled by sending `^C` to the bound drawing.
- With a USB-key licence and no key, progeCAD shows a dialog and never accepts automation. Starting it fails after about two minutes.
