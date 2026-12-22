from conftest import ACAD_CLSID, CLSID, SEAT_REGISTRY

from progecad_mcp.discovery import StaticRegistry, classify, discover


def test_seat_selects_progecad_and_never_autocad():
    rep = discover(SEAT_REGISTRY)
    best = rep.best()
    assert best is not None and best.progid == "Icad.Application.26.0.x64"
    assert best.clsid == CLSID
    assert all("AutoCAD" not in c.progid for c in rep.candidates)
    assert all(c.clsid != ACAD_CLSID for c in rep.candidates)
    assert rep.edition() == {"major": "26", "edition": "PRO", "language": "ITA", "arch": "x64",
                             "progid": "progeCAD.dwg.drawing.26.PRO.ITA.x64"}


def test_icad_progid_pointing_at_acad_is_rejected():
    c = classify("Icad.Application", "{X}", r"C:\Program Files\Autodesk\AutoCAD 2026\acad.exe")
    assert not c.is_progecad and "acad.exe" in c.reason


def test_other_intellicad_vendor_is_rejected():
    c = classify("Icad.Application.13", "{X}", r"C:\Program Files\SomeVendor\CAD\icad.exe")
    assert not c.is_progecad


def test_local_server_with_arguments():
    c = classify("Icad.Application.26.0.x64", "{X}", r'"C:\Program Files\PSOFT\progeCAD 2026 Professional ITA\pcad.exe" /Automation')
    assert c.is_progecad


def test_nothing_installed():
    rep = discover(StaticRegistry({"AutoCAD.Application": {"clsid": "{A}"}}, {"{A}": "acad.exe"}))
    assert rep.best() is None and rep.candidates == []
