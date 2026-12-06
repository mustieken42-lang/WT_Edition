#!/usr/bin/env python3
"""
KiCad 7 kicad-cli'da 'sch erc' komutu olmadigi icin basit bir baglanti
denetimi. Uretilen semadan KiCad'in kendisinin cikardigi netlist'i okur ve:

  1. gen_schematic.py'deki her pin->net atamasinin KiCad netlist'inde
     gercekten olustugunu,
  2. tek pinli (bosta kalan) net olmadigini,
  3. power_in pini olan her netin bir surucusu (power_out / PWR_FLAG)
     oldugunu,
  4. bir nette birden fazla power_out olmadigini,
  5. 230V netleri ile dusuk gerilim netlerinin hicbir parcada dogrudan
     ayni pine baglanmadigini (izolasyon bariyeri sadece opto/HLK/role)

kontrol eder.

Kullanim:
    kicad-cli sch export netlist -o /tmp/k.net ../karaca_controller.kicad_sch
    python3 check_netlist.py /tmp/k.net
"""
import sys

import gen_schematic as g
from sexp import find, find1, parse

MAINS = {"AC_L_IN", "AC_L", "AC_N", "AC_L_PSU", "L_SW", "HEATER1_OUT", "HEATER2_OUT",
         "TRIAC1_MT2R", "TRIAC1_G", "TRIAC2_MT2R", "TRIAC2_G", "ZC_A", "ZC_B"}
# parcalar ki izolasyon bariyerini bilerek gecer (bir tarafi 230V, diger tarafi dusuk gerilim)
BARRIER = {"PS1", "PS2", "K1", "U1", "U2", "U3"}


def main(path):
    net = parse(open(path, encoding="utf-8").read())
    nets = {}
    for n in find(find1(net, "nets"), "net"):
        name = str(find1(n, "name")[1]).lstrip("/")
        nodes = []
        for nd in find(n, "node"):
            ref = str(find1(nd, "ref")[1])
            pin = str(find1(nd, "pin")[1])
            ptype = str(find1(nd, "pintype")[1]) if find1(nd, "pintype") else "?"
            nodes.append((ref, pin, ptype))
        nets[name] = nodes

    errors, warns = [], []
    where = {}
    for name, nodes in nets.items():
        for ref, pin, _t in nodes:
            where[(ref, pin)] = name

    # 1) intended connectivity
    count = 0
    for blk in g.design():
        for p in blk.parts:
            if p is g.BREAK:
                continue
            for pin, want in p.nets.items():
                if want == "NC":
                    if (p.ref, pin) in where and not where[(p.ref, pin)].startswith("unconnected-"):
                        errors.append("%s.%s NC olmaliydi, %s netinde" % (p.ref, pin, where[(p.ref, pin)]))
                    continue
                got = where.get((p.ref, pin))
                count += 1
                if got != want:
                    errors.append("%s.%s: beklenen %s, bulunan %s" % (p.ref, pin, want, got))

    # 2..4) net checks
    # KiCad netlist'i '#' ile baslayan sanal sembolleri (PWR_FLAG, guc sembolleri)
    # icermez; semada PWR_FLAG konan netleri surulmus kabul et.
    flagged = {n for blk in g.design() for n in blk.flags}
    for name, nodes in nets.items():
        real = [x for x in nodes if not x[0].startswith("#")]
        if name.startswith("unconnected-"):
            continue
        if len(real) < 2:
            errors.append("tek pinli net: %s %s" % (name, real))
        types = [t for _r, _p, t in nodes]
        drivers = sum(1 for t in types if t.startswith("power_out"))
        if any(t.startswith("power_in") for t in types) and drivers == 0 and name not in flagged:
            errors.append("surucusuz power_in neti: %s" % name)
        if drivers > 1:
            errors.append("birden fazla power_out: %s %s" % (name, nodes))

    # 5) isolation: every part touching a mains net must be mains-only or a barrier part
    for blk in g.design():
        for p in blk.parts:
            if p is g.BREAK:
                continue
            ns = {n for n in p.nets.values() if n != "NC"}
            if ns & MAINS and ns - MAINS and p.ref not in BARRIER:
                errors.append("IZOLASYON: %s hem 230V hem dusuk gerilim netine bagli: %s" % (p.ref, sorted(ns)))

    print("kontrol edilen pin atamasi: %d, net sayisi: %d" % (count, len(nets)))
    for e in errors:
        print("HATA :", e)
    for w in warns:
        print("UYARI:", w)
    print("SONUC:", "TEMIZ" if not errors else "%d hata" % len(errors))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
