#!/usr/bin/env python3
"""Indexa a biblioteca de sons (guias/etapa-sfx.md, seção 3).
Uso: python indexar_sons.py <pasta sons> [saida.json]
Para cada som: categoria, duração útil (sem silêncio inicial), início do som,
tempo até o pico (a partir do início útil), forma, brilho e loudness (LUFS)."""
import json, subprocess, sys, re
from pathlib import Path
import numpy as np

SR = 22050
EXTS = {".wav", ".mp3", ".ogg", ".flac", ".m4a", ".aiff", ".aif"}

def decode(p):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(p), "-ac", "1", "-ar", str(SR),
                          "-f", "f32le", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32)

def lufs(p):
    err = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(p), "-af", "ebur128",
                          "-f", "null", "-"], capture_output=True, text=True).stderr
    m = re.findall(r"I:\s+(-?[\d.]+) LUFS", err)
    v = float(m[-1]) if m else None
    return None if v is None or v <= -69 else v  # sons < 0,4 s não têm LUFS confiável

def analyze(p):
    x = decode(p)
    hop = SR // 100  # janelas de 10 ms
    n = len(x) // hop
    env = np.sqrt((x[: n * hop].reshape(n, hop) ** 2).mean(axis=1) + 1e-12)
    db = 20 * np.log10(env)
    peak_db = db.max()
    on = np.where(db > peak_db - 40)[0]
    start, end = (on[0], on[-1]) if len(on) else (0, n - 1)
    pk = int(np.argmax(db))
    attack = (pk - start) * 0.01
    useful = (end - start + 1) * 0.01
    if attack < 0.05:
        forma = "ataque seco"
    elif attack > 0.6 * useful:
        forma = "crescendo"
    else:
        forma = "sobe e desce"
    seg = x[start * hop:(end + 1) * hop]
    spec = np.abs(np.fft.rfft(seg * np.hanning(len(seg)))) if len(seg) > 16 else np.zeros(2)
    freqs = np.fft.rfftfreq(len(seg), 1 / SR) if len(seg) > 16 else np.zeros(2)
    centroid = float((spec * freqs).sum() / (spec.sum() + 1e-12))
    brilho = "grave" if centroid < 800 else ("médio" if centroid < 3000 else "agudo")
    return {
        "inicio_s": round(start * 0.01, 2),
        "duracao_util_s": round(useful, 2),
        "tempo_ate_pico_s": round(attack, 2),
        "forma": forma,
        "centroide_hz": round(centroid),
        "brilho": brilho,
        "lufs": lufs(p),
    }

def main():
    root = Path(sys.argv[1])
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else root / "indice.json"
    old = {}
    if out.exists():
        old = {s["arquivo"]: s for s in json.loads(out.read_text(encoding="utf-8"))["sons"]}
    sons = []
    for p in sorted(root.rglob("*")):
        if p.suffix.lower() not in EXTS or p.parent.name.startswith("_"):
            continue
        rel = p.relative_to(root).as_posix()
        d = {"arquivo": rel, "categoria": p.parent.name.lower(), **analyze(p),
             "favorito": old.get(rel, {}).get("favorito", False),
             "a_conferir": old.get(rel, {}).get("a_conferir", False)}
        sons.append(d)
    out.write_text(json.dumps({"sons": sons}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(sons)} sons -> {out}")

if __name__ == "__main__":
    main()
