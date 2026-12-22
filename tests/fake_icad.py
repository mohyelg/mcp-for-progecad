"""An in-memory MOCK of the IntelliCAD/progeCAD Application object model.

It models what the documented API says and what this server uses - including the traps that make
AutoCAD code fail on progeCAD:

* geometry methods and Point properties accept only ``Point`` objects
  (a tuple/array raises a type-mismatch com_error);
* ``Document.Close()`` saves by default;
* ``color`` returns a COPY of the Color object (so changing ColorIndex in
  place does nothing until it is assigned back);
* angles are radians (the mock's *chosen* truth - the real unit is one of
  the adapter assumptions the live probe measures).

Passing tests against this mock proves the server's logic, NOT that progeCAD
behaves the same; scripts/validate_live.py is what checks the real thing.
"""

from __future__ import annotations

import copy as _copy
import itertools
import math
import os
from pathlib import Path

DISP_E_TYPEMISMATCH = -2147352571
DISP_E_MEMBERNOTFOUND = -2147352573
MK_E_UNAVAILABLE = -2147221021
E_FAIL = -2147467259


class FakeComError(Exception):
    """Shaped like pywintypes.com_error: (hresult, msg, excepinfo, argerr)."""

    def __init__(self, hr: int, msg: str, desc: str | None = None):
        super().__init__(hr, msg, (0, "progeCAD", desc or msg, None, 0, hr), None)


# ---------------------------------------------------------------------- primitives
class Point:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = float(x), float(y), float(z)

    def t(self):
        return (self.x, self.y, self.z)


class Collection:
    """Count/Item collection (SelectionSet, Points, Attributes ...)."""

    def __init__(self, items=None):
        self.items = list(items or [])

    @property
    def Count(self):
        return len(self.items)

    def Item(self, i):
        return self.items[i]


class Points(Collection):
    def Add(self, x=0.0, y=0.0, z=0.0, Index=-1):
        p = Point(x, y, z)
        self.items.append(p)
        return p


def _need_point(*pts):
    for p in pts:
        if not isinstance(p, Point):
            raise FakeComError(DISP_E_TYPEMISMATCH, "Type mismatch.", "Point object expected")


class Color:
    def __init__(self, index=256):
        self.ColorIndex = index
        self.ColorMethod = 192


class Library:
    def CreatePoint(self, X1=0.0, Y1=0.0, Z1=0.0):
        return Point(X1, Y1, Z1)

    def CreateVector(self, X2=0.0, Y2=0.0, Z2=0.0, X1=0.0, Y1=0.0, Z1=0.0):
        return Point(X2 - X1, Y2 - Y1, Z2 - Z1)

    def CreatePoints(self):
        return Points()

    def CreateColor(self, color=0):
        return Color(color)

    def ConvertArrayToPoint(self, ArrayOfDoubles, Is3DPoint=True):
        v = list(ArrayOfDoubles)
        return Point(*v[:3])


# ---------------------------------------------------------------------- angle unit of the mock seat
# The mock's truth is radians by default. Tests set ANGLE_UNIT = "degrees" to
# simulate a seat whose API takes degrees, proving that adapter_probe detects it
# and that one profile value then fixes every angle-taking tool.
ANGLE_UNIT = "radians"

# Optional failure switches to exercise every automatic fallback route in tests
FAIL_INTERSECT_WITH = False
FAIL_SET_BULGE = False
FAIL_PUT_COORDS = False
FAIL_ADD_SPLINE = False
FAIL_ADD_ELLIPSE = False
FAIL_ADD_TABLE = False
FAIL_ADD_LEADER = False
FAIL_GRADIENT = False
FAIL_INNER_LOOP = False
FAIL_ADD_WIPEOUT = False
FAIL_XLINE = False
FAIL_XDATA_VARIANT = False
FAIL_COPY_OBJECTS = False
FAIL_PRINT_WINDOW = False
FAIL_SEND_COMMAND = False
FAIL_GET_LISP_VAR = False
PICK_TIMEOUT = False
SELECT_TIMEOUT = False


def _r(v):
    """API angle -> radians, per the simulated seat."""
    return math.radians(v) if ANGLE_UNIT == "degrees" else v


def _full_turn():
    return 360.0 if ANGLE_UNIT == "degrees" else 2 * math.pi


# ---------------------------------------------------------------------- geometry helpers
def _rot(p, c, a):
    x, y = p[0] - c[0], p[1] - c[1]
    return (c[0] + x * math.cos(a) - y * math.sin(a), c[1] + x * math.sin(a) + y * math.cos(a), p[2])


def _mirror(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy)
    fx, fy = a[0] + t * dx, a[1] + t * dy
    return (2 * fx - p[0], 2 * fy - p[1], p[2])


def _seg_inter(s1, e1, s2, e2, ext1, ext2):
    d1 = (e1[0] - s1[0], e1[1] - s1[1])
    d2 = (e2[0] - s2[0], e2[1] - s2[1])
    den = d1[0] * d2[1] - d1[1] * d2[0]
    if abs(den) < 1e-12:
        return []
    t = ((s2[0] - s1[0]) * d2[1] - (s2[1] - s1[1]) * d2[0]) / den
    u = ((s2[0] - s1[0]) * d1[1] - (s2[1] - s1[1]) * d1[0]) / den
    if (not ext1 and not -1e-9 <= t <= 1 + 1e-9) or (not ext2 and not -1e-9 <= u <= 1 + 1e-9):
        return []
    return [(s1[0] + d1[0] * t, s1[1] + d1[1] * t, 0.0)]


def _line_circle(s, e, c, r, ext):
    dx, dy = e[0] - s[0], e[1] - s[1]
    fx, fy = s[0] - c[0], s[1] - c[1]
    a = dx * dx + dy * dy
    b = 2 * (fx * dx + fy * dy)
    cc = fx * fx + fy * fy - r * r
    disc = b * b - 4 * a * cc
    if disc < 0:
        return []
    out = []
    for sign in (-1, 1):
        t = (-b + sign * math.sqrt(disc)) / (2 * a)
        if ext or -1e-9 <= t <= 1 + 1e-9:
            out.append((s[0] + dx * t, s[1] + dy * t, 0.0))
    return out


# ---------------------------------------------------------------------- entities
POINT_PROPS = ("StartPoint", "EndPoint", "Center", "InsertionPoint")


