#!/usr/bin/env python3
"""
Karaca Hatir Plus 5in1 - yeni kontrol karti, ilk sema taslagi (v0.1) uretici.

Sema KiCad 7 formatinda (.kicad_sch) uretilir. Baglantilar net etiketleri
(label) ile yapilir: her pine kisa bir tel ve net adi verilir. Boylece sema
kod icinden kolayca degistirilebilir; KiCad'de acildiginda normal bir sema
olarak duzenlenebilir.

Kullanim:
    python3 gen_schematic.py            # ../karaca_controller.kicad_sch uretir
"""
import os
import uuid as _uuid

from sexp import Q, dump, find, find1, parse

LIB_DIR = os.environ.get("KICAD_SYMBOL_DIR", "/usr/share/kicad/symbols")
OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
PROJECT = "karaca_controller"
POWER_NETS = {"GND": "power:GND", "+3V3": "power:+3V3", "+5V": "power:+5V", "+12V": "power:+12V"}
GRID = 1.27


_UID_NS = _uuid.UUID("6f1c3b52-8d0e-4f4e-9a57-6b1d2f0a7c11")
_uid_n = [0]


def uid():
    """Deterministic UUIDs so regenerating gives a stable git diff."""
    _uid_n[0] += 1
    return Q(str(_uuid.uuid5(_UID_NS, str(_uid_n[0]))))


def snap(v):
    return round(round(v / GRID) * GRID, 4)


# ---------------------------------------------------------------- library ---
_lib_cache = {}


def _load_lib(lib):
    if lib not in _lib_cache:
        tree = parse(open(os.path.join(LIB_DIR, lib + ".kicad_sym"), encoding="utf-8").read())
        _lib_cache[lib] = {s[1]: s for s in find(tree, "symbol")}
    return _lib_cache[lib]


def _rename_units(node, old, new):
    for x in node:
        if isinstance(x, list) and x and x[0] == "symbol" and isinstance(x[1], str) and x[1].startswith(old + "_"):
            x[1] = Q(new + x[1][len(old):])


def flat_symbol(lib_id):
    """Return a flattened copy of a library symbol (resolves `extends`)."""
    import copy

    lib, name = lib_id.split(":", 1)
    syms = _load_lib(lib)
    sym = copy.deepcopy(syms[name])
    ext = find1(sym, "extends")
    if ext:
        parent = flat_symbol(lib + ":" + ext[1])
        parent_name = parent[1].split(":", 1)[1]
        child_props = {p[1]: p for p in find(sym, "property")}
        out = ["symbol", Q(name)]
        for x in parent[2:]:
            if isinstance(x, list) and x[0] == "property" and x[1] in child_props:
                out.append(child_props.pop(x[1]))
            else:
                out.append(x)
        out.extend(child_props.values())
        _rename_units(out, parent_name, name)
        sym = out
    sym[1] = Q(lib_id)
    return sym


def symbol_pins(sym):
    pins = {}

    def walk(n):
        for x in n:
            if isinstance(x, list):
                if x and x[0] == "pin":
                    at = find1(x, "at")
                    num = find1(x, "number")[1]
                    name = find1(x, "name")[1]
                    pins.setdefault(str(num), (float(at[1]), float(at[2]), int(float(at[3])), str(name), x[1]))
                else:
                    walk(x)

    walk(sym)
    return pins


# ------------------------------------------------------------------ model ---
FP_DEFAULT = {
    "Device:R": "Resistor_SMD:R_0805_2012Metric",
    "Device:C": "Capacitor_SMD:C_0805_2012Metric",
    "Device:C_Polarized": "Capacitor_THT:CP_Radial_D8.0mm_P3.50mm",
    "Device:D": "Diode_SMD:D_SOD-123",
    "Device:D_Schottky": "Diode_SMD:D_SOD-123",
    "Device:LED": "LED_SMD:LED_0805_2012Metric",
    "Device:Fuse": "Fuse:Fuseholder_Clip-5x20mm_Littelfuse_111_Inline_P20.00x5.00mm_D1.05mm_Horizontal",
    "Device:Varistor": "Varistor:RV_Disc_D15.5mm_W4.4mm_P7.5mm",
    "Relay_SolidState:MOC3063M": "Package_DIP:DIP-6_W10.16mm",
    "Isolator:LTV-814": "Package_DIP:DIP-4_W10.16mm",
    "Switch:SW_Push": "Button_Switch_THT:SW_PUSH_6mm",
    "Connector:Screw_Terminal_01x02":
        "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-2-5.08_1x02_P5.08mm_Horizontal",
}
for _n in range(2, 7):
    FP_DEFAULT["Connector_Generic:Conn_01x%02d" % _n] = \
        "Connector_JST:JST_XH_B%dB-XH-A_1x%02d_P2.50mm_Vertical" % (_n, _n)
