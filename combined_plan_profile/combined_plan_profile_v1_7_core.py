"""v1.7 좌측 시작점 정렬 PLAN 엔진: 실제 FL 측점별 절단/회전/축척/영역 클리핑.
종단면도 영역은 예약만 하며 기존 final_plan / final_result는 변경하지 않음.
"""
from pathlib import Path
from profile_transform import DrawingMode
import argparse, math, sys
from time import perf_counter
import ezdxf
from ezdxf.math import Vec2
from .titleblock_attributes_v1_9a import update_titleblock
from .sheet_policy import make_sheet_policy
from io import StringIO
import pickle

PLAN_RECT=(35.,330.,811.,530.)
PROFILE_RECT=(35.,70.,811.,315.)

def read_fl_global_width(path):
    """Read the source FL LWPOLYLINE Global Width in source drawing units."""
    doc=ezdxf.readfile(str(path))
    ents=[e for e in doc.modelspace().query("LWPOLYLINE") if e.dxf.layer.casefold()=="fl"]
    if len(ents)!=1: raise ValueError(f"FL LWPOLYLINE 1개 필요: {len(ents)}개")
    return float(ents[0].dxf.get("const_width", 0.0))

def read_alignment(path):
    doc=ezdxf.readfile(str(path))
    ents=[e for e in doc.modelspace().query('LWPOLYLINE') if e.dxf.layer.casefold()=='fl']
    if len(ents)!=1: raise ValueError(f"FL LWPOLYLINE 1개 필요: {len(ents)}개")
    e=ents[0]
    if e.closed or any(abs(b)>1e-12 for _,_,b in e.get_points('xyb')):
        raise ValueError("FL은 열린 직선 LWPOLYLINE이어야 합니다")
    pts=[tuple(map(float,p)) for p in e.get_points('xy')]
    clean=[pts[0]]; dist=[0.]
    for p in pts[1:]:
        d=math.dist(clean[-1],p)
        if d>1e-8: clean.append(p);dist.append(dist[-1]+d)
    if len(clean)<2: raise ValueError("FL 길이 0")
    return clean,dist

def position_at(s,pts,ds):
    if s < -1e-7 or s>ds[-1]+1e-7: raise ValueError("측점이 FL 범위 밖")
    from bisect import bisect_right
    s=max(0.,min(s,ds[-1]))
    i=min(bisect_right(ds,s)-1,len(ds)-2)
    t=(s-ds[i])/(ds[i+1]-ds[i])
    a,b=pts[i],pts[i+1]
    return (a[0]+t*(b[0]-a[0]),a[1]+t*(b[1]-a[1]))

def clip(a,b,rect):
    xmin,ymin,xmax,ymax=rect; dx=b[0]-a[0];dy=b[1]-a[1]
    t0,t1=0.,1.
    for p,q in ((-dx,a[0]-xmin),(dx,xmax-a[0]),(-dy,a[1]-ymin),(dy,ymax-a[1])):
        if abs(p)<1e-12:
            if q<0:return None
        else:
            r=q/p
            if p<0:t0=max(t0,r)
            else:t1=min(t1,r)
            if t0>t1:return None
    return ((a[0]+dx*t0,a[1]+dy*t0),(a[0]+dx*t1,a[1]+dy*t1))

def make_plan_matchline_polygon(sheet_start, sheet_end, station_origin, pts, ds, transform,
                                rect=None, *, min_longitudinal_component=0.12):
    """Keep top/bottom frame horizontal; replace vertical sides with FL-normal matchlines.

    All geometry is in final sheet-paper coordinates. A near-horizontal matchline
    cannot intersect both horizontal edges reliably: fail rather than invent a frame.
    """
    from bisect import bisect_right
    rect = PLAN_RECT if rect is None else rect
    ymin, ymax = rect[1], rect[3]
    mid_y = (ymin + ymax) / 2
    edges = []
    for sta in (sheet_start, sheet_end):
        s = max(0., min(sta - station_origin, ds[-1]))
        i = min(bisect_right(ds, s) - 1, len(pts) - 2)
        a, b = pts[i], pts[i+1]
        vx, vy = b[0]-a[0], b[1]-a[1]
        norm = math.hypot(vx, vy)
        center = position_at(s, pts, ds)
        origin = transform(center)
        ahead = transform((center[0]+vx/norm, center[1]+vy/norm))
        tx, ty = ahead[0]-origin[0], ahead[1]-origin[1]
        length = math.hypot(tx, ty)
        tx, ty = tx/length, ty/length
        if abs(tx) < min_longitudinal_component:
            raise ValueError(f"STA {sta:g}: Matchline이 상하단선과 거의 평행합니다. 시트 회전/분할을 조정하세요")
        def at_y(y):
            return origin[0] - (ty/tx) * (y-origin[1])
        edges.append((at_y(ymin), at_y(ymax), origin, (tx,ty)))
    (left_bottom,left_top,_,_), (right_bottom,right_top,_,_) = edges
    if min(right_bottom-left_bottom, right_top-left_top) < 1e-5:
        raise ValueError("Matchline 경계가 교차합니다. 시트 길이/회전을 조정하세요")
    polygon = [(left_bottom,ymin),(right_bottom,ymin),
               (right_top,ymax),(left_top,ymax)]
    return polygon, edges