class Entity:
    def __init__(self, container, name, **props):
        object.__setattr__(self, "_c", container)
        object.__setattr__(self, "_pts", {})
        object.__setattr__(self, "_color", Color(256))
        self.EntityName = name
        self.Handle = format(next(container._doc._handles), "X")
        self.Layer = container._doc._active_layer
        self.Visible = True
        self.Linetype = "BYLAYER"
        self.Lineweight = -1
        for k, v in props.items():
            if k in POINT_PROPS:
                self._pts[k] = v.t() if isinstance(v, Point) else tuple(v)
            else:
                setattr(self, k, v)

    # Point-typed properties: get returns a Point, set demands a Point
    def __getattr__(self, name):
        pts = object.__getattribute__(self, "_pts")
        if self.EntityName == "AcDbArc" and name in ("StartPoint", "EndPoint"):
            c = pts["Center"]
            a = self.StartAngle if name == "StartPoint" else self.EndAngle
            return Point(c[0] + self.Radius * math.cos(_r(a)), c[1] + self.Radius * math.sin(_r(a)), 0)
        if name in pts:
            return Point(*pts[name])
        raise AttributeError(name)

    def __setattr__(self, name, value):
        if name in POINT_PROPS:
            _need_point(value)
            self._pts[name] = value.t()
            self._c._doc._modified()
            return
        object.__setattr__(self, name, value)

    @property
    def color(self):
        c = Color(self._color.ColorIndex)
        c.ColorMethod = self._color.ColorMethod
        return c  # a copy, like a COM property get

    @color.setter
    def color(self, value):
        if not isinstance(value, Color):
            raise FakeComError(DISP_E_TYPEMISMATCH, "Type mismatch.")
        object.__setattr__(self, "_color", value)

    @property
    def Length(self):
        if self.EntityName != "AcDbLine":
            raise AttributeError("Length")
        s, e = self._pts["StartPoint"], self._pts["EndPoint"]
        return math.hypot(e[0] - s[0], e[1] - s[1])

    def Update(self):
        pass

    def Delete(self):
        self._c._items.remove(self)
        self._c._doc._modified()

    # -- transforms ------------------------------------------------------------
    def _map(self, f):
        for k, v in list(self._pts.items()):
            self._pts[k] = f(v)
        if hasattr(self, "_verts"):
            object.__setattr__(self, "_verts", [f(v) for v in self._verts])

    def Move(self, Point1, Point2):
        _need_point(Point1, Point2)
        d = (Point2.x - Point1.x, Point2.y - Point1.y, Point2.z - Point1.z)
        self._map(lambda p: (p[0] + d[0], p[1] + d[1], p[2] + d[2]))

    def Copy(self):
        c = Entity.__new__(Entity)
        object.__setattr__(c, "__dict__", _copy.deepcopy({k: v for k, v in self.__dict__.items() if k != "_c"}))
        object.__setattr__(c, "_c", self._c)
        c.Handle = format(next(self._c._doc._handles), "X")
        self._c._items.append(c)
        return c

    def Rotate(self, BasePoint, RotationAngle):
        _need_point(BasePoint)
        b = BasePoint.t()
        self._map(lambda p: _rot(p, b, _r(RotationAngle)))
        for attr in ("StartAngle", "EndAngle", "Rotation"):
            if attr in self.__dict__:
                setattr(self, attr, getattr(self, attr) + RotationAngle)

    def ScaleEntity(self, BasePoint, ScaleFactor):
        _need_point(BasePoint)
        b = BasePoint.t()
        self._map(lambda p: (b[0] + (p[0] - b[0]) * ScaleFactor, b[1] + (p[1] - b[1]) * ScaleFactor, p[2]))
        for attr in ("Radius", "Height"):
            if attr in self.__dict__:
                setattr(self, attr, getattr(self, attr) * ScaleFactor)

    def Mirror(self, Point1, Point2, MakeCopy=True):
        _need_point(Point1, Point2)
        target = self.Copy() if MakeCopy else self
        a, b = Point1.t(), Point2.t()
        target._map(lambda p: _mirror(p, a, b))
        return target

    def Offset(self, Offset):
        if self.EntityName == "AcDbLine":
            s, e = self._pts["StartPoint"], self._pts["EndPoint"]
            L = math.hypot(e[0] - s[0], e[1] - s[1])
            nx, ny = -(e[1] - s[1]) / L * Offset, (e[0] - s[0]) / L * Offset
            c = self.Copy()
            c._map(lambda p: (p[0] + nx, p[1] + ny, p[2]))
            return Collection([c])
        if self.EntityName == "AcDbCircle":
            c = self.Copy()
            c.Radius = self.Radius + Offset
            return Collection([c])
        raise AttributeError("Offset")

    def ArrayRectangular(self, NumberOfRows, NumberOfColumns, NumberOfLevels, GapBetweenRows, GapBetweenColumns, GapBetweenLevels):
        out = []
        for r in range(NumberOfRows):
            for col in range(NumberOfColumns):
                if r == 0 and col == 0:
                    continue
                c = self.Copy()
                c._map(lambda p, r=r, col=col: (p[0] + col * GapBetweenColumns, p[1] + r * GapBetweenRows, p[2]))
                out.append(c)
        return Collection(out)

    def ArrayPolar(self, NumberOfObjects, IncludedAngle, CenterPoint, PointOnAxis, RotateObjects=False):
        _need_point(CenterPoint, PointOnAxis)
        step = IncludedAngle / NumberOfObjects if abs(IncludedAngle - _full_turn()) < 1e-9 else IncludedAngle / (NumberOfObjects - 1)
        out = []
        for i in range(1, NumberOfObjects):
            c = self.Copy()
            c.Rotate(CenterPoint, step * i)
            out.append(c)
        return Collection(out)

    def IntersectWith(self, IntersectingObject, Option):
        if FAIL_INTERSECT_WITH:
            raise FakeComError(E_FAIL, "IntersectWith failed")
        o = IntersectingObject
        ext_self = Option in (1, 3)
        ext_other = Option in (2, 3)
        if self.EntityName == "AcDbLine" and o.EntityName == "AcDbLine":
            pts = _seg_inter(self._pts["StartPoint"], self._pts["EndPoint"], o._pts["StartPoint"], o._pts["EndPoint"], ext_self, ext_other)
        elif self.EntityName == "AcDbLine" and o.EntityName == "AcDbCircle":
            pts = _line_circle(self._pts["StartPoint"], self._pts["EndPoint"], o._pts["Center"], o.Radius, ext_self)
        else:
            pts = []
        return Points([Point(*p) for p in pts])

    def GetBoundingBox(self, MinPoint, MaxPoint):
        pts = list(self._pts.values()) + list(getattr(self, "_verts", []))
        if not pts:
            pts = [(0.0, 0.0, 0.0)]
        r = self.__dict__.get("Radius", 0.0)
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        MinPoint.x, MinPoint.y = min(xs) - r, min(ys) - r
        MaxPoint.x, MaxPoint.y = max(xs) + r, max(ys) + r

    # -- LWPolyline / hatch / insert / table / solid / xdata specifics ---------
    @property
    def Coordinates(self):
        if not hasattr(self, "_verts"):
            raise AttributeError("Coordinates")
        return Points([Point(*v) for v in self._verts])

    @Coordinates.setter
    def Coordinates(self, value):
        if FAIL_PUT_COORDS:
            raise FakeComError(E_FAIL, "Coordinates setter not supported")
        if isinstance(value, Points):
            object.__setattr__(self, "_verts", [p.t() for p in value.items])
        elif isinstance(value, (list, tuple)):
            object.__setattr__(self, "_verts", [p.t() if isinstance(p, Point) else tuple(p) for p in value])
        else:
            raise FakeComError(DISP_E_TYPEMISMATCH, "Points expected")
        self._c._doc._modified()

    def SetBulge(self, Index, Value):
        if FAIL_SET_BULGE:
            raise FakeComError(E_FAIL, "SetBulge failed")
        if not hasattr(self, "_bulges"):
            object.__setattr__(self, "_bulges", {})
        self._bulges[int(Index)] = float(Value)

    def SetText(self, Row, Col, Text):
        if not hasattr(self, "_cells"):
            object.__setattr__(self, "_cells", {})
        self._cells[(int(Row), int(Col))] = str(Text)

    def GetText(self, Row, Col):
        return getattr(self, "_cells", {}).get((int(Row), int(Col)), "")

    def SetXData(self, XDataType, XDataValue):
        if FAIL_XDATA_VARIANT and isinstance(XDataType, list):
            raise FakeComError(DISP_E_TYPEMISMATCH, "VARIANT array rejected")
        codes = list(XDataType)
        vals = list(XDataValue)
        if not hasattr(self, "_xdata"):
            object.__setattr__(self, "_xdata", {})
        app = str(vals[0]) if vals else ""
        self._xdata[app.upper()] = (codes, vals)

    def GetXData(self, AppName=""):
        xd = getattr(self, "_xdata", {})
        if not xd:
            return None
        if AppName:
            return xd.get(str(AppName).upper())
        # return all concatenated
        all_c, all_v = [], []
        for c, v in xd.values():
            all_c.extend(c)
            all_v.extend(v)
        return (all_c, all_v)

    @property
    def GradientColor1(self):
        return getattr(self, "_gcol1", Color(1))

    @GradientColor1.setter
    def GradientColor1(self, value):
        if FAIL_GRADIENT:
            raise FakeComError(DISP_E_MEMBERNOTFOUND, "GradientColor1 unsupported")
        object.__setattr__(self, "_gcol1", value)

    @property
    def GradientColor2(self):
        return getattr(self, "_gcol2", Color(5))

    @GradientColor2.setter
    def GradientColor2(self, value):
        if FAIL_GRADIENT:
            raise FakeComError(DISP_E_MEMBERNOTFOUND, "GradientColor2 unsupported")
        object.__setattr__(self, "_gcol2", value)

    def AppendOuterLoop(self, ObjectArray):
        objs = list(ObjectArray)
        area = 0.0
        for o in objs:
            if not isinstance(o, Entity):
                raise FakeComError(DISP_E_TYPEMISMATCH, "Type mismatch.")
            if hasattr(o, "_verts"):
                v = o._verts
                area += abs(sum(v[i][0] * v[(i + 1) % len(v)][1] - v[(i + 1) % len(v)][0] * v[i][1] for i in range(len(v)))) / 2
            elif o.EntityName == "AcDbCircle":
                area += math.pi * o.Radius ** 2
        self.Area = area

    def AppendInnerLoop(self, ObjectArray):
        if FAIL_INNER_LOOP:
            raise AttributeError("AppendInnerLoop")
        objs = list(ObjectArray)
        sub = 0.0
        for o in objs:
            if hasattr(o, "_verts"):
                v = o._verts
                sub += abs(sum(v[i][0] * v[(i + 1) % len(v)][1] - v[(i + 1) % len(v)][0] * v[i][1] for i in range(len(v)))) / 2
            elif o.EntityName == "AcDbCircle":
                sub += math.pi * o.Radius ** 2
        self.Area = max(0.0, float(getattr(self, "Area", 0.0)) - sub)

    def ApplyHatch(self, ObjectsToHatch, SeedPoints):
        self.AppendOuterLoop(ObjectsToHatch.items)

    def Boolean(self, Operation, Object):
        if not hasattr(self, "_booleans"):
            object.__setattr__(self, "_booleans", [])
        self._booleans.append((int(Operation), Object.Handle))
        Object.Delete()

    def SetPattern(self, Type, PatternName):
        self.PatternName = PatternName

    def GetAttributes(self):
        if not hasattr(self, "_attrs"):
            raise AttributeError("GetAttributes")
        return Collection(self._attrs)

    def Explode(self):
        blk = self._c._doc.Blocks.Item(self.Name)
        ins = self._pts["InsertionPoint"]
        out = []
        for src in blk._items:
            if src.EntityName == "AcDbAttributeDefinition":
                continue
            c = src.Copy()
            src._c._items.remove(c)
            object.__setattr__(c, "_c", self._c)
            self._c._items.append(c)
            c._map(lambda p: (p[0] + ins[0], p[1] + ins[1], p[2]))
            out.append(c)
        return Collection(out)