FP_MAINS_R = "Resistor_THT:R_Axial_DIN0309_L9.0mm_D3.2mm_P12.70mm_Horizontal"


class Part:
    def __init__(self, ref, lib_id, value, nets, text_side=None, footprint=""):
        self.ref, self.lib_id, self.value, self.nets = ref, lib_id, value, nets
        self.text_side = text_side
        self.sym = flat_symbol(lib_id)
        if not footprint:
            footprint = FP_DEFAULT.get(lib_id, "")
        if not footprint:
            footprint = next((str(p[2]) for p in find(self.sym, "property") if p[1] == "Footprint"), "")
        self.footprint = footprint
        self.pins = symbol_pins(self.sym)
        for p in nets:
            if p not in self.pins:
                raise KeyError("%s: pin %s yok (%s)" % (ref, p, lib_id))


OUTWARD = {0: (-1, 0), 180: (1, 0), 90: (0, 1), 270: (0, -1)}  # pin angle -> outward dir (sch coords)
STUB = 2.54


def text_len(s):
    return len(s) * 1.1 + 1.5


def part_geometry(part):
    """Pin endpoints (relative, sch coords) and bounding box incl. labels."""
    pts = []
    xs, ys = [], []
    for num, (px, py, ang, _n, _t) in part.pins.items():
        x, y = px, -py
        xs.append(x)
        ys.append(y)
        net = part.nets.get(num)
        dx, dy = OUTWARD[ang]
        ex, ey = x + dx * STUB, y + dy * STUB
        pts.append((x, y))
        pts.append((ex, ey))
        if net and net != "NC":
            L = 4.0 if net in POWER_NETS else text_len(net)
            pts.append((ex + dx * L, ey + dy * L))
            if dx:
                pts += [(ex, ey - 1.8), (ex, ey + 1.8)]
            else:
                pts += [(ex - 1.8, ey), (ex + 1.8, ey)]
    bx0, bx1 = min(xs) - 2.54, max(xs) + 2.54
    by0, by1 = min(ys) - 2.54, max(ys) + 2.54
    if part.lib_id.startswith(("Connector", "Connector_Generic")):
        bx1 += 4
    body = (bx0, by0, bx1, by1)
    # text placement
    outs = {OUTWARD[a] for (_x, _y, a, _n, _t) in part.pins.values()}
    side = part.text_side
    if isinstance(side, list):
        return None, side
    if side is None:
        for cand, d in (("right", (1, 0)), ("left", (-1, 0)), ("top", (0, -1)), ("bottom", (0, 1))):
            if d not in outs:
                side = cand
                break
    tw = max(text_len(part.ref), text_len(part.value))
    if side == "right":
        tpos = [(bx1 + 0.5, -1.27, "left"), (bx1 + 0.5, 1.27, "left")]
        pts += [(bx1 + 0.5 + tw, -2.5), (bx1 + 0.5 + tw, 2.5)]
    elif side == "left":
        tpos = [(bx0 - 0.5, -1.27, "right"), (bx0 - 0.5, 1.27, "right")]
        pts += [(bx0 - 0.5 - tw, -2.5), (bx0 - 0.5 - tw, 2.5)]
    elif side == "top":
        tpos = [((bx0 + bx1) / 2, by0 - 3.2, "center"), ((bx0 + bx1) / 2, by0 - 1.0, "center")]
        pts += [((bx0 + bx1) / 2 - tw / 2, by0 - 4.5), ((bx0 + bx1) / 2 + tw / 2, by0)]
    else:
        tpos = [((bx0 + bx1) / 2, by1 + 1.5, "center"), ((bx0 + bx1) / 2, by1 + 3.7, "center")]
        pts += [((bx0 + bx1) / 2 - tw / 2, by1), ((bx0 + bx1) / 2 + tw / 2, by1 + 4.5)]
    xs2 = [p[0] for p in pts] + [bx0, bx1]
    ys2 = [p[1] for p in pts] + [by0, by1]
    return (min(xs2), min(ys2), max(xs2), max(ys2)), tpos


