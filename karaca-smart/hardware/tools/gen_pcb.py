#!/usr/bin/env python3
"""
Karaca akilli kontrol karti - PCB taslagi (v0.1) uretici.

Semadan cikarilan KiCad netlist'ini okur, footprint'leri yukler, netleri
atar ve parcalari bolgelere gore yerlestirir:

    sol   : 230V bolgesi (giris, sigortalar, varistor, triyaklar, isitici klemensleri)
    orta  : izolasyon bariyeri (HLK modulleri, role, optolar) - bariyer x = BARRIER_X
    sag   : dusuk gerilim (ESP32, regulator, watchdog, sensor/pompa devreleri, konnektorler)

Yol cizimi (routing) bu betikte YAPILMAZ; bkz. route.py.

Kullanim:
    kicad-cli sch export netlist -o /tmp/k.net ../karaca_controller.kicad_sch
    python3 gen_pcb.py /tmp/k.net
"""
import json
import os
import sys

import pcbnew

from sexp import find, find1, parse

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.normpath(os.path.join(HERE, ".."))
PROJECT = "karaca_controller"
FP_DIR = os.environ.get("KICAD_FOOTPRINT_DIR", "/usr/share/kicad/footprints")

# kart olculeri (mm) ve sayfa uzerindeki baslangic noktasi
OX, OY = 30.0, 30.0
BOARD_W, BOARD_H = 200.0, 125.0
BARRIER_X = 81.0

MAINS_NETS = {"AC_L_IN", "AC_L", "AC_N", "AC_L_PSU", "L_SW", "HEATER1_OUT", "HEATER2_OUT",
              "TRIAC1_MT2R", "TRIAC1_G", "TRIAC2_MT2R", "TRIAC2_G", "ZC_A", "ZC_B"}
POWER_NETS = {"+12V", "PUMP_V", "PUMP_SW", "GND_P", "+5V"}
BARRIER_PARTS = ["PS1", "PS2", "K1", "U1", "U2", "U3"]


def mm(v):
    return pcbnew.FromMM(v)


def pt(x, y):
    return pcbnew.VECTOR2I(mm(OX + x), mm(OY + y))


# ------------------------------------------------------------- netlist ---
def read_netlist(path):
    tree = parse(open(path, encoding="utf-8").read())
    comps = {}
    for c in find(find1(tree, "components"), "comp"):
        ref = str(find1(c, "ref")[1])
        comps[ref] = {
            "value": str(find1(c, "value")[1]),
            "footprint": str(find1(c, "footprint")[1]) if find1(c, "footprint") else "",
            "tstamp": str(find1(c, "tstamps")[1]),
            "pins": {},
        }
    nets = []
    for n in find(find1(tree, "nets"), "net"):
        name = str(find1(n, "name")[1])
        nets.append(name)
        for nd in find(n, "node"):
            ref, pin = str(find1(nd, "ref")[1]), str(find1(nd, "pin")[1])
            if ref in comps:
                comps[ref]["pins"][pin] = name
    return comps, nets


def short(net):
    return net.lstrip("/")


# ----------------------------------------------------------- geometry ---
def bbox_mm(fp):
    """Courtyard bounding box in board-local mm (falls back to body bbox)."""
    cy = fp.GetCourtyard(pcbnew.F_Cu)
    if cy.OutlineCount():
        bb = cy.BBox()
        x0, y0, x1, y1 = bb.GetLeft(), bb.GetTop(), bb.GetRight(), bb.GetBottom()
    else:
        bb = fp.GetBoundingBox(False, False)
        x0, y0, x1, y1 = bb.GetLeft(), bb.GetTop(), bb.GetRight(), bb.GetBottom()
    return (pcbnew.ToMM(x0) - OX, pcbnew.ToMM(y0) - OY, pcbnew.ToMM(x1) - OX, pcbnew.ToMM(y1) - OY)


def move_to(fp, x, y, rot=None):
    if rot is not None:
        fp.SetOrientationDegrees(rot)
    fp.SetPosition(pt(x, y))
    fp.BuildCourtyardCaches() if hasattr(fp, "BuildCourtyardCaches") else None


def place_bbox_at(fp, left, top):
    """Move footprint so its courtyard's top-left corner lands on (left, top)."""
    move_to(fp, 0, 0)
    x0, y0, _x1, _y1 = bbox_mm(fp)
    move_to(fp, left - x0, top - y0)