class Attribute:
    def __init__(self, tag, value):
        self.TagString = tag
        self.TextString = value

    def Update(self):
        pass


# ---------------------------------------------------------------------- containers
class Container:
    def __init__(self, doc):
        self._doc = doc
        self._items: list[Entity] = []

    @property
    def Count(self):
        return len(self._items)

    def Item(self, i):
        return self._items[i]

    def _add(self, name, **props):
        self._doc._modified()
        e = Entity(self, name, **props)
        self._items.append(e)
        return e

    def AddLine(self, StartPoint, EndPoint):
        _need_point(StartPoint, EndPoint)
        return self._add("AcDbLine", StartPoint=StartPoint, EndPoint=EndPoint)

    def AddCircle(self, Center, Radius):
        _need_point(Center)
        return self._add("AcDbCircle", Center=Center, Radius=Radius)

    def AddArc(self, Center, Radius, StartAngle, EndAngle):
        _need_point(Center)
        return self._add("AcDbArc", Center=Center, Radius=Radius, StartAngle=StartAngle, EndAngle=EndAngle)

    def AddLightWeightPolyline(self, Vertices):
        if not isinstance(Vertices, Points):
            raise FakeComError(DISP_E_TYPEMISMATCH, "Type mismatch.", "Points collection expected")
        e = self._add("AcDbPolyline", Closed=False)
        object.__setattr__(e, "_verts", [p.t() for p in Vertices.items])
        return e

    def AddPointEntity(self, Point_):
        _need_point(Point_)
        return self._add("AcDbPoint", InsertionPoint=Point_)

    def AddText(self, TextString, InsertionPoint, Height):
        _need_point(InsertionPoint)
        return self._add("AcDbText", TextString=TextString, Height=Height, Rotation=0.0, InsertionPoint=InsertionPoint)

    def AddMText(self, InsertionPoint, Width, Text):
        _need_point(InsertionPoint)
        return self._add("AcDbMText", TextString=Text, Width=Width, Height=2.5, BackgroundFill=False, InsertionPoint=InsertionPoint)

    def AddDimAligned(self, ExtPoint1, ExtPoint2, TextLocation):
        _need_point(ExtPoint1, ExtPoint2, TextLocation)
        m = math.hypot(ExtPoint1.x - ExtPoint2.x, ExtPoint1.y - ExtPoint2.y)
        return self._add("AcDbAlignedDimension", Measurement=m, InsertionPoint=TextLocation)

    def AddDimRotated(self, ExtPoint1, ExtPoint2, DimLineLocation, Rotation):
        _need_point(ExtPoint1, ExtPoint2, DimLineLocation)
        d = (ExtPoint2.x - ExtPoint1.x, ExtPoint2.y - ExtPoint1.y)
        m = abs(d[0] * math.cos(_r(Rotation)) + d[1] * math.sin(_r(Rotation)))
        return self._add("AcDbRotatedDimension", Measurement=m, InsertionPoint=DimLineLocation)

    def AddDimRadial(self, Center, ChordPoint, LeaderLength):
        _need_point(Center, ChordPoint)
        return self._add("AcDbRadialDimension", Measurement=math.hypot(ChordPoint.x - Center.x, ChordPoint.y - Center.y), Center=Center)

    def AddDimDiametric(self, ChordPoint, FarChordPoint, LeaderLength):
        _need_point(ChordPoint, FarChordPoint)
        return self._add("AcDbDiametricDimension", Measurement=math.hypot(ChordPoint.x - FarChordPoint.x, ChordPoint.y - FarChordPoint.y),
                         InsertionPoint=ChordPoint)

    def AddDimAngular(self, AngleVertex, FirstEndPoint, SecondEndPoint, TextLocation):
        _need_point(AngleVertex, FirstEndPoint, SecondEndPoint, TextLocation)
        a1 = math.atan2(FirstEndPoint.y - AngleVertex.y, FirstEndPoint.x - AngleVertex.x)
        a2 = math.atan2(SecondEndPoint.y - AngleVertex.y, SecondEndPoint.x - AngleVertex.x)
        m = abs(a2 - a1)
        return self._add("AcDb2LineAngularDimension", Measurement=math.degrees(m) if ANGLE_UNIT == "degrees" else m, Center=AngleVertex)

    def AddAttributeDef(self, Height, Mode, Prompt, InsertionPoint, Tag, Value):
        _need_point(InsertionPoint)
        return self._add("AcDbAttributeDefinition", Height=Height, Mode=Mode, PromptString=Prompt, TagString=Tag,
                         TextString=Value, InsertionPoint=InsertionPoint)

    def AddHatch(self, PatternType, PatternName, Associativity=True, HatchObjectType=0):
        return self._add("AcDbHatch", PatternName=PatternName, PatternType=PatternType, PatternScale=1.0, PatternAngle=0.0,
                         AssociativeHatch=Associativity, Area=0.0)

    def InsertBlock(self, InsertionPoint, BlockName, XScale=1, YScale=1, ZScale=1, Rotation=0):
        _need_point(InsertionPoint)
        blk = self._doc.Blocks.Item(BlockName)  # raises if undefined
        e = self._add("AcDbBlockReference", Name=blk.Name, InsertionPoint=InsertionPoint, XScaleFactor=XScale, Rotation=Rotation)
        attrs = [Attribute(a.TagString, a.TextString) for a in blk._items
                 if a.EntityName == "AcDbAttributeDefinition" and not (a.Mode & 2)]
        object.__setattr__(e, "_attrs", attrs)
        return e

    def AddPViewport(self, Center=None, Width=0, Height=0):
        _need_point(Center)
        return self._add("AcDbViewport", Center=Center, Width=Width, Height=Height, CustomScale=1.0, DisplayLocked=False, ViewportOn=False)

    def AddSpline(self, Points_, StartTangent, EndTangent):
        if FAIL_ADD_SPLINE:
            raise FakeComError(E_FAIL, "AddSpline failed")
        if not isinstance(Points_, Points):
            raise FakeComError(DISP_E_TYPEMISMATCH, "Points expected")
        _need_point(StartTangent, EndTangent)
        e = self._add("AcDbSpline")
        object.__setattr__(e, "_verts", [p.t() for p in Points_.items])
        return e

    def AddEllipse(self, Center, MajorAxis, RadiusRatio):
        if FAIL_ADD_ELLIPSE:
            raise FakeComError(E_FAIL, "AddEllipse failed")
        _need_point(Center, MajorAxis)
        return self._add("AcDbEllipse", Center=Center, MajorAxis=MajorAxis.t(), RadiusRatio=float(RadiusRatio))

    def AddTable(self, InsertionPoint, NumRows, NumColumns, RowHeight, ColWidth):
        if FAIL_ADD_TABLE:
            raise FakeComError(E_FAIL, "AddTable failed")
        _need_point(InsertionPoint)
        e = self._add("AcDbTable", InsertionPoint=InsertionPoint, Rows=int(NumRows), Columns=int(NumColumns),
                      RowHeight=float(RowHeight), ColumnWidth=float(ColWidth))
        object.__setattr__(e, "_cells", {})
        return e

    def AddLeader(self, Points_, Annotation, Type=2):
        if FAIL_ADD_LEADER:
            raise FakeComError(E_FAIL, "AddLeader failed")
        if not isinstance(Points_, Points):
            raise FakeComError(DISP_E_TYPEMISMATCH, "Points expected")
        e = self._add("AcDbLeader", LeaderType=int(Type))
        object.__setattr__(e, "_verts", [p.t() for p in Points_.items])
        return e

    def AddWipeout(self, Points_):
        if FAIL_ADD_WIPEOUT:
            raise AttributeError("AddWipeout")
        if not isinstance(Points_, Points):
            raise FakeComError(DISP_E_TYPEMISMATCH, "Points expected")
        e = self._add("AcDbWipeout")
        object.__setattr__(e, "_verts", [p.t() for p in Points_.items])
        return e

    def AddInfiniteLine(self, Point1, Point2):
        if FAIL_XLINE:
            raise FakeComError(E_FAIL, "AddInfiniteLine failed")
        _need_point(Point1, Point2)
        return self._add("AcDbXline", StartPoint=Point1, EndPoint=Point2)

    def AddRay(self, Point1, Point2):
        if FAIL_XLINE:
            raise FakeComError(E_FAIL, "AddRay failed")
        _need_point(Point1, Point2)
        return self._add("AcDbRay", StartPoint=Point1, EndPoint=Point2)

    def AddBox(self, Origin, Length, Width, Height):
        _need_point(Origin)
        return self._add("AcDb3dSolid", InsertionPoint=Origin, BoxLength=float(Length), Width=float(Width), Height=float(Height))

    def AddCylinder(self, Center, Radius, Height):
        _need_point(Center)
        return self._add("AcDb3dSolid", Center=Center, Radius=float(Radius), Height=float(Height))

    def AddRegion(self, ObjectList):
        objs = list(ObjectList)
        return tuple(self._add("AcDbRegion") for _ in objs)

    def AddExtrudedSolid(self, Profile, Height, TaperAngle=0.0):
        return self._add("AcDb3dSolid", Height=float(Height), TaperAngle=float(TaperAngle))

    def AddRevolvedSolid(self, Profile, AxisPoint, AxisDir, Angle):
        _need_point(AxisPoint, AxisDir)
        return self._add("AcDb3dSolid", Angle=float(Angle))

    def AttachExternalReference(self, PathName, Name, InsertionPoint, XScale=1, YScale=1, ZScale=1, Rotation=0, Overlay=False):
        _need_point(InsertionPoint)
        blk = Block(self._doc, Name, InsertionPoint.t())
        blk.IsXRef = True
        blk.Path = str(PathName)
        self._doc.Blocks._items.append(blk)
        return self._add("AcDbBlockReference", Name=Name, InsertionPoint=InsertionPoint, XScaleFactor=XScale, Rotation=Rotation)

    def AddImage(self, ImageFileName, InsertionPoint, ScaleFactor=1.0, RotationAngle=0.0):
        _need_point(InsertionPoint)
        return self._add("AcDbRasterImage", ImageFile=str(ImageFileName), InsertionPoint=InsertionPoint,
                         ScaleFactor=float(ScaleFactor), Rotation=float(RotationAngle))