def clip_to_plan_polygon(a, b, edges, rect=None):
    """Clip a segment to both horizontal bounds and both FL-normal station planes."""
    from .plan_ip_lines_v1_8a import _clip_halfplane
    rect = PLAN_RECT if rect is None else rect
    segment = clip(a,b,(-1e12,rect[1],1e12,rect[3]))
    if segment is None: return None
    for (_,_,origin,tangent), keep_positive in zip(edges,(True,False)):
        segment = _clip_halfplane(*segment,origin,tangent,keep_positive)
        if segment is None: return None
    return segment


def sheet_ranges(start,end,length):
    if not (math.isfinite(start) and math.isfinite(end) and math.isfinite(length)) or end<=start or length<=0:
        raise ValueError("측점 범위와 시트 길이를 확인하세요")
    n=math.ceil((end-start)/length-1e-10)
    if n>10000:raise ValueError("시트 10000장 초과")
    return [(start+i*length,min(end,start+(i+1)*length)) for i in range(n)]

def draw_sheet_annotations(
        doc,
        horizontal_scale,
        vertical_scale,
        left_direction="서울쪽",
        right_direction="부산쪽",
        *,
        plan_rect=None,
        profile_rect=None,
        sheet_style=None,
        paper_factor=1.0
        ):
    """Draw titles and direction labels in sheet-paper millimetres (not source coordinates)."""
    from ezdxf.enums import TextEntityAlignment
    msp = doc.modelspace()

    #REG2-R3-B2-3
    if paper_factor <= 0:
        raise ValueError("paper_factor must be positive")

    title_height = (
        sheet_style.title_height / paper_factor
        if sheet_style is not None else 4.0
    )
    direction_height = (
        sheet_style.direction_height / paper_factor
        if sheet_style is not None else 5.0
    )

    layer = "ZPP_SHEET_ANNOTATION"
    if layer not in doc.layers:
        doc.layers.new(layer, dxfattribs={"color": 7})
    plan_rect = PLAN_RECT if plan_rect is None else plan_rect
    profile_rect = PROFILE_RECT if profile_rect is None else profile_rect
    factor = horizontal_scale / 1000.0
    for rect in (plan_rect, profile_rect):
        x0, y0, x1, y1 = rect
        cx = (x0 + x1) / 2
        if rect == plan_rect:
            title = f"평면도(S={horizontal_scale:,.0f})"
            msp.add_text(title, dxfattribs={"layer": layer, "height": title_height}).set_placement(
                (cx, y1 - 7.0), align=TextEntityAlignment.MIDDLE_CENTER)
        else:
            # Two stacked scale labels to the right of a vertically centered title.
            # Use separate TEXT entities for predictable AutoCAD placement.
            mid_y = y1 - 9.0
            title_x = cx - 8.0
            scale_x = cx + 3.0
            msp.add_text("종단면도", dxfattribs={"layer": layer, "height": title_height}).set_placement(
                (title_x, mid_y), align=TextEntityAlignment.MIDDLE_RIGHT)

            msp.add_text(f"(H={horizontal_scale:,.0f}",
                         dxfattribs={"layer": layer, "height": title_height}).set_placement(
                (scale_x, mid_y + 3.0), align=TextEntityAlignment.MIDDLE_LEFT)

            msp.add_text(f" V={vertical_scale:,.0f})",
                         dxfattribs={"layer": layer, "height": title_height}).set_placement(
                (scale_x, mid_y - 3.0), align=TextEntityAlignment.MIDDLE_LEFT)
        cy = (y0 + y1) / 2 + (75.0 * factor if rect == profile_rect else 0.0)
        # Horizontal direction callouts inside each drawing frame.
        # Left:  ◀ [서울쪽] ; Right: [부산쪽] ▶
        # A SOLID triangular arrow uses ACI 7 (black on white CAD paper).
        box_w, box_h, arrow_w, inset = 28.0, 11.0, 7.0, 7.0
        def direction_callout(label, left_side):
            if not label:
                return
            if left_side:
                bx = x0 + inset + arrow_w - 10.0
                tip_x = bx - arrow_w
                base_x = bx
            else:
                bx = x1 - inset - arrow_w - box_w + 10.0
                tip_x = bx + box_w + arrow_w
                base_x = bx + box_w
            by = cy - box_h / 2
            msp.add_lwpolyline([(bx, by), (bx + box_w, by),
                                (bx + box_w, by + box_h), (bx, by + box_h)],
                               close=True, dxfattribs={"layer": layer})
            # The SOLID vertex order is deliberately CAD-compatible.
            msp.add_solid([(tip_x, cy), (base_x, cy - 4.0),
                           (tip_x, cy), (base_x, cy + 4.0)],
                          dxfattribs={"layer": layer, "color": 7})
            msp.add_text(label, dxfattribs={"layer": layer, "height": direction_height,
                                           "rotation": 0}).set_placement(
                (bx + box_w / 2, cy), align=TextEntityAlignment.MIDDLE_CENTER)
        direction_callout(left_direction, True)
        direction_callout(right_direction, False)