def pad_side(fp, comp):
    """Mean x of mains pads and LV pads for the current orientation."""
    mains, lv = [], []
    for pad in fp.Pads():
        net = short(comp["pins"].get(pad.GetNumber(), ""))
        if not net or net.startswith("unconnected-"):
            continue
        x = pcbnew.ToMM(pad.GetPosition().x) - OX
        (mains if net in MAINS_NETS else lv).append(x)
    return mains, lv


def orient_barrier(fp, comp):
    """Pick rotation so mains pads are on the left, LV pads on the right."""
    best = None
    for rot in (0, 90, 180, 270):
        move_to(fp, 0, 0, rot)
        mains, lv = pad_side(fp, comp)
        gap = min(lv) - max(mains)
        if best is None or gap > best[0]:
            best = (gap, rot)
    move_to(fp, 0, 0, best[1])
    mains, lv = pad_side(fp, comp)
    return max(mains), min(lv)


# --------------------------------------------------------------- packer ---
def pack(fps, x0, y0, x1, y1, gap=1.5, rows=None):
    """Simple shelf packer inside a rectangle. Returns list of parts that did not fit."""
    cx, cy, shelf = x0, y0, 0.0
    overflow = []
    for fp in fps:
        if fp is None:  # forced new shelf
            cx, cy, shelf = x0, cy + shelf + gap, 0.0
            continue
        move_to(fp, 0, 0)
        bx0, by0, bx1, by1 = bbox_mm(fp)
        w, h = bx1 - bx0, by1 - by0
        if cx > x0 and cx + w > x1:
            cx, cy, shelf = x0, cy + shelf + gap, 0.0
        if cy + h > y1:
            overflow.append(fp)
            continue
        place_bbox_at(fp, cx, cy)
        cx += w + gap
        shelf = max(shelf, h)
    return overflow


# --------------------------------------------------------------- board ---
def add_line(board, layer, x0, y0, x1, y1, width=0.15):
    s = pcbnew.PCB_SHAPE(board)
    s.SetShape(pcbnew.SHAPE_T_SEGMENT)
    s.SetStart(pt(x0, y0))
    s.SetEnd(pt(x1, y1))
    s.SetLayer(layer)
    s.SetWidth(mm(width))
    board.Add(s)


def add_rect(board, layer, x0, y0, x1, y1, width=0.15):
    s = pcbnew.PCB_SHAPE(board)
    s.SetShape(pcbnew.SHAPE_T_RECT)
    s.SetStart(pt(x0, y0))
    s.SetEnd(pt(x1, y1))
    s.SetLayer(layer)
    s.SetWidth(mm(width))
    board.Add(s)


def add_text(board, layer, txt, x, y, size=1.5, thick=0.25):
    t = pcbnew.PCB_TEXT(board)
    t.SetText(txt)
    t.SetLayer(layer)
    t.SetPosition(pt(x, y))
    t.SetTextSize(pcbnew.VECTOR2I(mm(size), mm(size)))
    t.SetTextThickness(mm(thick))
    t.SetHorizJustify(pcbnew.GR_TEXT_H_ALIGN_LEFT)
    board.Add(t)


def add_slot(board, fp, length_pad=1.0, width=1.2):
    """Milled isolation slot between the two pad rows of a DIP opto (Edge.Cuts)."""
    xs = [pcbnew.ToMM(p.GetPosition().x) - OX for p in fp.Pads()]
    ys = [pcbnew.ToMM(p.GetPosition().y) - OY for p in fp.Pads()]
    cx = (min(xs) + max(xs)) / 2
    y0, y1 = min(ys) - length_pad - 1.0, max(ys) + length_pad + 1.0
    add_rect(board, pcbnew.Edge_Cuts, cx - width / 2, y0, cx + width / 2, y1, width=0.1)


def add_gnd_zone(board, net, x0, y0, x1, y1, layer):
    z = pcbnew.ZONE(board)
    z.SetLayer(layer)
    z.SetNet(net)
    z.SetLocalClearance(mm(0.3))
    z.SetMinThickness(mm(0.25))
    z.SetPadConnection(pcbnew.ZONE_CONNECTION_THERMAL)
    poly = z.Outline()
    poly.NewOutline()
    for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        poly.Append(mm(OX + x), mm(OY + y))
    board.Add(z)
    return z