class Block(Container):
    def __init__(self, doc, name, origin=(0, 0, 0), is_layout=False):
        super().__init__(doc)
        self.Name = name
        self.Origin = origin
        self.IsLayout = is_layout
        self.IsXRef = False
        self.Path = ""
        self.unloaded = False

    def Reload(self):
        self.unloaded = False

    def Unload(self):
        self.unloaded = True

    def Detach(self):
        self.Delete()

    def Bind(self, PrefixName=False):
        self.IsXRef = False

    def Delete(self):
        self._doc.Blocks._items.remove(self)

    def AddItems(self, Entities, DeleteOriginals=True):
        for e in Entities.items:
            c = e.Copy()
            e._c._items.remove(c)
            object.__setattr__(c, "_c", self)
            self._items.append(c)
            if DeleteOriginals:
                e.Delete()


class Blocks:
    def __init__(self, doc):
        self._doc = doc
        self._items: list[Block] = []

    @property
    def Count(self):
        return len(self._items)

    def Item(self, index):
        if isinstance(index, int):
            return self._items[index]
        for b in self._items:
            if b.Name.lower() == str(index).lower():
                return b
        raise FakeComError(E_FAIL, "Unspecified error", f"Block not found: {index}")

    def Add(self, InsertionPoint, Name):
        _need_point(InsertionPoint)
        try:
            self.Item(Name)
            raise FakeComError(E_FAIL, "Unspecified error", "Duplicate block")
        except FakeComError as e:
            if "Duplicate" in str(e.args):
                raise
        b = Block(self._doc, Name, InsertionPoint.t())
        self._items.append(b)
        return b


