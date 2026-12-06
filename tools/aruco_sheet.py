#!/usr/bin/env python3
"""Printable ArUco markers for finding the robot's place in a room (the indoor "GPS" for the map).

    venv/bin/python tools/aruco_sheet.py [--ids 0-11] [--mm 150] [--paper letter|a4] [--out data/files/aruco_markers.pdf]

One marker per page, dictionary DICT_4X4_50 (big cells: readable from far away with a small webcam), with a white
border (the detector needs it), the marker number, and a 100 mm ruler to check the print scale.
Print at 100 % / "actual size" (not "fit to page"), measure the black square, tape each one flat on a wall.
"""
import argparse
import sys

import cv2
from PIL import Image, ImageDraw, ImageFont

DPI = 300
PAPER_MM = {"letter": (215.9, 279.4), "a4": (210.0, 297.0)}


def mm(v):
    return int(round(v / 25.4 * DPI))


def ids_arg(s):
    out = []
    for part in s.split(","):
        a, _, b = part.partition("-")
        out += list(range(int(a), int(b or a) + 1))
    return out


def page(dic, mid, size_mm, paper):
    pw, ph = (mm(v) for v in PAPER_MM[paper])
    img = Image.new("L", (pw, ph), 255)
    side = mm(size_mm)
    marker = cv2.aruco.generateImageMarker(dic, mid, side, borderBits=1)
    x, y = (pw - side) // 2, mm(25)
    img.paste(Image.fromarray(marker), (x, y))
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", mm(9))
        small = ImageFont.truetype("DejaVuSans.ttf", mm(3.5))
    except OSError:
        font = small = ImageFont.load_default()
    ty = y + side + mm(8)
    d.text((pw // 2, ty), f"#{mid}", fill=0, font=font, anchor="mt")
    d.text((pw // 2, ty + mm(13)), f"ArUco 4x4_50, black square {size_mm:g} mm. Print at 100 %. Tape flat, "
                                   "upright, 40-120 cm up.", fill=0, font=small, anchor="mt")
    ry = ty + mm(24)                                   # 100 mm ruler: measure it after printing
    rx = (pw - mm(100)) // 2
    d.line((rx, ry, rx + mm(100), ry), fill=0, width=4)
    for i in range(11):
        h = mm(4) if i % 5 == 0 else mm(2)
        d.line((rx + mm(10 * i), ry - h, rx + mm(10 * i), ry), fill=0, width=3)
    d.text((pw // 2, ry + mm(3)), "this line should measure 100 mm", fill=0, font=small, anchor="mt")
    return img


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--ids", type=ids_arg, default=ids_arg("0-11"))
    ap.add_argument("--mm", type=float, default=150.0, help="black square size (mm)")
    ap.add_argument("--paper", choices=sorted(PAPER_MM), default="letter")
    ap.add_argument("--out", default="data/files/aruco_markers.pdf")
    a = ap.parse_args()
    if a.mm > PAPER_MM[a.paper][0] - 20:
        sys.exit("marker too big for the paper")
    dic = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    pages = [page(dic, i, a.mm, a.paper) for i in a.ids]
    pages[0].save(a.out, "PDF", resolution=DPI, save_all=True, append_images=pages[1:])
    print(f"{a.out}: {len(pages)} markers ({a.ids[0]}..{a.ids[-1]}), {a.mm:g} mm, {a.paper}")


if __name__ == "__main__":
    main()