def part_bbox(part):
    """Bounding box + text positions; custom text positions use the default box."""
    box, tpos = part_geometry(part)
    if box is None:
        saved, part.text_side = part.text_side, "top"
        box, _ = part_geometry(part)
        part.text_side = saved
    return box, tpos


# --------------------------------------------------------------- emitter ---
class Sheet:
    def __init__(self, paper, title, rev, date, comments):
        self.root = uid()
        self.items = []
        self.lib_symbols = {}
        self.paper, self.title, self.rev, self.date, self.comments = paper, title, rev, date, comments
        self.pwr_count = 0
        self.flg_count = 0

    def _effects(self, size=1.27, justify=None, hide=False, bold=False):
        font = ["font", ["size", size, size]]
        if bold:
            font.append("bold")
        e = ["effects", font]
        if justify:
            e.append(["justify"] + justify.split())
        if hide:
            e.append("hide")
        return e

    def _use(self, sym):
        self.lib_symbols.setdefault(str(sym[1]), sym)

    def place(self, part, x, y, tpos):
        self._use(part.sym)
        node = ["symbol", ["lib_id", Q(part.lib_id)], ["at", x, y, 0], ["unit", 1],
                ["in_bom", "yes"], ["on_board", "yes"], ["dnp", "no"], ["uuid", uid()]]
        (rx, ry, rj), (vx, vy, vj) = tpos
        jr = None if rj == "center" else rj
        jv = None if vj == "center" else vj
        node.append(["property", Q("Reference"), Q(part.ref), ["at", snap(x + rx), y + ry, 0], self._effects(justify=jr)])
        node.append(["property", Q("Value"), Q(part.value), ["at", snap(x + vx), y + vy, 0], self._effects(justify=jv)])
        node.append(["property", Q("Footprint"), Q(part.footprint), ["at", x, y, 0], self._effects(hide=True)])
        node.append(["property", Q("Datasheet"), Q(""), ["at", x, y, 0], self._effects(hide=True)])
        for num in part.pins:
            node.append(["pin", Q(num), ["uuid", uid()]])
        node.append(["instances", ["project", Q(PROJECT), ["path", Q("/" + self.root),
                                                           ["reference", Q(part.ref)], ["unit", 1]]]])
        self.items.append(node)
        for num, (px, py, ang, _n, _t) in part.pins.items():
            net = part.nets.get(num)
            if net is None:
                continue
            ax, ay = x + px, y - py
            if net == "NC":
                self.items.append(["no_connect", ["at", ax, ay], ["uuid", uid()]])
                continue
            dx, dy = OUTWARD[ang]
            ex, ey = ax + dx * STUB, ay + dy * STUB
            self.wire(ax, ay, ex, ey)
            if net in POWER_NETS:
                self.power(net, ex, ey, (dx, dy))
            else:
                self.label(net, ex, ey, (dx, dy))

    def wire(self, x1, y1, x2, y2):
        self.items.append(["wire", ["pts", ["xy", x1, y1], ["xy", x2, y2]],
                           ["stroke", ["width", 0], ["type", "default"]], ["uuid", uid()]])

    def label(self, net, x, y, d):
        ang = {(1, 0): 0, (-1, 0): 180, (0, -1): 90, (0, 1): 270}[d]
        just = "left bottom" if ang in (0, 90) else "right bottom"
        self.items.append(["label", Q(net), ["at", x, y, ang], ["fields_autoplaced"],
                           self._effects(justify=just), ["uuid", uid()]])

    def power(self, net, x, y, d, flag=False):
        lib_id = "power:PWR_FLAG" if flag else POWER_NETS[net]
        sym = flat_symbol(lib_id)
        self._use(sym)
        if lib_id == "power:GND":
            rot = {(0, 1): 0, (1, 0): 90, (0, -1): 180, (-1, 0): 270}[d]
        else:
            rot = {(0, -1): 0, (-1, 0): 90, (0, 1): 180, (1, 0): 270}[d]
        if flag:
            self.flg_count += 1
            ref = "#FLG%02d" % self.flg_count
            value = "PWR_FLAG"
        else:
            self.pwr_count += 1
            ref = "#PWR%03d" % self.pwr_count
            value = net
        tx, ty = x + d[0] * 5.0, y + d[1] * 5.0
        node = ["symbol", ["lib_id", Q(lib_id)], ["at", x, y, rot], ["unit", 1],
                ["in_bom", "yes"], ["on_board", "yes"], ["dnp", "no"], ["uuid", uid()],
                ["property", Q("Reference"), Q(ref), ["at", x, y, 0], self._effects(hide=True)],
                ["property", Q("Value"), Q(value), ["at", snap(tx), snap(ty), 0], self._effects(size=1.0)],
                ["property", Q("Footprint"), Q(""), ["at", x, y, 0], self._effects(hide=True)],
                ["property", Q("Datasheet"), Q(""), ["at", x, y, 0], self._effects(hide=True)],
                ["pin", Q("1"), ["uuid", uid()]],
                ["instances", ["project", Q(PROJECT), ["path", Q("/" + self.root),
                                                       ["reference", Q(ref)], ["unit", 1]]]]]
        self.items.append(node)

    def pwr_flag(self, net, x, y):
        """PWR_FLAG on a net via a short wire + label/power symbol."""
        self.power(net, x, y, (0, -1), flag=True)
        self.wire(x, y, x, y + STUB)
        if net in POWER_NETS:
            self.power(net, x, y + STUB, (0, 1))
        else:
            self.label(net, x, y + STUB, (0, 1))

    def text(self, s, x, y, size=1.5, bold=False, justify="left bottom"):
        self.items.append(["text", Q(s), ["at", x, y, 0],
                           self._effects(size=size, justify=justify, bold=bold), ["uuid", uid()]])

    def rect(self, x0, y0, x1, y1, danger=False):
        self.items.append(["rectangle", ["start", x0, y0], ["end", x1, y1],
                           ["stroke", ["width", 0.5 if danger else 0.25], ["type", "dash"],
                            ["color", 200, 0, 0, 1] if danger else ["color", 0, 0, 132, 1]],
                           ["fill", ["type", "none"]], ["uuid", uid()]])

    def render(self):
        tb = ["title_block", ["title", Q(self.title)], ["date", Q(self.date)], ["rev", Q(self.rev)]]
        for i, c in enumerate(self.comments, 1):
            tb.append(["comment", i, Q(c)])
        doc = ["kicad_sch", ["version", 20230121], ["generator", "eeschema"], ["uuid", self.root],
               ["paper", Q(self.paper)], tb, ["lib_symbols"] + list(self.lib_symbols.values())]
        doc += self.items
        doc.append(["sheet_instances", ["path", Q("/"), ["page", Q("1")]]])
        return dump(doc) + "\n"