class Layer:
    def __init__(self, layers, name):
        self._layers = layers
        self.Name = name
        self.LayerOn = True
        self.Freeze = False
        self.Lock = False
        self.Linetype = "CONTINUOUS"
        self._color = Color(7)

    @property
    def color(self):
        c = Color(self._color.ColorIndex)
        c.ColorMethod = self._color.ColorMethod
        return c

    @color.setter
    def color(self, value):
        if not isinstance(value, Color):
            raise FakeComError(DISP_E_TYPEMISMATCH, "Type mismatch.")
        self._color = value

    def Delete(self):
        self._layers._items.remove(self)


class Layers:
    def __init__(self):
        self._items = [Layer(self, "0")]

    @property
    def Count(self):
        return len(self._items)

    def Item(self, index):
        if isinstance(index, int):
            return self._items[index]
        for lay in self._items:
            if lay.Name.lower() == str(index).lower():
                return lay
        raise FakeComError(-2147024809, "Invalid argument.", f"Key not found: {index}")

    def Add(self, name):
        try:
            return self.Item(name)
        except FakeComError:
            lay = Layer(self, name)
            self._items.append(lay)
            return lay


class Named:
    def __init__(self, name):
        self.Name = name


class Linetypes(Collection):
    def Load(self, Name, FileName):
        if not os.path.exists(FileName):
            raise FakeComError(E_FAIL, "File not found", str(FileName))
        if not any(x.Name.lower() == str(Name).lower() for x in self.items):
            self.items.append(Named(str(Name)))


class NamedTable:
    def __init__(self, factory, initial=()):
        self._factory = factory
        self._items = [factory(n) for n in initial]

    @property
    def Count(self):
        return len(self._items)

    def Item(self, idx):
        if isinstance(idx, int):
            return self._items[idx]
        for it in self._items:
            if it.Name.lower() == str(idx).lower():
                return it
        raise FakeComError(E_FAIL, "Not found", str(idx))

    def Add(self, name):
        try:
            return self.Item(name)
        except FakeComError:
            it = self._factory(name)
            self._items.append(it)
            return it


class DimStyle:
    def __init__(self, name):
        self.Name = name

    def CopyFrom(self, doc):
        pass


class TextStyle:
    def __init__(self, name):
        self.Name = name
        self.FontFile = "txt.shx"
        self.Height = 0.0
        self.Width = 1.0


class NamedView:
    def __init__(self, name):
        self.Name = name
        self.Center = Point(0, 0, 0)
        self.Width = 200.0
        self.Height = 150.0