def draw_matchline_and_north(
        doc,
        sheet_start,
        sheet_end,
        number,
        total,
        edges,
        angle,
        *,
        plan_rect=None,
        paper_factor=1.0,
        sheet_style=None
        ):
    """B.13: sheet-paper annotations; north assumes source DXF +Y is grid north.

    Labels are inset from each oblique matchline, not tied to a vertical frame.
    """
    from ezdxf.enums import TextEntityAlignment
    msp = doc.modelspace()

    #REG2-R3-B2-3
    if paper_factor <= 0:
        raise ValueError("paper_factor must be positive")

    matchline_height = (
        sheet_style.matchline_height / paper_factor
        if sheet_style is not None else 3.0
    )
    north_height = (
        sheet_style.north_height / paper_factor
        if sheet_style is not None else 5.0
    )

    ml_layer = "ZPP_MATCHLINE_LABEL"
    north_layer = "ZPP_NORTH_ARROW"
    for layer in (ml_layer, north_layer):
        if layer not in doc.layers:
            doc.layers.new(layer, dxfattribs={"color": 7})

    plan_rect = PLAN_RECT if plan_rect is None else plan_rect
    ymin, ymax = plan_rect[1], plan_rect[3]
    # Matchline labels are placed OUTSIDE each slanted polygon edge.
    # Rotation follows the boundary itself (not the plan alignment).
    label_y = (ymin + ymax) / 2.0  # B.15: matchline label at polygon vertical midpoint
    labels = ((sheet_start, edges[0], True), (sheet_end, edges[1], False))
    for sta, edge, is_start in labels:
        xb, xt, origin, tangent = edge
        dx, dy = xt - xb, ymax - ymin
        norm = math.hypot(dx, dy)
        # Left exterior / right exterior unit normals for bottom-to-top edge.
        outward = (-dy / norm, dx / norm) if is_start else (dy / norm, -dx / norm)
        x_on_line = origin[0] - (tangent[1] / tangent[0]) * (label_y - origin[1])
        x = x_on_line + outward[0] * 8.0
        y = label_y + outward[1] * 8.0
        km = int(math.floor((sta + 1e-7) / 1000.0))
        remain = sta - km * 1000.0
        if abs(remain) < 0.005:
            remain = 0.0
        text = f"Matchline STA {km}km{remain:06.2f}"
        rotation = math.degrees(math.atan2(dy, dx))
        # Keep text upright; still parallel to the matchline.
        if 90.0 < rotation <= 270.0:
            rotation -= 180.0
        msp.add_text(text, dxfattribs={"layer": ml_layer, "height": matchline_height,
                                       "rotation": rotation}).set_placement(
            (x, y), align=TextEntityAlignment.MIDDLE_CENTER)

    # North arrow: upper-right INSIDE the plan polygon, with clearance for
    # the arrowhead and N glyph, including when the plan rotates.
    arrow_y = ymax - 29.0
    right_x = edges[1][1] + (edges[1][0] - edges[1][1]) * ((ymax - arrow_y) / (ymax - ymin))
    x0 = right_x - 32.0
    y0 = arrow_y
    nx, ny = math.sin(angle), math.cos(angle)
    length = 17.0
    tip = (x0 + nx * length, y0 + ny * length)
    base = (x0, y0)
    msp.add_line(base, tip, dxfattribs={"layer": north_layer})
    # Open arrowhead, sized in sheet millimeters.
    wing = 4.0
    back = 6.0
    px, py = -ny, nx
    msp.add_line(tip, (tip[0] - nx * back + px * wing, tip[1] - ny * back + py * wing), dxfattribs={"layer": north_layer})
    msp.add_line(tip, (tip[0] - nx * back - px * wing, tip[1] - ny * back - py * wing), dxfattribs={"layer": north_layer})
    msp.add_circle(base, radius=2.0, dxfattribs={"layer": north_layer})
    msp.add_text("N", dxfattribs={"layer": north_layer, "height": north_height}).set_placement(
        (tip[0] + nx * 5.5, tip[1] + ny * 5.5), align=TextEntityAlignment.MIDDLE_CENTER)