# ------------------------------------------------------------------ layout ---
BREAK = object()  # parca listesinde yeni satira gecis


class Block:
    def __init__(self, title, parts, width, danger=False, note=None, flags=()):
        self.title, self.parts, self.width, self.danger, self.note = title, parts, width, danger, note
        self.flags = flags


def layout(sheet, blocks, origin_x, origin_y, sheet_w, gap=8.0):
    """Flow blocks left->right, wrapping into rows; parts packed in shelves."""
    bx, by, row_h = origin_x, origin_y, 0.0
    for blk in blocks:
        # pack parts
        placed, cx, cy, shelf_h = [], 0.0, 12.0, 0.0
        for p in blk.parts:
            if p is BREAK:
                cx, cy, shelf_h = 0.0, cy + shelf_h + 4.0, 0.0
                continue
            (x0, y0, x1, y1), tpos = part_bbox(p)
            w, h = x1 - x0, y1 - y0
            if cx > 0 and cx + w > blk.width:
                cx, cy, shelf_h = 0.0, cy + shelf_h + 4.0, 0.0
            placed.append((p, cx - x0, cy - y0, tpos))
            cx += w + 4.0
            shelf_h = max(shelf_h, h)
        fx = 0.0
        flag_y = cy + shelf_h + 6.0
        flag_h = 26.0 if blk.flags else 2.0
        blk_h = cy + shelf_h + flag_h
        if blk.note:
            blk_h += 3.0 * (blk.note.count("\n") + 1) + 3
        if bx > origin_x and bx + blk.width > origin_x + sheet_w:
            bx, by, row_h = origin_x, by + row_h + gap, 0.0
        sheet.rect(bx - 3, by - 3, bx + blk.width + 3, by + blk_h, danger=blk.danger)
        sheet.text(blk.title, bx, by + 4, size=2.2, bold=True)
        for p, ox, oy, tpos in placed:
            sheet.place(p, snap(bx + 2 + ox), snap(by + oy), tpos)
        for net in blk.flags:
            sheet.pwr_flag(net, snap(bx + 4 + fx), snap(by + flag_y))
            fx += 22
        if blk.note:
            ny = by + cy + shelf_h + flag_h + 1
            sheet.text(blk.note, bx, ny, size=1.4, justify="left top")
        bx += blk.width + gap
        row_h = max(row_h, blk_h)
    return by + row_h


