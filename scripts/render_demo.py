# /// script
# requires-python = ">=3.12"
# dependencies = ["pillow>=11"]
# ///
"""Rend docs/demo.gif à partir d'un transcript réel (docs/demo/transcript.json).

Le transcript vient de vraies sessions Claude Code branchées sur le serveur MCP et le simulateur
(voir scripts/extract_transcript.py). Ce script ne fait que les rejouer à l'écran : questions,
appels d'outils, résultats résumés et réponses sont ceux de la session, rien n'est inventé.

    uv run scripts/render_demo.py                 # -> docs/demo.gif
"""

from __future__ import annotations

import argparse
import json
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 1000, 700
PAD_X, TOP, LINE_H = 24, 52, 22
COLS = 84
MAX_LINES = (H - TOP - 40) // LINE_H

BG, BAR, FG, DIM = (24, 24, 27), (39, 39, 42), (228, 228, 231), (140, 140, 150)
ACCENT, TOOL, OK, ERR = (217, 119, 87), (125, 180, 255), (134, 239, 172), (248, 113, 113)

FONT_PATHS = ["/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", "DejaVuSansMono.ttf"]
BOLD_PATHS = ["/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf", "DejaVuSansMono-Bold.ttf"]


def load_font(paths: list[str], size: int) -> ImageFont.FreeTypeFont:
    for p in paths:
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            continue
    raise SystemExit("Police DejaVu Sans Mono introuvable (sudo apt install fonts-dejavu-core).")


FONT, BOLD, SMALL = load_font(FONT_PATHS, 15), load_font(BOLD_PATHS, 15), load_font(FONT_PATHS, 13)


# ---------------------------------------------------------------------- résumés de résultats
def hhmm(iso: str, seconds: bool = False) -> str:
    return iso[11:19] if seconds else iso[11:16]


def num(x) -> str:
    return (str(int(x)) if float(x).is_integer() else str(x)).replace(".", ",")


def summarize(call: dict) -> tuple[str, tuple]:
    r, tool = call["resultat"], call["outil"]
    if call["erreur"]:
        text = str(r).removeprefix(f"Error executing tool {tool}: ")
        first = text.split(". ")[0]
        return "refusé : " + first[0].lower() + first[1:], ERR
    if tool in {"lire_variable"}:
        return f"{r['variable']} = {num(r['valeur'])} {r['unite']}  ({r['qualite']}, {hhmm(r['horodatage'], True)})", OK
    if tool == "journal_evenements":
        parts = [f"{hhmm(a['debut'])} → {hhmm(a['fin'])} ({a['duree']}), cause : {a['cause']}" for a in r["arrets"]]
        return f"{r['nb_arrets']} arrêt : " + " ; ".join(parts), OK
    if tool == "historique":
        unit = r.get("unite") or ""
        if "valeur_constante" in r:
            return f"aucun changement : constante à {num(r['valeur_constante'])} {unit}", OK
        if "min" in r:
            return (
                f"{r['nb_points']} points · min {num(r['min']['valeur'])} · max {num(r['max']['valeur'])} {unit}"
                f" à {hhmm(r['max']['horodatage'], True)}"
            ), OK
        return f"{r.get('nb_changements', 0)} changements d'état", OK
    if tool == "lister_variables":
        return f"{r['nb_variables']} variables : " + ", ".join(v["path"] for v in r["variables"]), OK
    return "ok", OK


def short(value):
    """Les dates ISO complètes prennent une ligne entière : on n'affiche que l'heure."""
    if isinstance(value, str) and len(value) >= 16 and value[10] == "T":
        return value[11:16]
    return value


def call_label(call: dict) -> str:
    args = ", ".join(f'{k}: "{short(v)}"' if isinstance(v, str) else f"{k}: {v}" for k, v in call["arguments"].items())
    return f"automate · {call['outil']}({args})"


# ---------------------------------------------------------------------- rendu
class Screen:
    def __init__(self) -> None:
        self.lines: list[list[tuple[str, tuple, ImageFont.FreeTypeFont]]] = []
        self.frames: list[Image.Image] = []
        self.durations: list[int] = []

    def add(self, *segments: tuple[str, tuple] | tuple[str, tuple, ImageFont.FreeTypeFont]) -> None:
        self.lines.append([(s[0], s[1], s[2] if len(s) > 2 else FONT) for s in segments])

    def clear(self) -> None:
        self.lines = []

    def snap(self, ms: int, cursor: bool = False) -> None:
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        d.rectangle([0, 0, W, 34], fill=BAR)
        for i, c in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
            d.ellipse([16 + i * 22, 11, 28 + i * 22, 23], fill=c)
        d.text((W // 2, 17), "claude — plc-mcp", font=SMALL, fill=DIM, anchor="mm")
        visible = self.lines[-MAX_LINES:]
        y = TOP
        for segments in visible:
            x = PAD_X
            for text, color, font in segments:
                d.text((x, y), text, font=font, fill=color)
                x += d.textlength(text, font=font)
            y += LINE_H
        if cursor:
            d.rectangle([x + 2, y - LINE_H + 3, x + 10, y - 3], fill=FG)
        d.text(
            (PAD_X, H - 22),
            "Session réelle Claude Code + plc-mcp + simulateur OPC UA, rejouée",
            font=SMALL,
            fill=DIM,
        )
        self.frames.append(img)
        self.durations.append(ms)


def render(transcript: list[dict], output: Path) -> None:
    s = Screen()
    for turn in transcript:
        s.clear()
        s.add(("> ", ACCENT, BOLD), ("", FG))
        s.snap(700, cursor=True)
        q = turn["question"]
        for i in range(0, len(q) + 1, 2):
            s.lines[-1] = [("> ", ACCENT, BOLD), (q[:i], FG, FONT)]
            s.snap(45, cursor=True)
        s.lines[-1] = [("> ", ACCENT, BOLD), (q, FG, FONT)]
        s.snap(600)
        s.add(("", FG))
        for call in turn["appels"]:
            for j, chunk in enumerate(textwrap.wrap(call_label(call), COLS - 2)):
                s.add(("● " if j == 0 else "  ", TOOL), (chunk, TOOL))
            s.snap(700)
            text, color = summarize(call)
            for j, chunk in enumerate(textwrap.wrap(text, COLS - 5)):
                s.add(("  └ " if j == 0 else "    ", DIM), (chunk, color))
            s.snap(650)
        s.add(("", FG))
        first = True
        for paragraph in turn["reponse"].splitlines():
            for chunk in textwrap.wrap(paragraph, COLS - 2) or [""]:
                s.add(("● " if first else "  ", FG, BOLD), (chunk, FG))
                first = False
                s.snap(380)
        s.snap(4200)

    palette = s.frames[-1].quantize(colors=48, method=Image.Quantize.MEDIANCUT)
    frames = [f.quantize(palette=palette, dither=Image.Dither.NONE) for f in s.frames]
    output.parent.mkdir(parents=True, exist_ok=True)
    frames[0].save(output, save_all=True, append_images=frames[1:], duration=s.durations, loop=0, optimize=True)
    total = sum(s.durations) / 1000
    print(f"{output} : {len(frames)} images, {total:.0f} s, {output.stat().st_size / 1e6:.1f} Mo")


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="Rend le GIF de démo à partir du transcript réel")
    parser.add_argument("--transcript", type=Path, default=root / "docs/demo/transcript.json")
    parser.add_argument("-o", "--output", type=Path, default=root / "docs/demo.gif")
    args = parser.parse_args()
    render(json.loads(args.transcript.read_text(encoding="utf-8")), args.output)


if __name__ == "__main__":
    main()