class UCSObj:
    def __init__(self, name, origin=None, xvec=None, yvec=None):
        self.Name = name
        self.Origin = origin or Point(0, 0, 0)
        self.XVector = xvec or Point(1, 0, 0)
        self.YVector = yvec or Point(0, 1, 0)


class UserCoordinateSystems:
    def __init__(self):
        self._items = [UCSObj("World")]

    @property
    def Count(self):
        return len(self._items)

    def Item(self, idx):
        if isinstance(idx, int):
            return self._items[idx]
        for u in self._items:
            if u.Name.lower() == str(idx).lower():
                return u
        raise FakeComError(E_FAIL, "UCS not found", str(idx))

    def Add(self, Origin, XAxisPoint, YAxisPoint, Name):
        _need_point(Origin, XAxisPoint, YAxisPoint)
        self._items = [u for u in self._items if u.Name.lower() != str(Name).lower()]
        u = UCSObj(Name, Origin, XAxisPoint, YAxisPoint)
        self._items.append(u)
        return u


class SummaryInfo:
    def __init__(self):
        self.Author = ""
        self.Comments = ""
        self.HyperlinkBase = ""
        self.Keywords = ""
        self.LastSavedBy = ""
        self.RevisionNumber = "0"
        self.Subject = ""
        self.Title = ""
        self._custom: list[tuple[str, str]] = []

    def NumCustomInfo(self):
        return len(self._custom)

    def GetCustomByIndex(self, idx):
        return self._custom[int(idx)]

    def AddCustomInfo(self, key, val):
        self._custom.append((str(key), str(val)))

    def SetCustomByKey(self, key, val):
        for i, (k, _) in enumerate(self._custom):
            if k == str(key):
                self._custom[i] = (str(key), str(val))
                return
        raise FakeComError(E_FAIL, "Custom key not found")


class Utility:
    def __init__(self, doc):
        self._doc = doc
        self.prompts: list[str] = []

    def Prompt(self, Message):
        self.prompts.append(str(Message))

    def GetPoint(self, Point_=None, Prompt=""):
        if PICK_TIMEOUT:
            raise TimeoutError("user did not click")
        return Point(12.5, 25.0, 0.0)


class SelectionSet(Collection):
    def __init__(self, sets, name):
        super().__init__()
        self._sets = sets
        self.Name = name

    def AddItems(self, ArrayOfEntities):
        self.items.extend(list(ArrayOfEntities))

    def SelectOnScreen(self, FilterType=None, FilterData=None):
        if SELECT_TIMEOUT:
            raise TimeoutError("user did not select")
        if self._sets._doc is not None:
            self.items = list(self._sets._doc.ModelSpace._items[:2])

    def SelectByPolygon(self, Mode, PointsList, FilterType=None, FilterData=None):
        if self._sets._doc is not None:
            self.items = list(self._sets._doc.ModelSpace._items)

    def Delete(self):
        self._sets._items.remove(self)


class SelectionSets:
    def __init__(self, doc=None):
        self._doc = doc
        self._items: list[SelectionSet] = []

    def Item(self, name):
        for s in self._items:
            if s.Name == name:
                return s
        raise FakeComError(E_FAIL, "Unspecified error")

    def Add(self, Name):
        s = SelectionSet(self, Name)
        self._items.append(s)
        return s


PLOT_DEVICES = ("None", "Default Windows System Printer.pc3", "PDF (progeCAD).pc3")


class Layout:
    def __init__(self, doc, name, model=False, order=0):
        self._doc = doc
        self.Name = name
        self.ModelType = model
        self.TabOrder = order
        self.Block = doc.ModelSpace if model else Block(doc, "*Paper_Space" + str(order), is_layout=True)
        self.ConfigName = "None"
        self.CanonicalMediaName = "ISO_A3_(420.00_x_297.00_MM)"
        self.StyleSheet = ""
        self.CenterPlot = False
        self.PlotWithLineweights = True

    def Delete(self):
        self._doc.Layouts._items.remove(self)

    def RefreshPlotDeviceInfo(self):
        pass

    def GetPlotDeviceNames(self):
        return PLOT_DEVICES

    def GetCanonicalMediaNames(self):
        return ("ISO_A4_(210.00_x_297.00_MM)", "ISO_A3_(420.00_x_297.00_MM)", "ISO_A1_(841.00_x_594.00_MM)")

    def GetPlotStyleTableNames(self):
        return ("monochrome.ctb", "acad.ctb")


class Layouts:
    def __init__(self, doc):
        self._items = [Layout(doc, "Model", True, 0), Layout(doc, "Layout1", False, 1)]
        self._doc = doc

    @property
    def Count(self):
        return len(self._items)

    def Item(self, i):
        if isinstance(i, int):
            return self._items[i]
        for l in self._items:
            if l.Name.lower() == str(i).lower():
                return l
        raise FakeComError(E_FAIL, "Unspecified error")

    def Add(self, Name):
        lay = Layout(self._doc, Name, False, len(self._items))
        self._items.append(lay)
        return lay


class _Counter:
    """Deep-copyable replacement for itertools.count (copying that is deprecated)."""

    def __init__(self, start: int) -> None:
        self.n = start

    def __iter__(self):
        return self

    def __next__(self) -> int:
        self.n += 1
        return self.n - 1


_STORE: dict[str, dict] = {}  # fake "disk": path -> serialized drawing