# ------------------------------------------------------------- the design ---
def R(ref, val, a, b, **kw):
    return Part(ref, "Device:R", val, {"1": a, "2": b}, **kw)


def C(ref, val, a, b, **kw):
    return Part(ref, "Device:C", val, {"1": a, "2": b}, **kw)


def CP(ref, val, pos, neg, **kw):
    return Part(ref, "Device:C_Polarized", val, {"1": pos, "2": neg}, **kw)


def D(ref, val, k, a, lib="Device:D", **kw):
    return Part(ref, lib, val, {"1": k, "2": a}, **kw)


def NMOS(ref, g, s, d, val="AO3400A"):
    return Part(ref, "Transistor_FET:AO3400A", val, {"1": g, "2": s, "3": d})


def CONN(ref, n, val, nets, screw=False):
    lib = ("Connector:Screw_Terminal_01x%02d" if screw else "Connector_Generic:Conn_01x%02d") % n
    return Part(ref, lib, val, {str(i + 1): net for i, net in enumerate(nets)})


def triac_channel(idx, gpio, heater_net, j_ref, j_val, refs):
    u, r_led, r_mt2, q, r_g = refs
    a = "TRIAC%d_LED_A" % idx
    mt2r = "TRIAC%d_MT2R" % idx
    g = "TRIAC%d_G" % idx
    return [
        R(r_led, "150R", gpio, a),
        Part(u, "Relay_SolidState:MOC3063M", "MOC3063M", {"1": a, "2": "GND", "4": g, "6": mt2r}),
        R(r_mt2, "360R 0.5W", "L_SW", mt2r, footprint=FP_MAINS_R),
        Part(q, "Triac_Thyristor:BTA16-600BW", "BTA16-600BW", {"2": "L_SW", "1": heater_net, "3": g}),
        R(r_g, "330R", g, heater_net, footprint="Resistor_SMD:R_1206_3216Metric"),
        CONN(j_ref, 2, j_val, [heater_net, "AC_N"], screw=True),
    ]


