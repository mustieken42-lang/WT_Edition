#!/usr/bin/env python3
"""KiCad DRC'yi calistirir ve ozet verir (KiCad 7 kicad-cli'da 'pcb drc' yok).

Kullanim: python3 drc.py ../karaca_controller.kicad_pcb [rapor.txt]
"""
import collections
import re
import sys

import pcbnew


def main(pcb, report="/tmp/drc.rpt"):
    board = pcbnew.LoadBoard(pcb)
    pcbnew.WriteDRCReport(board, report, pcbnew.EDA_UNITS_MILLIMETRES, True)
    txt = open(report, encoding="utf-8").read()
    kinds = collections.Counter(re.findall(r"^\[(\w+)\]", txt, re.M))
    for line in txt.splitlines():
        if line.startswith("**") or line.startswith("Found"):
            print(line)
    for k, n in kinds.most_common():
        print("%5d  %s" % (n, k))
    return txt


if __name__ == "__main__":
    main(*sys.argv[1:])