def generate(template,plan,output_dir,*,station_origin=0.,start_sta=None,end_sta=None,
             sheet_length=200.,horizontal_scale=1000.,rotation="auto",guides=True, profile_hook=None, plan_hook=None,
             vertical_scale=400., project_name=None, route_name=None, titleblock_config=None,
             left_direction="서울쪽", right_direction="부산쪽", drawing_mode=DrawingMode.REPORT,
             prepared_plan=None,
             audit_mode: str = "file",
             audit_debug: bool = False,
             sheet_style=None,
             protected_paths=(),
             ):
    audit_mode = str(audit_mode).lower()

    if audit_mode not in {"file", "memory"}:
        raise ValueError(
            f"지원하지 않는 audit_mode: {audit_mode}"
        )
    drawing_mode = DrawingMode(drawing_mode)
    if horizontal_scale<=0:raise ValueError("축척은 양수여야 합니다")
    if prepared_plan is None:
        if plan is None:
            raise ValueError('평면선형 입력이 필요합니다.')
        pts,ds=read_alignment(plan)
        fl_global_width=read_fl_global_width(plan)
    else:
        pts,ds,fl_global_width=prepared_plan
    if not math.isfinite(fl_global_width) or fl_global_width < 0:
        raise ValueError(f"FL GLOBAL_WIDTH 값이 올바르지 않습니다: {fl_global_width}")
    start=station_origin if start_sta is None else start_sta
    end=station_origin+ds[-1] if end_sta is None else end_sta
    if start<station_origin-1e-7 or end>station_origin+ds[-1]+1e-7:
        raise ValueError("측점 범위가 FL 외부입니다")
    template_path = Path(template).resolve()
    input_paths = {template_path, *(Path(path).resolve() for path in protected_paths)}
    if plan is not None:
        plan_path = Path(plan).resolve()
        if template_path == plan_path:
            raise ValueError('템플릿과 선형 파일은 별도여야 합니다')
        input_paths.add(plan_path)
    out=Path(output_dir);out.mkdir(parents=True,exist_ok=True)
    results=[]
    ranges=sheet_ranges(start,end,sheet_length)

    # PROFILE-PERF1-P4-B-3-B
    # Read the template once, then clone independent documents.
    template_doc = ezdxf.readfile(str(template))
    template_snapshot = pickle.dumps(
        template_doc,
        protocol=pickle.HIGHEST_PROTOCOL,
    )
    del template_doc

    # FIX2-1: scaled template, sheet rectangles and paper annotations; CAD FL remains 1:1.
    policy = make_sheet_policy(horizontal_scale, vertical_scale, sheet_length) if drawing_mode is DrawingMode.CAD else None
    plan_rect = policy.plan_rect if policy else PLAN_RECT
    profile_rect = policy.profile_rect if policy else PROFILE_RECT
    paper_factor = policy.paper_factor if policy else 1.0
    for number,(sa,sb) in enumerate(ranges,1):
        # Create a fresh, independent DXF document for each sheet.
        doc = pickle.loads(template_snapshot) #P4-B-3-B: change read pikcle(only verifyed file)
        msp = doc.modelspace()
        doc.header['$INSUNITS'] = 4

        if paper_factor != 1.0:
            from ezdxf.transform import inplace
            from ezdxf.math import Matrix44
            inplace(msp, Matrix44.scale(paper_factor, paper_factor, 1.0))
        for name,color in [('ZPP_PLAN_CENTER',1),('ZPP_PLAN_AREA',3),('ZPP_PROFILE_AREA',5)]:
            if name not in doc.layers:doc.layers.new(name,dxfattribs={'color':color})
        if guides:
            x0,y0,x1,y1=profile_rect
            msp.add_lwpolyline([(x0,y0),(x1,y0),(x1,y1),(x0,y1)],close=True,
                dxfattribs={'layer':'ZPP_PROFILE_AREA'})
        # 기준방향은 시트 시작~종료점 벡터. 기존 DXF 회전이 아닌 신규 좌표 계산
        pa=position_at(sa-station_origin,pts,ds)
        pb=position_at(sb-station_origin,pts,ds)
        if rotation=="auto":
            vx,vy=pb[0]-pa[0],pb[1]-pa[1]
            if math.hypot(vx,vy)<1e-9:
                raise ValueError("시트 시작/종료 좌표 동일: 회전 방향 계산 불가")
            angle=math.atan2(vy,vx)
        else:angle=math.radians(float(rotation))
        ca,sa_s=math.cos(angle),math.sin(angle)
        anchor=pa  # 시트 시작 측점을 종단면도와 동일한 X=70mm에 배치
        cx=70. * paper_factor;cy=(plan_rect[1]+plan_rect[3])/2
        scale=1.0 if drawing_mode is DrawingMode.CAD else 1000./horizontal_scale
        def transform(p):
            dx,dy=p[0]-anchor[0],p[1]-anchor[1]
            return (cx+(dx*ca+dy*sa_s)*scale,cy+(-dx*sa_s+dy*ca)*scale)
        polygon, matchline_edges = make_plan_matchline_polygon(
            sa, sb, station_origin, pts, ds, transform, rect=plan_rect)
        if guides:
            msp.add_lwpolyline(polygon, close=True,
                               dxfattribs={'layer':'ZPP_PLAN_AREA'})
        # 시트 경계에서 FL을 정확히 자른 후 도면 좌표로 변환
        station_list=[sa]+[station_origin+d for d in ds if sa+1e-8<station_origin+d<sb-1e-8]+[sb]
        segment_count=0
        fl_sheet_width=fl_global_width*scale
        for a,b in zip(station_list,station_list[1:]):
            u=transform(position_at(a-station_origin,pts,ds))
            v=transform(position_at(b-station_origin,pts,ds))
            clipped=clip_to_plan_polygon(u,v,matchline_edges,rect=plan_rect)
            if clipped and math.dist(*clipped)>1e-8:
                # Use LWPOLYLINE, not LINE: AutoCAD Global Width is a polyline property.
                msp.add_lwpolyline(clipped, dxfattribs={
                    'layer':'ZPP_PLAN_CENTER', 'const_width':fl_sheet_width})
                segment_count+=1
        print(f"[FL GLOBAL_WIDTH] {number}시트: 원본={fl_global_width:g}, 출력={fl_sheet_width:g}, 구간={segment_count}",flush=True)
        if plan_hook is not None:
            plan_hook(doc, sa, sb, number, transform, angle)
        if profile_hook is not None:
            profile_hook(doc, sa, sb, number)
        before_annotations = set(e.dxf.handle for e in msp)

        #REG2-R3-B2-3
        draw_sheet_annotations(
            doc,
            horizontal_scale,
            vertical_scale,
            left_direction,
            right_direction,
            plan_rect=plan_rect,
            profile_rect=profile_rect,
            sheet_style=sheet_style,
            paper_factor=paper_factor,
        )

        draw_matchline_and_north(
            doc,
            sa,
            sb,
            number,
            len(ranges),
            matchline_edges,
            angle,
            plan_rect=plan_rect,
            paper_factor=paper_factor,
            sheet_style=sheet_style,
        )

        if paper_factor != 1.0:
            # Only newly created paper annotations: scale around the origin, not CAD geometry.
            from ezdxf.transform import inplace
            from ezdxf.math import Matrix44
            annotation_entities = [e for e in msp if e.dxf.handle not in before_annotations]
            # Annotation positions were generated in scaled rectangles; only glyph/offset
            # sizes need scaling. Do NOT transform coordinates here.
            for e in annotation_entities:
                if e.dxftype() in ("TEXT", "MTEXT"):
                    if e.dxftype() == "TEXT": e.dxf.height *= paper_factor
                    else: e.dxf.char_height *= paper_factor
        print(f"[B.13] {number}시트 Matchline 연결측점 및 정북 기호 배치", flush=True)
        updated = update_titleblock(doc, number=number, total=len(ranges),
            sheet_start=sa, sheet_end=sb, horizontal_scale=horizontal_scale,
            vertical_scale=vertical_scale, project_name=project_name, route_name=route_name,
            drawing_title=(titleblock_config or {}).get("drawing_title", "종평면도"),
            custom_attributes=(titleblock_config or {}).get("attributes", {}))
        print(f"[도각 속성] {number}시트: {len(updated['changes'])}개 값 변경 / {sum(updated['counts'].values())}개 태그 일치", flush=True)
        for tag, before, after in updated['changes']:
            print(f"  {tag:<18}: {before!r} → {after!r}", flush=True)
        path=out/f"종평면도({number}).dxf"
        if path.resolve() in input_paths:
            raise ValueError("입력 파일 덮어쓰기 방지")

        # PROFILE-PERF1-P5-B-2
        # DXF audit mode: file / memory

        if audit_mode == "memory":
            # Audit in-memory DXF before saving.
            t0 = perf_counter()
            audit = doc.audit()
            audit_time = perf_counter() - t0

            if audit.errors:
                raise RuntimeError(
                    f"DXF 메모리 감사 오류 {len(audit.errors)}: {path}"
                )

            t0 = perf_counter()
            doc.saveas(str(path))
            save_time = perf_counter() - t0

            if audit_debug:
                print(
                    f"[DXF AUDIT][memory] {number}시트 "
                    f"감사={audit_time:.4f}s | "
                    f"저장={save_time:.4f}s | "
                    f"합계={audit_time + save_time:.4f}s",
                    flush=True,
                )

        else:
            # Default: audit the DXF file after saving.
            t0 = perf_counter()
            doc.saveas(str(path))
            save_time = perf_counter() - t0

            t0 = perf_counter()
            saved_doc = ezdxf.readfile(str(path))
            reload_time = perf_counter() - t0

            t0 = perf_counter()
            audit = saved_doc.audit()
            audit_time = perf_counter() - t0

            if audit.errors:
                raise RuntimeError(
                    f"DXF 파일 감사 오류 {len(audit.errors)}: {path}"
                )

            if audit_debug:
                print(
                    f"[DXF AUDIT][file] {number}시트 "
                    f"저장={save_time:.4f}s | "
                    f"재로딩={reload_time:.4f}s | "
                    f"감사={audit_time:.4f}s | "
                    f"합계={save_time + reload_time + audit_time:.4f}s",
                    flush=True,
                )
        results.append((path,sa,sb,segment_count))
    return results

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--template",type=Path,default=Path(__file__).with_name("도각.dxf"))
    p.add_argument("--plan",type=Path,required=True,help="FL LWPOLYLINE을 포함하는 실제 평면선형 DXF")
    p.add_argument("--output-dir",type=Path,default=Path(__file__).parent/"출력")
    p.add_argument("--station-origin",type=float,default=0.)
    p.add_argument("--start-sta",type=float)
    p.add_argument("--end-sta",type=float)
    p.add_argument("--sheet-length",type=float,default=200.)
    p.add_argument("--horizontal-scale",type=float,default=1000.)
    p.add_argument("--rotation",default="auto",help="auto 또는 각도(도)")
    args=p.parse_args()
    for item in generate(args.template,args.plan,args.output_dir,
        station_origin=args.station_origin,start_sta=args.start_sta,end_sta=args.end_sta,
        sheet_length=args.sheet_length,horizontal_scale=args.horizontal_scale,rotation=args.rotation):
        print(item)