def write_project(path):
    """KiCad 7 project with net classes (track widths/clearances)."""
    def cls(name, clearance, track, via_d=0.8, via_drill=0.4):
        return {"name": name, "clearance": clearance, "track_width": track,
                "via_diameter": via_d, "via_drill": via_drill,
                "microvia_diameter": 0.3, "microvia_drill": 0.1,
                "diff_pair_width": 0.2, "diff_pair_gap": 0.25, "diff_pair_via_gap": 0.25,
                "wire_width": 6, "bus_width": 12, "line_style": 0,
                "schematic_color": "rgba(0, 0, 0, 0.000)", "pcb_color": "rgba(0, 0, 0, 0.000)"}

    pro = {}
    if os.path.exists(path):
        pro = json.load(open(path, encoding="utf-8"))
    pro.setdefault("meta", {"filename": PROJECT + ".kicad_pro", "version": 1})
    pro["net_settings"] = {
        "meta": {"version": 3},
        "classes": [cls("Default", 0.2, 0.3), cls("Mains", 0.5, 2.0, 1.6, 0.8), cls("Power", 0.3, 1.0, 1.0, 0.5)],
        "net_colors": None,
        "netclass_assignments": None,
        "netclass_patterns": [{"netclass": "Mains", "pattern": "/" + n} for n in sorted(MAINS_NETS)] +
                             [{"netclass": "Power", "pattern": n if n.startswith("+") else "/" + n}
                              for n in sorted(POWER_NETS)],
    }
    pro.setdefault("board", {})
    pro["board"]["design_settings"] = {
        "rules": {"min_clearance": 0.2, "min_track_width": 0.2, "min_via_diameter": 0.6,
                  "min_through_hole_diameter": 0.2, "min_copper_edge_clearance": 0.5,
                  "min_hole_clearance": 0.25, "min_hole_to_hole": 0.25},
        "defaults": {"board_outline_line_width": 0.1, "copper_line_width": 0.2,
                     "silk_line_width": 0.15, "silk_text_size_h": 1.0, "silk_text_size_v": 1.0,
                     "silk_text_thickness": 0.15},
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(pro, f, indent=2)
        f.write("\n")


DRU = """(version 1)

# 230V ile dusuk gerilim arasi izolasyon (takviyeli izolasyon icin >= 6 mm creepage).
# Bos (unconnected) pinler haric: bunlar fiziksel olarak parcanin sebeke tarafindadir.
(rule "Sebeke-DusukGerilim izolasyon"
  (constraint clearance (min 6mm))
  (condition "A.NetClass == 'Mains' && B.NetClass != 'Mains' && B.Type != 'Edge' && !(B.NetName == 'unconnected-*')"))

# Sebeke iletkenleri arasi (L-N, faz-yuk): yol ve bakir icin >= 2 mm.
# Ayni parcanin pinleri (TO-220, DIP) kilif geometrisiyle sabit oldugu icin pad-pad haric.
(rule "Sebeke-Sebeke"
  (constraint clearance (min 2mm))
  (condition "A.NetClass == 'Mains' && B.NetClass == 'Mains' && (A.Type != 'Pad' || B.Type != 'Pad')"))

# Sebeke iletkenleri kart kenarina en az 2.5 mm
(rule "Sebeke-kenar"
  (constraint edge_clearance (min 2.5mm))
  (condition "A.NetClass == 'Mains'"))
"""


# ------------------------------------------------------------------ main ---
def main(netlist):
    comps, nets = read_netlist(netlist)
    board = pcbnew.BOARD()
    board.SetCopperLayerCount(2)

    netinfo = {}
    for n in nets:
        ni = pcbnew.NETINFO_ITEM(board, n)
        board.Add(ni)
        netinfo[n] = ni

    fps = {}
    for ref, c in sorted(comps.items()):
        lib, name = c["footprint"].split(":", 1)
        fp = pcbnew.FootprintLoad(os.path.join(FP_DIR, lib + ".pretty"), name)
        if fp is None:
            raise SystemExit("footprint bulunamadi: " + c["footprint"])
        fp.SetReference(ref)
        fp.SetValue(c["value"])
        fp.SetFPIDAsString(c["footprint"])
        fp.SetPath(pcbnew.KIID_PATH("/" + c["tstamp"]))
        board.Add(fp)
        for pad in fp.Pads():
            net = c["pins"].get(pad.GetNumber())
            if net:
                pad.SetNet(netinfo[net])
        fps[ref] = fp

    # --- barrier column -------------------------------------------------
    y = 3.0
    for ref in BARRIER_PARTS:
        fp = fps[ref]
        mx, lx = orient_barrier(fp, comps[ref])
        mid = (mx + lx) / 2
        move_to(fp, BARRIER_X - mid, 0)
        _x0, y0, _x1, y1 = bbox_mm(fp)
        move_to(fp, BARRIER_X - mid, y - y0)
        y += (y1 - y0) + 3.0
    barrier_bottom = y

    # --- mains region (left) ------------------------------------------------
    for ref in ("J1", "J2", "J3"):
        fps[ref].SetOrientationDegrees(90)  # kablo girisi sol kenardan
    mains_order = ["J1", "F1", None, "RV1", "F2", None,
                   "J2", "Q2", "R3", "R4", None,
                   "J3", "Q3", "R6", "R7", None,
                   "R8", "R9"]
    left = [fps[r] if r else None for r in mains_order]
    over = pack(left, 3.0, 3.0, 56.0, BOARD_H - 9.0, gap=4.0)
    if over:
        raise SystemExit("230V bolgesine sigmadi: %s" % [f.GetReference() for f in over])

    # --- low-voltage region (right) -------------------------------------------
    esp = fps["U5"]
    move_to(esp, 0, 0, 0)
    ex0, ey0, ex1, _ey1 = bbox_mm(esp)
    move_to(esp, BOARD_W - 1.0 - ex1, 0.0 - ey0)          # anten ust kenarda
    esp_left = bbox_mm(esp)[0]
    esp_bottom = bbox_mm(esp)[3]

    # dusuk gerilim bolgesi HLK modullerinin sag kenarindan sonra baslar
    lv_x0 = max(bbox_mm(fps[r])[2] for r in ("PS1", "PS2")) + 2.0
    power_grp = ["U4", "C3", "C4", "C5", "C6", "C7", "R11"]
    over = pack([fps[r] for r in power_grp], lv_x0, 3.0, esp_left - 1.5, 40.0, gap=1.5)

    conns_bottom = ["J5", "J6", "J8", "J7", "J10", "J11", "J12"]
    conns_right = ["J9", "J13", "J14", "J15", "J16"]
    rest = [r for r in sorted(fps, key=lambda r: (r.rstrip("0123456789"), int(''.join(ch for ch in r if ch.isdigit()) or 0)))
            if r not in BARRIER_PARTS + mains_order + power_grp + conns_bottom + conns_right + ["U5"]
            and not r.startswith("H")]
    # functional ordering: watchdog, opto drivers, MCU support, sensors, pump, panel
    order = ["Q1", "D1", "D2", "D3", "C1", "C2", "R1", None,
             "R2", "R5", "R10", "R12", "C8", "R13", "R14", "D4", "SW1", "SW2", "J4", None,
             "R15", "R16", "C9", "R17", "R18", "C10", "R19", "R20", "R21", "R22", "C11", "Q4",
             "R23", "R24", "C12", None,
             "Q5", "D5", "R30", "R31", "R32", "R33", "R25", "R26", "R27", "R28", "R29",
             "R34", "R35", "R36"]
    missing = [r for r in rest if r not in order]
    order += missing
    # konnektorler: once alt kenar (soldan saga), sigmayanlar sag kenar (yukaridan asagi)
    edge_conns = conns_bottom + conns_right
    corner = 10.0  # sag-alt kosede montaj deligi
    bx = lv_x0
    right_list = []
    for r in edge_conns:
        fp = fps[r]
        move_to(fp, 0, 0, 0)
        x0, y0, x1, y1 = bbox_mm(fp)
        if not right_list and bx + (x1 - x0) <= BOARD_W - corner:
            move_to(fp, bx - x0, BOARD_H - 1.5 - y1)
            bx += (x1 - x0) + 1.5
        else:
            right_list.append(r)
    bottom_conn_top = min(bbox_mm(fps[r])[1] for r in edge_conns if r not in right_list)
    ry = esp_bottom + 3.0
    for r in right_list:
        fp = fps[r]
        move_to(fp, 0, 0, 90)
        x0, y0, x1, y1 = bbox_mm(fp)
        if ry + (y1 - y0) > BOARD_H - corner:
            raise SystemExit("konnektorler kenarlara sigmadi: %s" % r)
        move_to(fp, BOARD_W - 1.5 - x1, ry - y0)
        ry += (y1 - y0) + 1.5
    right_conn_left = min([bbox_mm(fps[r])[0] for r in right_list] or [BOARD_W - 1.0])
    over = pack([fps[r] if r else None for r in order],
                lv_x0, max(42.0, esp_bottom + 2.0), right_conn_left - 2.0, bottom_conn_top - 2.0, gap=1.5)
    if over:
        # second chance: strip between power group and ESP bottom
        over = pack(over, lv_x0, 25.0, esp_left - 1.5, 41.0, gap=1.5)
    if over:
        raise SystemExit("dusuk gerilim bolgesine sigmadi: %s" % [f.GetReference() for f in over])

    # --- mounting holes -------------------------------------------------------
    for i, (x, y) in enumerate(((4.5, BOARD_H - 4.5), (BOARD_W - 4.5, BOARD_H - 4.5),
                                (45.0, BOARD_H - 4.5)), 1):
        h = pcbnew.FootprintLoad(os.path.join(FP_DIR, "MountingHole.pretty"), "MountingHole_3.2mm_M3")
        h.SetReference("H%d" % i)
        h.SetValue("M3")
        board.Add(h)
        move_to(h, x, y)

    # --- outline, slots, markings -----------------------------------------------
    add_rect(board, pcbnew.Edge_Cuts, 0, 0, BOARD_W, BOARD_H, width=0.1)
    for ref in ("U1", "U2", "U3"):
        add_slot(board, fps[ref])
    sil = pcbnew.F_SilkS
    add_line(board, sil, BARRIER_X, 0.5, BARRIER_X, BOARD_H - 0.5, width=0.3)
    add_text(board, sil, "!! 230V - DOKUNMAYIN !!", 10.0, BOARD_H - 3.0, size=1.6, thick=0.3)
    add_text(board, sil, "IZOLASYON BARIYERI", BARRIER_X + 1.0, BOARD_H - 3.0, size=1.0, thick=0.2)
    add_text(board, sil, "KARACA SMART v0.1 TASLAK", lv_x0, bottom_conn_top - 1.2, size=1.2, thick=0.2)

    # bariyer boyunca yol/via gecisi yasak serit (her iki katman)
    ko = pcbnew.ZONE(board)
    ko.SetIsRuleArea(True)
    ko.SetDoNotAllowTracks(True)
    ko.SetDoNotAllowVias(True)
    ko.SetDoNotAllowCopperPour(True)
    ko.SetDoNotAllowPads(False)
    ko.SetDoNotAllowFootprints(False)
    cu = pcbnew.LSET()
    cu.AddLayer(pcbnew.F_Cu)
    cu.AddLayer(pcbnew.B_Cu)
    ko.SetLayerSet(cu)
    ko.SetZoneName("IZOLASYON_SERIDI")
    kpoly = ko.Outline()
    kpoly.NewOutline()
    for x, y in ((BARRIER_X - 3.0, 0.0), (BARRIER_X + 3.0, 0.0), (BARRIER_X + 3.0, BOARD_H), (BARRIER_X - 3.0, BOARD_H)):
        kpoly.Append(mm(OX + x), mm(OY + y))
    board.Add(ko)

    # GND zone on bottom layer of LV region only
    lv_zone_x0 = BARRIER_X + 8.0  # opto LED pinlerinin disinda kalir
    add_gnd_zone(board, netinfo["GND"], lv_zone_x0, 0.5, BOARD_W - 0.5, BOARD_H - 0.5, pcbnew.B_Cu)

    # --- save + rules + project ---------------------------------------------------
    pcb_path = os.path.join(OUT_DIR, PROJECT + ".kicad_pcb")
    with open(os.path.join(OUT_DIR, PROJECT + ".kicad_dru"), "w", encoding="utf-8") as f:
        f.write(DRU)
    board.SetFileName(pcb_path)
    pcbnew.SaveBoard(pcb_path, board)
    # SaveBoard proje dosyasini varsayilanlarla yazar; net siniflari ve kurallar sonra eklenir
    write_project(os.path.join(OUT_DIR, PROJECT + ".kicad_pro"))
    # zon doldurma, proje ile yuklenmis bir kart uzerinde guvenli calisir
    board = pcbnew.LoadBoard(pcb_path)
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    pcbnew.SaveBoard(pcb_path, board)
    print("yazildi:", pcb_path)
    print("bariyer kolonu alt kenari: %.1f mm (kart yuksekligi %.1f)" % (barrier_bottom, BOARD_H))


if __name__ == "__main__":
    main(sys.argv[1])