class Document:
    _counter = itertools.count(1)

    def __init__(self, app, name=None, full=""):
        self._app = app
        self.Name = name or f"Drawing{next(Document._counter)}.dwg"
        self.FullName = full
        self.ReadOnly = False
        self.Saved = True
        self._handles = _Counter(0x100)
        self.Layers = Layers()
        self._active_layer = "0"
        self.ModelSpace = Container(self)
        self.Blocks = Blocks(self)
        self.Layouts = Layouts(self)
        self._active_layout = self.Layouts._items[0]
        self.SelectionSets = SelectionSets(self)
        self.Linetypes = Linetypes([Named("ByBlock"), Named("ByLayer"), Named("CONTINUOUS"), Named("DASHED")])
        self.DimStyles = NamedTable(DimStyle, ("Standard",))
        self.ActiveDimStyle = self.DimStyles.Item("Standard")
        self.TextStyles = NamedTable(TextStyle, ("Standard",))
        self.ActiveTextStyle = self.TextStyles.Item("Standard")
        self.Views = NamedTable(NamedView, ())
        self.UserCoordinateSystems = UserCoordinateSystems()
        self.ActiveUCS = self.UserCoordinateSystems.Item("World")
        self.SummaryInfo = SummaryInfo()
        self.RegisteredApplications = NamedTable(Named, ("ACAD",))
        self.Utility = Utility(self)
        self.HWND = 0x12345
        self.closed_with = None
        self.undo_marks = 0
        self.open_undo = 0
        self._lisp_vars: dict[str, object] = {}
        self._commands: list[str] = []
        self.vars = {
            "INSUNITS": 4, "MEASUREMENT": 1, "LUNITS": 2, "LUPREC": 4, "DWGCODEPAGE": "ANSI_1252",
            "ANGBASE": 0.0, "ANGDIR": 0, "AUNITS": 0, "AUPREC": 2, "LTSCALE": 1.0, "DIMSCALE": 1.0,
            "TEXTSIZE": 2.5, "PDMODE": 0, "LWDISPLAY": 1, "CMDACTIVE": 0, "USERS1": "", "USERS2": "", "CLAYER": "0",
        }

    def _modified(self):
        self.Saved = False

    @property
    def _entities(self):
        return self.ModelSpace._items

    def _containers(self):
        return [self.ModelSpace] + list(self.Blocks._items) + [l.Block for l in self.Layouts._items if not l.ModelType]

    @property
    def PaperSpace(self):
        lay = self._active_layout
        if lay.ModelType:
            lay = self.Layouts._items[1]
        return lay.Block

    @property
    def ActiveLayout(self):
        return self._active_layout

    @ActiveLayout.setter
    def ActiveLayout(self, layout):
        if not isinstance(layout, Layout):
            raise FakeComError(DISP_E_TYPEMISMATCH, "Type mismatch.")
        self._active_layout = layout

    def GetVariable(self, name):
        if name not in self.vars:
            raise FakeComError(E_FAIL, "Unspecified error", "Unknown variable")
        return self.vars[name]

    def SetVariable(self, name, value):
        self.vars[str(name).upper()] = value
        self._modified()

    def AuditInfo(self, FixError=True):
        self._audited = bool(FixError)

    def CopyObjects(self, Objects, Owner=None):
        if FAIL_COPY_OBJECTS:
            raise FakeComError(E_FAIL, "CopyObjects failed")
        dst = Owner or self.ModelSpace
        out = []
        for e in list(Objects):
            c = e.Copy()
            e._c._items.remove(c)
            object.__setattr__(c, "_c", dst)
            dst._items.append(c)
            out.append(c)
        return Collection(out)

    def _eval_fake_cmd(self, cmd: str):
        import re as _re
        self._commands.append(cmd)
        s = cmd.strip()
        if s.upper().startswith("_WIPEOUT"):
            self.ModelSpace._add("AcDbWipeout")
            return
        if s.upper().startswith("_BOUNDARY"):
            pl = self.ModelSpace._add("AcDbPolyline", Closed=True)
            object.__setattr__(pl, "_verts", [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (10.0, 10.0, 0.0), (0.0, 10.0, 0.0)])
            return
        # Tiny fake LISP evaluator for (setq name expr) and (setvar "USERS1" ...)
        def eval_expr(expr: str):
            ex = expr.strip()
            m_add = _re.fullmatch(r"\(\+\s+([0-9.-]+)\s+([0-9.-]+)\)", ex)
            if m_add:
                v = float(m_add.group(1)) + float(m_add.group(2))
                return int(v) if v.is_integer() else v
            m_mul = _re.fullmatch(r"\(\*\s+([0-9.-]+)\s+([0-9.-]+)\)", ex)
            if m_mul:
                v = float(m_mul.group(1)) * float(m_mul.group(2))
                return int(v) if v.is_integer() else v
            m_str = _re.fullmatch(r'"([^"]*)"', ex)
            if m_str:
                return m_str.group(1)
            m_princ = _re.fullmatch(r"\(vl-princ-to-string\s+(.+)\)", ex)
            if m_princ:
                return str(eval_expr(m_princ.group(1)))
            return ex

        m_setq = _re.fullmatch(r"\(setq\s+(\S+)\s+(.+)\)", s)
        if m_setq:
            self._lisp_vars[m_setq.group(1)] = eval_expr(m_setq.group(2))
            return
        m_sv = _re.fullmatch(r'\(setvar\s+"([^"]+)"\s+(.+)\)', s)
        if m_sv:
            self.vars[m_sv.group(1).upper()] = eval_expr(m_sv.group(2))

    def SendCommand(self, Command):
        if FAIL_SEND_COMMAND:
            raise FakeComError(E_FAIL, "SendCommand failed")
        self._eval_fake_cmd(str(Command))

    def GetLispVariable(self, Name):
        if FAIL_GET_LISP_VAR:
            raise FakeComError(E_FAIL, "GetLispVariable failed")
        if Name not in self._lisp_vars:
            raise FakeComError(E_FAIL, "Unknown LISP variable")
        return self._lisp_vars[Name]

    def StartUndoMark(self):
        self.undo_marks += 1
        self.open_undo += 1

    def EndUndoMark(self):
        self.open_undo -= 1

    def Activate(self):
        self._app.ActiveDocument = self

    @property
    def ActiveLayer(self):
        return self.Layers.Item(self._active_layer)

    @ActiveLayer.setter
    def ActiveLayer(self, layer):
        if not isinstance(layer, Layer):
            raise FakeComError(DISP_E_TYPEMISMATCH, "Type mismatch.")
        self._active_layer = layer.Name

    def HandleToObject(self, handle):
        for c in self._containers():
            for e in c._items:
                if e.Handle.upper() == handle.upper():
                    return e
        raise FakeComError(E_FAIL, "Unspecified error", "Invalid handle")

    def PurgeAll(self):
        used_layers = {e.Layer.lower() for c in self._containers() for e in c._items} | {"0", self._active_layer.lower()}
        self.Layers._items = [l for l in self.Layers._items if l.Name.lower() in used_layers]
        used_blocks = {e.Name.lower() for c in self._containers() for e in c._items if e.EntityName == "AcDbBlockReference"}
        self.Blocks._items = [b for b in self.Blocks._items if b.Name.lower() in used_blocks or b.IsLayout]

    def Export(self, FileName, Extension, SelectionSet=None):
        p = Path(FileName)
        if p.suffix == "":  # the mock's chosen truth: name WITHOUT extension
            p = p.with_suffix("." + Extension.lower())
        else:
            raise FakeComError(E_FAIL, "Unspecified error", "Export failed")
        p.write_bytes(b"0\nSECTION\n" if Extension.upper() == "DXF" else b"%PDF-1.4 fake")

    def SaveAs(self, SaveFile, Version=9):
        self.FullName = SaveFile
        self.Name = os.path.basename(SaveFile)
        _STORE[os.path.normcase(SaveFile)] = {"doc": _copy.deepcopy(self, {id(self._app): self._app}), **self._serialize()}
        Path(SaveFile).write_bytes(b"AC1032 fake dwg written by tests/fake_icad.py")
        self.saved_version = Version
        self.Saved = True

    def Save(self):
        self.SaveAs(self.FullName)

    def Close(self, SaveChanges=True, File=""):
        self.closed_with = SaveChanges
        if SaveChanges:  # the documented default - the server must never rely on it
            self._app.unexpected_saves.append(self.Name)
            if self.FullName:
                self.Save()
        self._app._docs.remove(self)
        if self._app.ActiveDocument is self:
            self._app.ActiveDocument = self._app._docs[-1] if self._app._docs else None

    def _serialize(self):
        return {
            "layers": [(l.Name, l._color.ColorIndex) for l in self.Layers._items],
            "entities": [(e.EntityName, e.Layer, e.__dict__.get("TextString")) for e in self.ModelSpace._items],
        }