def design():
    blocks = []

    blocks.append(Block(
        "1) 230V GIRIS + KORUMA + BESLEME   [!] SEBEKE GERILIMI", [
            CONN("J1", 2, "AC giris (L, N)", ["AC_L_IN", "AC_N"], screw=True),
            Part("F1", "Device:Fuse", "T10A 250V", {"1": "AC_L_IN", "2": "AC_L"}),
            Part("RV1", "Device:Varistor", "S14K275", {"1": "AC_L", "2": "AC_N"}),
            Part("F2", "Device:Fuse", "T1A 250V (TR5)", {"1": "AC_L", "2": "AC_L_PSU"},
                 footprint="Fuse:Fuse_Littelfuse_372_D8.50mm"),
            Part("PS1", "Converter_ACDC:HLK-10M05", "HLK-10M05 (5V 2A)",
                 {"1": "AC_L_PSU", "2": "AC_N", "3": "GND", "4": "+5V"}),
            Part("PS2", "Converter_ACDC:HLK-10M12", "HLK-10M12 (12V 0.8A)",
                 {"1": "AC_L_PSU", "2": "AC_N", "3": "GND_P", "4": "+12V"}),
        ], 250, danger=True,
        note="PE (toprak) dogrudan makine govdesine baglanir, karttan gecmez.\n"
             "230V ile dusuk gerilim arasi: en az 6 mm creepage + kart yarigi (slot).",
        flags=("AC_L_PSU", "AC_N")))

    blocks.append(Block(
        "2) ANA GUVENLIK ROLESI + DONANIM WATCHDOG", [
            Part("K1", "Relay:FINDER-40.31", "Finder 40.31 5V 10A",
                 {"11": "AC_L", "14": "L_SW", "12": "NC", "A1": "+5V", "A2": "RLY_COIL_N"}),
            D("D1", "1N4148W", "+5V", "RLY_COIL_N"),
            NMOS("Q1", "WDT_GATE", "GND", "RLY_COIL_N"),
            C("C1", "1uF", "WDT_PULSE", "WDT_AC"),
            D("D2", "B5819W", "WDT_AC", "GND", lib="Device:D_Schottky"),
            D("D3", "B5819W", "WDT_GATE", "WDT_AC", lib="Device:D_Schottky"),
            C("C2", "1uF", "WDT_GATE", "GND"),
            R("R1", "100k", "WDT_GATE", "GND"),
        ], 250, danger=True,
        note="Role sadece WDT_PULSE surekli kare dalga (>=1 kHz) iken ceker.\n"
             "Pin sabit 0 veya 1'de kalirsa (yazilim kilitlenmesi) ~0.3 s icinde role birakir,\n"
             "tum isiticilarin enerjisi kesilir. Pulse ana donguden yazilimla uretilmeli (LEDC/PWM DEGIL)."))

    blocks.append(Block(
        "3) ISITICI SURUCULER (triyak, sifir gecis)   [!] SEBEKE GERILIMI",
        triac_channel(1, "TRIAC_CEZVE", "HEATER1_OUT", "J2", "Cezve isiticisi 735W",
                      ("U1", "R2", "R3", "Q2", "R4")) + [BREAK] +
        triac_channel(2, "TRIAC_FILTRE", "HEATER2_OUT", "J3", "Filtre U-rezistans 600W",
                      ("U2", "R5", "R6", "Q3", "R7")),
        270, danger=True,
        note="Orijinal termik sigorta + bimetal termostat isitici kablo demetinde SERI kalir (kopru YAPILMAZ).\n"
             "Triyaklar sogutucu uzerinde; BTA16 izoleli govde. Burst-fire guc kontrolu (sifir gecis optolu)."))

    blocks.append(Block(
        "4) SIFIR GECIS ALGILAMA   [!] SEBEKE GERILIMI", [
            R("R8", "100k 0.5W", "AC_L", "ZC_A", footprint=FP_MAINS_R),
            R("R9", "100k 0.5W", "AC_N", "ZC_B", footprint=FP_MAINS_R),
            Part("U3", "Isolator:LTV-814", "LTV-814", {"1": "ZC_A", "2": "ZC_B", "3": "GND", "4": "ZC_IN"}),
            R("R10", "10k", "+3V3", "ZC_IN"),
        ], 170, danger=True))

    blocks.append(Block(
        "5) 3.3V REGULATOR + DEKUPLAJ", [
            Part("U4", "Regulator_Linear:AMS1117-3.3", "AMS1117-3.3", {"3": "+5V", "2": "+3V3", "1": "GND"}),
            CP("C3", "470uF 10V", "+5V", "GND"),
            C("C4", "10uF", "+5V", "GND"),
            C("C5", "22uF", "+3V3", "GND"),
            C("C6", "100nF", "+3V3", "GND"),
            CP("C7", "220uF 25V", "+12V", "GND_P"),
            R("R11", "0R (yildiz GND)", "GND_P", "GND"),
        ], 230,
        note="GND_P: pompa donus akimi. Lojik GND ile tek noktada (R11) birlesir."))

    esp_nets = {
        "2": "+3V3", "1": "GND", "40": "GND", "41": "GND",
        "3": "EN", "27": "BOOT", "37": "TXD0", "36": "RXD0",
        "39": "NTC_CEZVE", "38": "NTC_FILTRE", "4": "IR_RX", "5": "IR_TX", "6": "ZC_IN",
        "7": "TRIAC_CEZVE", "8": "TRIAC_FILTRE", "9": "WDT_PULSE",
        "12": "I2C_SDA", "17": "I2C_SCL", "18": "PANEL_INT",
        "19": "HX711_DT", "20": "HX711_SCK", "21": "LEVEL_LOW", "22": "LEVEL_HIGH",
        "10": "PUMP_EN", "11": "FLOW_IN", "23": "CUP_DET",
        "31": "I2S_BCLK", "32": "I2S_LRC", "33": "I2S_DIN", "34": "FLOAT_OK", "35": "STATUS_LED",
        "15": "NC", "13": "NC", "14": "NC", "28": "NC", "29": "NC", "30": "NC",
        "26": "NC", "16": "NC", "24": "NC", "25": "NC",
    }
    blocks.append(Block(
        "6) MCU: ESP32-S3-WROOM-1 (N8R2 / N16R8)", [
            Part("U5", "RF_Module:ESP32-S3-WROOM-1", "ESP32-S3-WROOM-1", esp_nets,
                 text_side=[(-2.54, -31.0, "right"), (-2.54, -28.6, "right")]),
            R("R12", "10k", "+3V3", "EN"),
            C("C8", "1uF", "EN", "GND"),
            Part("SW1", "Switch:SW_Push", "RESET", {"1": "EN", "2": "GND"}),
            R("R13", "10k", "+3V3", "BOOT"),
            Part("SW2", "Switch:SW_Push", "BOOT", {"1": "BOOT", "2": "GND"}),
            Part("J4", "Connector_Generic:Conn_01x06", "Programlama (UART)",
                 {"1": "+3V3", "2": "TXD0", "3": "RXD0", "4": "EN", "5": "BOOT", "6": "GND"},
                 footprint="Connector_PinHeader_2.54mm:PinHeader_1x06_P2.54mm_Vertical"),
            R("R14", "1k", "STATUS_LED", "LED_A"),
            D("D4", "LED yesil", "GND", "LED_A", lib="Device:LED"),
        ], 370,
        note="ADC sadece ADC1 pinlerinden (IO1..IO10) okunur; ADC2 Wi-Fi ile kullanilamaz.\n"
             "IO35-37 (octal PSRAM), IO45/46/IO3 (strapping) bos birakildi."))

    blocks.append(Block(
        "7) SICAKLIK (NTC) + KOPUK (IR) + CEZVE ALGILAMA", [
            CONN("J5", 2, "NTC cezve", ["NTC1_N", "GND"]),
            R("R15", "10k (NTC'ye gore)", "+3V3", "NTC1_N"),
            R("R16", "1k", "NTC1_N", "NTC_CEZVE"),
            C("C9", "100nF", "NTC_CEZVE", "GND"),
            CONN("J6", 2, "NTC filtre plakasi", ["NTC2_N", "GND"]),
            R("R17", "10k (NTC'ye gore)", "+3V3", "NTC2_N"),
            R("R18", "1k", "NTC2_N", "NTC_FILTRE"),
            C("C10", "100nF", "NTC_FILTRE", "GND"),
            CONN("J7", 4, "IR kopuk sensoru (pin sirasi TBD)", ["IR_LED_A", "IR_LED_K", "IR_RX", "GND"]),
            R("R19", "100R", "+3V3", "IR_LED_A"),
            NMOS("Q4", "IR_TX_G", "GND", "IR_LED_K"),
            R("R20", "100R", "IR_TX", "IR_TX_G"),
            R("R21", "100k", "IR_TX_G", "GND"),
            R("R22", "10k", "+3V3", "IR_RX"),
            C("C11", "10nF", "IR_RX", "GND"),
            CONN("J8", 2, "Cezve var/yok (TBD)", ["CUP_SW", "GND"]),
            R("R23", "10k", "+3V3", "CUP_SW"),
            R("R24", "1k", "CUP_SW", "CUP_DET"),
            C("C12", "100nF", "CUP_DET", "GND"),
        ], 390,
        note="NTC pull-up degeri, mevcut NTC'lerin 25 C direnci olculunce secilecek (10k veya 100k).\n"
             "IR sensor modulasyonlu okunur (LED acik/kapali farki) -> buhar ve ortam isigindan etkilenmez."))

    blocks.append(Block(
        "8) DAMACANA POMPASI + SEVIYE + DEBI + TERAZI", [
            CONN("J13", 2, "Tasma samandirasi (NC)", ["+12V", "PUMP_V"]),
            CONN("J14", 2, "Pompa 12V", ["PUMP_V", "PUMP_SW"]),
            D("D5", "SS34", "PUMP_V", "PUMP_SW", lib="Device:D_Schottky", footprint="Diode_SMD:D_SMA"),
            NMOS("Q5", "PUMP_G", "GND_P", "PUMP_SW"),
            R("R30", "100R", "PUMP_EN", "PUMP_G"),
            R("R31", "100k", "PUMP_G", "GND_P"),
            R("R32", "10k", "PUMP_V", "FLOAT_OK"),
            R("R33", "3.3k", "FLOAT_OK", "GND"),
            CONN("J10", 3, "Seviye ALT (XKC-Y25-NPN)", ["+5V", "LEVEL_LOW", "GND"]),
            R("R25", "10k", "+3V3", "LEVEL_LOW"),
            CONN("J11", 3, "Seviye UST (XKC-Y25-NPN)", ["+5V", "LEVEL_HIGH", "GND"]),
            R("R26", "10k", "+3V3", "LEVEL_HIGH"),
            CONN("J12", 3, "Debimetre (YF-S401)", ["+5V", "FLOW_RAW", "GND"]),
            R("R29", "10k", "+5V", "FLOW_RAW"),
            R("R27", "10k", "FLOW_RAW", "FLOW_IN"),
            R("R28", "20k", "FLOW_IN", "GND"),
            CONN("J9", 4, "Yuk hucresi HX711 modulu", ["+3V3", "GND", "HX711_DT", "HX711_SCK"]),
        ], 390,
        note="Samandira pompanin 12V beslemesini DONANIMSAL olarak keser (yazilimdan bagimsiz).\n"
             "FLOAT_OK: samandira kapali (hazne dolu degil) bilgisini MCU'ya da verir.\n"
             "Yazilim kilidi: demleme / sicak tutma sirasinda pompa calismaz."))

    blocks.append(Block(
        "9) ON PANEL + SES", [
            CONN("J15", 6, "On panel (TBD - orijinal panele gore)",
                 ["+5V", "+3V3", "GND", "I2C_SDA", "I2C_SCL", "PANEL_INT"]),
            R("R34", "4.7k", "+3V3", "I2C_SDA"),
            R("R35", "4.7k", "+3V3", "I2C_SCL"),
            R("R36", "10k", "+3V3", "PANEL_INT"),
            CONN("J16", 5, "I2S amfi (MAX98357A modulu)", ["+5V", "GND", "I2S_BCLK", "I2S_LRC", "I2S_DIN"]),
        ], 300,
        note="On panel baglantisi orijinal panel karti incelenince kesinlesecek\n"
             "(dokunmatik IC / LED surucu tipine gore I2C, UART veya dogrudan GPIO)."))
    return blocks


