"""Before/after cost video for one trip, made from the engine's own numbers. Free: Pillow draws the frames and
imageio-ffmpeg (a bundled ffmpeg) encodes an MP4. No account, no watermark, no network.

    cd backend && uv run --with pillow --with imageio-ffmpeg python ../video/make_video.py CUN --nights 7
    -> video/out/<code>-<depart>.mp4 (1080x1920, 30 fps, about 14 s) and a caption text file beside it

Before: the flight-only price people see everywhere. After: the whole bill (flights, hotel, daily spending) for
the same trip, in CAD, with the date the numbers were estimated. Same engine and data as the site, so the video
never shows a number the site wouldn't. Words on screen are the voice-over: record your own or leave it silent.
"""

from __future__ import annotations

import argparse
import math
from datetime import date
from pathlib import Path

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from tripfinder.config import ROOT, load_settings
from tripfinder.db import connect
from tripfinder.engine import TripRequest
from tripfinder.money import Money
from tripfinder.search import search

W, H, FPS = 1080, 1920, 30
PAPER, LAKE, SUN, NIGHT, MIST = "#FBF8F3", "#0E5E6F", "#F2A541", "#13293D", "#E6F0F2"
PARTS = {"flights": ("Flights", "#2f66b3"), "lodging": ("Hotel", "#b8681c"), "daily": ("Food and daily spending", "#5f7a22")}
FONTS = "C:/Windows/Fonts/"


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONTS + ("segoeuib.ttf" if bold else "segoeui.ttf"), size)


def ease(t: float) -> float:
    t = min(1.0, max(0.0, t))
    return 1 - (1 - t) ** 3


def money(x: float) -> str:
    return f"${round(x):,}"


def centred(d: ImageDraw.ImageDraw, y: int, text: str, f, fill, alpha: float = 1.0, bg=PAPER) -> None:
    w = d.textlength(text, font=f)
    d.text(((W - w) / 2, y), text, font=f, fill=mix(fill, bg, alpha))


def mix(fg: str, bg: str, a: float) -> tuple[int, int, int]:
    f, b = Image.new("RGB", (1, 1), fg).getpixel((0, 0)), Image.new("RGB", (1, 1), bg).getpixel((0, 0))
    return tuple(round(b[i] + (f[i] - b[i]) * a) for i in range(3))


def wrap(d, text: str, f, width: int) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        if d.textlength((cur + " " + word).strip(), font=f) > width and cur:
            lines.append(cur)
            cur = word
        else:
            cur = (cur + " " + word).strip()
    return lines + [cur]


def trip(code: str, nights: int, adults: int, tier: str):
    s = load_settings()
    conn = connect(s.db_path)
    req = TripRequest(Money.of(10000), adults, 0, None, nights, tier, "cheapest")
    for p in search(conn, req):
        if p.destination.code == code and p.fare and p.fare.link:  # a real cached fare for these dates
            return p, req
    raise SystemExit(f"no cached-fare trip found for {code} with {nights} nights")