class Documents:
    def __init__(self, app):
        self._app = app

    @property
    def Count(self):
        return len(self._app._docs)

    def __iter__(self):
        return iter(list(self._app._docs))

    def Item(self, i):
        return self._app._docs[i]

    def Add(self):
        d = Document(self._app)
        self._app._docs.append(d)
        self._app.ActiveDocument = d
        return d

    def Open(self, File, ReadOnly=False):
        key = os.path.normcase(File)
        if not os.path.exists(File):
            raise FakeComError(E_FAIL, "Unspecified error", "File not found")
        data = _STORE.get(key)
        if data:
            # a DWG keeps everything, handles included: reopen a deep copy of the saved state
            d = _copy.deepcopy(data["doc"], {id(self._app): self._app})
            d.__dict__.pop("closed_with", None)
            d.Name, d.FullName = os.path.basename(File), File
        else:
            d = Document(self._app, os.path.basename(File), File)
        d.ReadOnly = bool(ReadOnly)
        d.Saved = True
        self._app._docs.append(d)
        self._app.ActiveDocument = d
        return d


class PlotManager:
    def __init__(self):
        self.Printer = "None"
        self.QuietErrorMode = False
        self.UseSettingsFromLayout = False
        self.layouts = None

    def SetLayoutsToPlot(self, layoutList=None):
        self.layouts = list(layoutList or [])

    def PlotToFile(self, plotFile):
        if "pdf" not in self.Printer.lower():
            raise FakeComError(E_FAIL, "Unspecified error", "Plot device cannot write PDF")
        Path(plotFile).write_bytes(b"%PDF-1.4 fake plot")


class _PrefSection:
    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)


class Preferences:
    def __init__(self):
        self.Display = _PrefSection(GraphicsWinModelBackgrndColor=0, CursorSize=5)
        self.Files = _PrefSection(SupportPath=r"C:\Program Files\PSOFT\progeCAD 2026 Professional ITA", TemplateDwgPath="")
        self.OpenSave = _PrefSection(AutoSaveInterval=10)
        self.Selection = _PrefSection(PickBoxSize=4)


class Application:
    def __init__(self, name="progeCAD", full=r"C:\Program Files\PSOFT\progeCAD 2026 Professional ITA\pcad.exe"):
        self.Name = name
        self.FullName = full
        self.Version = "26.0"
        self.ProcessID = 4242
        self.LocaleID = 1040  # it-IT
        self.Path = os.path.dirname(full)
        self.Visible = True
        self.Library = Library()
        self.PlotManager = PlotManager()
        self.Preferences = Preferences()
        self._docs: list[Document] = []
        self.Documents = Documents(self)
        self.ActiveDocument = None
        self.unexpected_saves: list[str] = []
        self.quit_called = False
        self.zoom_calls: list[tuple] = []

    def CreatePointInterface(self, x, y, z):
        return Point(x, y, z)

    def ZoomExtents(self):
        self.zoom_calls.append(("extents",))

    def ZoomWindow(self, LowerLeft, UpperRight):
        _need_point(LowerLeft, UpperRight)
        self.zoom_calls.append(("window", LowerLeft.t(), UpperRight.t()))

    def RunCommand(self, Command):
        if self.ActiveDocument is not None:
            self.ActiveDocument._eval_fake_cmd(str(Command))

    def Quit(self):
        self.quit_called = True


class FakeConnector:
    """Stands in for ComConnector."""

    def __init__(self, app: Application | None = None, running: bool = True, launchable: bool = True):
        self.app = app or Application()
        self.running = running
        self.launchable = launchable
        self.launch_calls = 0
        self.active_calls: list[str] = []
        self.pids: set = set()
        self.stuck_pid: int | None = None
        self.terminated: list = []

    def available(self):
        return True

    def get_active(self, clsid):
        self.active_calls.append(clsid)
        if not self.running:
            raise FakeComError(MK_E_UNAVAILABLE, "Operation unavailable")
        return self.app

    def launch(self, clsid):
        self.launch_calls += 1
        if self.stuck_pid is not None:  # measured: dongle dialog, COM gives up after 120 s
            self.pids = self.pids | {self.stuck_pid}
            raise FakeComError(-2146959355, "Esecuzione del server non riuscita.")
        if not self.launchable:
            raise FakeComError(-2147221005, "Invalid class string")
        self.running = True
        return self.app

    # process view used only after a failed launch
    def pcad_pids(self):
        return set(self.pids)

    def dialog_texts(self, pid):
        return ["Per favore inserisci la chiave USB"] if pid == self.stuck_pid else []

    def terminate(self, pid):
        self.terminated = self.terminated + [pid]
        self.pids = self.pids - {pid}
        return True

    # VARIANT helpers: the mock accepts plain sequences
    def double_array(self, values):
        return list(values)

    def object_array(self, objs, mode):
        return list(objs)

    def string_array(self, values):
        return list(values)

    def int16_array(self, values):
        return [int(v) for v in values]

    def variant_array(self, values):
        return list(values)

    def post_escape(self, hwnd):
        self.escapes = getattr(self, "escapes", []) + [hwnd]
        return True

    def capture_window(self, hwnd, mode="print_window"):
        if FAIL_PRINT_WINDOW and mode == "print_window":
            raise RuntimeError("PrintWindow failed in mock")
        from progecad_mcp.connector import encode_png_rgb

        w, h = 8, 6
        rows = [bytes([20, 30, 40] * w) for _ in range(h)]
        return encode_png_rgb(w, h, rows), w, h

    def put_ref(self, obj, name, value):
        setattr(obj, name, value)

    def same_object(self, a, b):
        return a is b