def main():
    sheet = Sheet(
        "A1", "Karaca Hatir Plus 5in1 - Akilli Kontrol Karti", "0.1 TASLAK", "2026-12-06",
        ["ILK TASLAK - uretim icin DEGIL. Degerler ve konnektorler kart incelemesiyle dogrulanacak.",
         "ESP32-S3 + Wi-Fi/MQTT, 2 triyak isitici kanali, donanim watchdog'lu ana role",
         "Damacana pompasi, seviye, debi, terazi, IR kopuk sensoru, NTC girisleri",
         "Uretici: tools/gen_schematic.py"])
    blocks = design()
    layout(sheet, blocks, 20, 20, 795)
    path = os.path.join(OUT_DIR, PROJECT + ".kicad_sch")
    with open(path, "w", encoding="utf-8") as f:
        f.write(sheet.render())
    pro = os.path.join(OUT_DIR, PROJECT + ".kicad_pro")
    if not os.path.exists(pro):
        import json
        with open(pro, "w", encoding="utf-8") as f:
            json.dump({"meta": {"filename": PROJECT + ".kicad_pro", "version": 1},
                       "sheets": [[str(sheet.root), "Root"]]}, f, indent=2)
            f.write("\n")
    print("yazildi:", os.path.abspath(path))


if __name__ == "__main__":
    main()