def frames(p, req, origin: str):
    amounts = {c.name: float(c.total.expected.amount) for c in p.components}
    total = float(p.total.expected.amount)
    lo, hi = float(p.total.low.amount), float(p.total.high.amount)
    flight_pp = amounts["flights"] / req.adults  # the site's expected flight price, so the video matches it
    place = p.destination.name
    who = f"{req.adults} adult{'s' if req.adults > 1 else ''}"
    dates = f"{p.fare.depart:%b} {p.fare.depart.day} to {p.fare.ret:%b} {p.fare.ret.day}"
    stamp = date.today().strftime("%b %d, %Y").replace(" 0", " ")
    scenes = [4.0, 6.0, 4.0]  # hook, the bill, the end card
    n = [round(sec * FPS) for sec in scenes]
    for i in range(sum(n)):
        img = Image.new("RGB", (W, H), PAPER)
        d = ImageDraw.Draw(img)
        if i < n[0]:  # BEFORE: the flight price everyone quotes
            t = i / FPS
            centred(d, 330, "Everyone quotes the flight.", font(66, True), NIGHT, ease(t / 0.5))
            centred(d, 470, f"{origin} to {place}, {dates}", font(46), LAKE, ease((t - 0.3) / 0.5))
            v = flight_pp * ease((t - 0.6) / 1.2)
            centred(d, 800, money(v), font(240, True), NIGHT, ease((t - 0.5) / 0.4))
            centred(d, 1090, "a person, round trip", font(54), LAKE, ease((t - 1.5) / 0.5))
            centred(d, 1500, "Sounds cheap. Now the rest of the bill.", font(50, True), "#B45309", ease((t - 2.4) / 0.6))
        elif i < n[0] + n[1]:  # AFTER: the whole bill, built up part by part
            t = (i - n[0]) / FPS
            centred(d, 150, f"{place} for {who}, {p.nights} nights", font(58, True), NIGHT)
            centred(d, 235, f"{dates}  ·  mid-range hotel", font(40), LAKE)
            y, run = 420, 0.0
            for k, (key, (label, colour)) in enumerate(PARTS.items()):
                a = ease((t - 0.3 - k * 1.3) / 0.9)
                if a <= 0:
                    continue
                d.rounded_rectangle((90, y, 990, y + 210), 28, fill=mix(MIST, PAPER, a))
                d.rounded_rectangle((90, y, 120, y + 210), 14, fill=mix(colour, PAPER, a))
                d.text((160, y + 30), label, font=font(48, True), fill=mix(NIGHT, PAPER, a))
                sub = {"flights": f"{who}, round trip", "lodging": f"{p.nights} nights, 1 room", "daily": f"{p.nights + 1} days"}[key]
                d.text((160, y + 110), sub, font=font(40), fill=mix(LAKE, PAPER, a))
                s = money(amounts[key] * a)
                d.text((960 - d.textlength(s, font=font(76, True)), y + 62), s, font=font(76, True), fill=mix(NIGHT, PAPER, a))
                run += amounts[key] * a
                y += 250
            tt = ease((t - 4.0) / 1.2)
            if tt > 0:
                d.rounded_rectangle((90, 1230, 990, 1580), 36, fill=mix(NIGHT, PAPER, tt))
                centred(d, 1270, "Estimated total", font(48), "#FBF8F3", tt, NIGHT)
                centred(d, 1310, money(total * tt), font(150, True), SUN, tt, NIGHT)
                centred(d, 1500, f"likely {money(lo)} to {money(hi)}", font(40), "#E6F0F2", tt, NIGHT)
        else:  # end card
            t = (i - n[0] - n[1]) / FPS
            ratio = total / amounts["flights"]
            centred(d, 380, f"{ratio:.1f}x the flight.", font(120, True), NIGHT, ease(t / 0.5))
            centred(d, 600, f"Flights are {round(amounts['flights'] / total * 100)}% of the bill.", font(54), LAKE, ease((t - 0.5) / 0.5))
            centred(d, 800, "Try your own budget:", font(60, True), NIGHT, ease((t - 1.0) / 0.5))
            centred(d, 900, "Far Enough", font(130, True), LAKE, ease((t - 1.1) / 0.5))
            centred(d, 1080, "farenoughtrips.com", font(60), SUN if False else "#B45309", ease((t - 1.3) / 0.5))
            fine = f"Estimates from cached fares and typical hotel and daily costs, {stamp}. Prices change; check before you book."
            for k, line in enumerate(wrap(d, fine, font(34), 860)):
                centred(d, 1560 + k * 46, line, font(34), "#4a5d6e", ease((t - 1.8) / 0.5))
        yield np.asarray(img)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("code")
    ap.add_argument("--nights", type=int, default=7)
    ap.add_argument("--adults", type=int, default=2)
    ap.add_argument("--tier", default="mid", choices=["budget", "mid", "upscale"])
    ap.add_argument("--origin", default="Toronto")
    a = ap.parse_args()
    p, req = trip(a.code, a.nights, a.adults, a.tier)
    out = ROOT / "video" / "out"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{a.code}-{p.fare.depart.isoformat()}.mp4"
    w = imageio_ffmpeg.write_frames(str(path), (W, H), fps=FPS, codec="libx264", quality=7, pix_fmt_in="rgb24",
                                    output_params=["-pix_fmt", "yuv420p", "-movflags", "+faststart"], macro_block_size=1)
    w.send(None)
    for fr in frames(p, req, a.origin):
        w.send(fr.tobytes())
    w.close()
    total = float(p.total.expected.amount)
    path.with_suffix(".txt").write_text(
        f"The flight to {p.destination.name} is about {money(float(p.components[0].total.expected.amount) / req.adults)} a person. The whole trip for "
        f"{req.adults} is about {money(total)} ({p.nights} nights, mid-range hotel, food and local costs).\n"
        f"Estimated {date.today():%Y-%m-%d} from cached fares. Prices change; check before you book. "
        f"Links in our profile may earn us a commission.\n#budgettravel #torontotravel #{p.destination.name.lower()}\n",
        encoding="utf8")
    print(path, f"{math.ceil(sum([4, 6, 4]))}s")


if __name__ == "__main__":
    main()
