#!/usr/bin/env bash
# Convertit un enregistrement d'écran (.webm, .mp4, .mkv) en GIF léger pour le README.
#
#   scripts/make-gif.sh ~/Vidéos/Screencasts/Screencast*.webm            -> docs/demo.gif
#   scripts/make-gif.sh video.webm docs/demo.gif --start 3 --duration 40 --width 900 --fps 10
set -euo pipefail

usage() { sed -n '2,6p' "$0" | sed 's/^# \{0,1\}//'; exit 1; }
[[ $# -ge 1 ]] || usage
input=$1; shift
output=docs/demo.gif
if [[ $# -gt 0 && $1 != --* ]]; then output=$1; shift; fi
start=0; duration=""; width=900; fps=10
while [[ $# -gt 0 ]]; do
  case $1 in
    --start) start=$2; shift 2 ;;
    --duration) duration=$2; shift 2 ;;
    --width) width=$2; shift 2 ;;
    --fps) fps=$2; shift 2 ;;
    *) usage ;;
  esac
done
[[ -f $input ]] || { echo "Fichier introuvable : $input" >&2; exit 1; }
command -v ffmpeg >/dev/null || { echo "ffmpeg est requis : sudo apt install ffmpeg" >&2; exit 1; }

mkdir -p "$(dirname "$output")"
trim=(-ss "$start"); [[ -n $duration ]] && trim+=(-t "$duration")
# Deux passes en une : palette optimisée pour la vidéo, puis encodage avec cette palette.
filters="fps=$fps,scale=$width:-1:flags=lanczos,split[a][b];[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=5"
ffmpeg -loglevel error -y "${trim[@]}" -i "$input" -vf "$filters" -loop 0 "$output"
echo "GIF écrit : $output ($(du -h "$output" | cut -f1))"
echo "Plus de 10 Mo ? Réduisez --width (ex. 720) ou --fps (ex. 8), ou coupez avec --start/--duration."
