"""Read DXF centreline vertices and query their geometry through MyAlignment."""
from __future__ import annotations

from bisect import bisect_right
import math

from cadgeom import Point2d
from myalignment.enitity.line_entity import LineEntity


def read_fl(doc):
    """Extract clean XY vertices and cumulative distances from an already-loaded DXF."""
    matches = [
        e for e in doc.modelspace().query("LWPOLYLINE")
        if e.dxf.layer.casefold() == "fl"
    ]
    if len(matches) != 1:
        raise ValueError(f"FL LWPOLYLINE must be exactly one (found {len(matches)})")
    ent = matches[0]
    if ent.closed or any(abs(b) > 1e-12 for _, _, b in ent.get_points("xyb")):
        raise ValueError("FL must be an open polyline without bulges")
    return measure_centerline([(float(x), float(y)) for x, y in ent.get_points("xy")])


def measure_centerline(points):
    """Remove coincident vertices and accumulate planar distances."""
    if len(points) < 2:
        raise ValueError("FL must have at least two vertices")
    clean = [points[0]]
    distances = [0.0]
    for point in points[1:]:
        length = math.dist(clean[-1], point)
        if length < 1e-8:
            continue
        clean.append(point)
        distances.append(distances[-1] + length)
    if len(clean) < 2:
        raise ValueError("FL length is zero")
    return clean, distances


def position_and_tangent_at(sta, points, distances):
    """Return (XY, unit tangent), matching final_plan_vip.position_at semantics."""
    if sta < -1e-6 or sta > distances[-1] + 1e-6:
        raise ValueError(f"STA {sta:.3f} outside FL range 0..{distances[-1]:.3f}")
    sta = max(0.0, min(sta, distances[-1]))
    idx = min(bisect_right(distances, sta) - 1, len(points) - 2)
    a, b = points[idx], points[idx + 1]
    entity = LineEntity.create(Point2d(*a), Point2d(*b))
    fraction = (sta - distances[idx]) / (distances[idx + 1] - distances[idx])
    point = entity.point_at(fraction * entity.length)
    return (point.x, point.y), entity.geometry.unit_direction


def position_at(sta, points, distances):
    """Return XY only, matching combined_plan_profile_v1_7_core.position_at."""
    return position_and_tangent_at(sta, points, distances)[0]
