#!/usr/bin/env python3
"""Render de rascunho de um reel a partir de uma EDL por frases.

Uso (rodar de dentro da pasta _CLAUDE do vídeo):
  python render_reel.py edl.json --sons <pasta sons> [--ffmpeg caminho] [--so-plano]

- Acha cada clipe pelas palavras ("de" ... "ate") dentro da "janela" (s) da fonte.
- Aperta pausas internas > PAUSA_MAX (jump cut).
- Tela dividida opcional (fonte em cima, outra embaixo, áudio da de cima).
- Legenda palavra a palavra (ASS) com destaque, títulos e cartões.
- Sons da biblioteca (indice.json), alinhados por pico/início/fim e nivelados pela voz.
- Saída 720x1280, 30 fps, -14 LUFS. Grava plano_render.json com o que foi achado.
"""
import argparse, json, re, subprocess, sys, unicodedata, random
from pathlib import Path

W, H, FPS = 720, 1280, 30
PAUSA_MAX, FOLGA_ANTES, FOLGA_DEPOIS = 0.35, 0.08, 0.14
NIVEL_SFX = {"impacto": -6, "grave": -8, "riser": -12, "whoosh": -12, "pop": -12,
             "ding": -10, "clique": -12, "interface": -12}  # dB em relação à voz
COR_DESTAQUE = "&H001AC2FF&"  # amarelo-laranja (BGR)


def norm(s):
    s = unicodedata.normalize("NFD", s.lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", "", s)


def palavras(path):
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    out = []
    for seg in d["segments"]:
        for w in seg.get("words") or []:
            out.append({"t0": w["start"], "t1": w["end"], "txt": w["word"].strip()})
    return out


def acha(ws, frase, t_min, t_max, exato=False):
    toks = [norm(t) for t in frase.split() if norm(t)]
    for i in range(len(ws) - len(toks) + 1):
        if not (t_min <= ws[i]["t0"] <= t_max):
            continue
        ok = all((norm(ws[i + k]["txt"]) == t) if exato else (t in norm(ws[i + k]["txt"]))
                 for k, t in enumerate(toks))
        if ok:
            return i, i + len(toks) - 1
    return None


def corrige(texto, correcoes):
    for a, b in correcoes.items():
        texto = re.sub(re.escape(a), b, texto, flags=re.I)
    return texto


def ass_tempo(t):
    t = max(0, t)
    h, r = divmod(t, 3600); m, s = divmod(r, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("edl"); ap.add_argument("--sons", required=True)
    ap.add_argument("--ffmpeg", default="ffmpeg"); ap.add_argument("--so-plano", action="store_true")
    a = ap.parse_args()
    edl = json.loads(Path(a.edl).read_text(encoding="utf-8"))
    base = Path(a.edl).resolve().parent
    fontes = {k: {"video": str((base / v["video"]).resolve()), "w": palavras(base / v["palavras"])}
              for k, v in edl["fontes"].items()}
    correc = edl.get("correcoes", {})
    destaques = {norm(x) for x in edl.get("destaques", [])}

    pecas, legenda, titulos, sons, avisos, plano = [], [], [], [], [], []
    t_out = 0.0
    for c in edl["clipes"]:
        F = fontes[c["fonte"]]; ws = F["w"]
        j0, j1 = c["janela"][0], c["janela"][1]
        ini = acha(ws, c["de"], j0, j1)
        if not ini:
            avisos.append(f"{c['id']}: início '{c['de']}' não achado em {j0}-{j1}s"); continue
        fim = acha(ws, c["ate"], ws[ini[0]]["t0"], j1 + 3)
        if not fim:
            avisos.append(f"{c['id']}: fim '{c['ate']}' não achado"); continue
        i0, i1 = ini[0], fim[1]
        sel = ws[i0:i1 + 1]
        # pedaços com pausas apertadas
        cortes, a0 = [], sel[0]["t0"] - FOLGA_ANTES
        for p, q in zip(sel, sel[1:]):
            if q["t0"] - p["t1"] > PAUSA_MAX:
                cortes.append((a0, p["t1"] + FOLGA_DEPOIS)); a0 = q["t0"] - FOLGA_ANTES
        cortes.append((a0, sel[-1]["t1"] + FOLGA_DEPOIS))
        clip_ini = t_out
        mapa = []  # (src0, src1, out0)
        for s0, s1 in cortes:
            s0 = max(0, s0)
            pecas.append({"fonte": c["fonte"], "s0": s0, "s1": s1, "div": c.get("dividida"), "clip_s0": cortes[0][0]})
            mapa.append((s0, s1, t_out)); t_out += s1 - s0
        clip_fim = t_out

        def para_saida(t):
            for s0, s1, o in mapa:
                if s0 <= t <= s1:
                    return o + (t - s0)
            return None

        # legenda: blocos de até 3 palavras / 18 caracteres
        bloco = []
        def fecha(bl):
            if not bl: return
            for k, w in enumerate(bl):
                t0 = para_saida(w["t0"]); t1 = para_saida(bl[k + 1]["t0"]) if k + 1 < len(bl) else para_saida(w["t1"])
                if t0 is None or t1 is None: continue
                partes = []
                for m, x in enumerate(bl):
                    tx = x["txt"].upper()
                    if m == k or norm(x["txt"]) in destaques:
                        tx = "{\\c" + COR_DESTAQUE + "}" + tx + "{\\c&HFFFFFF&}"
                    partes.append(tx)
                legenda.append((t0, max(t1, t0 + 0.05), " ".join(partes)))
        # aplica correções de transcrição juntando grupos de palavras
        sel2, i = [], 0
        while i < len(sel):
            for errado, certo in correc.items():
                n = len(errado.split())
                grupo = " ".join(w["txt"] for w in sel[i:i + n])
                if len(sel[i:i + n]) == n and norm(grupo).startswith(norm(errado)):
                    pont = re.sub(r"^.*?([,.?!]*)$", r"\1", sel[i + n - 1]["txt"])
                    sel2.append({"t0": sel[i]["t0"], "t1": sel[i + n - 1]["t1"], "txt": certo + pont})
                    i += n
                    break
            else:
                sel2.append(sel[i]); i += 1
        for w in ([] if edl["fontes"][c["fonte"]].get("sem_legenda") else sel2):
            bloco.append(w)
            if len(bloco) >= 3 or len(" ".join(x["txt"] for x in bloco)) > 18 or w["txt"][-1:] in ".?!,":
                fecha(bloco); bloco = []
        fecha(bloco)

        if c.get("titulo"):
            titulos.append((clip_ini, clip_fim if c["id"] != "virada" else min(clip_fim, clip_ini + 2.5), c["titulo"], "Titulo"))
        if c.get("final"):
            titulos.append((clip_fim - 3.0, clip_fim + 1.5, c["final"], "Final"))
        prox = 0
        for gat, txt in c.get("cartoes", []):
            r = None
            for k in range(prox, len(sel)):
                if norm(sel[k]["txt"]) == norm(gat):
                    r = k; break
            if r is None:
                avisos.append(f"{c['id']}: cartão '{gat}' não achado"); continue
            prox = r + 1
            t = para_saida(sel[r]["t0"])
            titulos.append((t, t + 2.0, txt, "Cartao"))
        for cat, alin in c.get("som_inicio", []):
            sons.append((cat, alin, clip_ini, c["id"]))
        for gat, cat, alin in c.get("som_palavra", []):
            for w in sel:
                if norm(w["txt"]) == norm(gat):
                    sons.append((cat, alin, para_saida(w["t0"]), c["id"])); break
            else:
                avisos.append(f"{c['id']}: som na palavra '{gat}' não achado")
        plano.append({"id": c["id"], "fonte": c["fonte"], "de": sel[0]["t0"], "ate": sel[-1]["t1"],
                      "texto": corrige(" ".join(w["txt"] for w in sel), correc),
                      "saida": [round(clip_ini, 2), round(clip_fim, 2)], "pedacos": len(cortes)})

    total = t_out
    titulos.append((0, 0, "", "x"))
    titulos = [t for t in titulos if t[3] != "x"]

    # --- sons
    idx = json.loads((Path(a.sons) / "indice.json").read_text(encoding="utf-8"))["sons"]
    usados, faixas_sfx = {}, []
    random.seed(7)
    for cat, alin, t_ev, cid in sons:
        cand = [s for s in idx if s["categoria"] == cat and s["duracao_util_s"] < 6]
        if not cand:
            avisos.append(f"{cid}: sem som de '{cat}'"); continue
        cand.sort(key=lambda s: usados.get(s["arquivo"], -99))
        s = cand[0]; usados[s["arquivo"]] = t_ev
        if alin == "pico":
            t0 = t_ev - s["tempo_ate_pico_s"]
        elif alin == "fim":
            t0 = t_ev - s["duracao_util_s"]
        else:
            t0 = t_ev
        lufs = s["lufs"] if s["lufs"] is not None else -18
        ganho = (-16 + NIVEL_SFX.get(cat, -12)) - lufs  # voz final ~ -16 antes do loudnorm
        faixas_sfx.append({"arquivo": str(Path(a.sons) / s["arquivo"]), "pula": s["inicio_s"],
                           "t0": round(max(0, t0), 3), "ganho_db": round(ganho, 1), "cat": cat, "clipe": cid})

    plano_out = {"duracao_s": round(total, 2), "clipes": plano, "sons": faixas_sfx, "avisos": avisos}
    (base / "plano_render.json").write_text(json.dumps(plano_out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"duração: {total:.1f}s, {len(pecas)} pedaços, {len(faixas_sfx)} sons")
    for x in avisos: print("AVISO:", x)
    if a.so_plano: return

    # --- ASS
    ass = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "",
           "[V4+ Styles]",
           "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
           "Style: Leg,Arial Black,44,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,4,2,2,40,40,330,1",
           "Style: Titulo,Arial Black,66,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,1,0,0,0,100,100,0,0,3,18,0,8,40,40,170,1",
           "Style: Cartao,Arial Black,92,&H001AC2FF,&H00FFFFFF,&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,6,3,5,40,40,0,1",
           "Style: Final,Arial Black,64,&H00FFFFFF,&H00FFFFFF,&H00000000,&HB4000000,1,0,0,0,100,100,0,0,3,24,0,5,40,40,0,1",
           "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    for t0, t1, txt in legenda:
        ass.append(f"Dialogue: 0,{ass_tempo(t0)},{ass_tempo(t1)},Leg,,0,0,0,,{txt}")
    for t0, t1, txt, st in titulos:
        anim = "{\\fad(80,80)\\t(0,120,\\fscx112\\fscy112)\\t(120,240,\\fscx100\\fscy100)}"
        ass.append(f"Dialogue: 1,{ass_tempo(t0)},{ass_tempo(t1)},{st},,0,0,0,,{anim}{txt}")
    (base / "legendas.ass").write_text("\n".join(ass), encoding="utf-8-sig")

    # --- ffmpeg: 1) cada pedaço vira um arquivo (pouca memória)  2) concat  3) legendas + sons
    tmp = base / "_pecas"; tmp.mkdir(exist_ok=True)
    ff = [a.ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    enc_v = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-r", str(FPS)]
    enc_a = ["-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2"]
    lista = []
    for n, p in enumerate(pecas):
        dur = p["s1"] - p["s0"]
        out = tmp / f"p{n:03d}.mov"
        esc = f"scale={W}:{{h}}:force_original_aspect_ratio=increase,crop={W}:{{h}},setsar=1,fps={FPS}"
        afx = f"afade=t=in:d=0.01,afade=t=out:st={max(0, dur - 0.012):.3f}:d=0.012"
        cmd = ff + ["-ss", f"{p['s0']:.3f}", "-t", f"{dur:.3f}", "-i", fontes[p["fonte"]]["video"]]
        if p["div"]:
            d0 = p["div"]["inicio"] + (p["s0"] - p["clip_s0"])
            cmd += ["-ss", f"{d0:.3f}", "-t", f"{dur:.3f}", "-i", fontes[p["div"]["fonte"]]["video"],
                    "-filter_complex", f"[0:v]{esc.format(h=H // 2)}[t];[1:v]{esc.format(h=H // 2)}[b];[t][b]vstack[v];[0:a]{afx}[a]",
                    "-map", "[v]", "-map", "[a]"]
        else:
            cmd += ["-vf", esc.format(h=H), "-af", afx]
        cmd += enc_v + enc_a + ["-t", f"{dur:.3f}", str(out)]
        subprocess.run(cmd, check=True)
        lista.append(f"file '{out.name}'")
    (tmp / "lista.txt").write_text("\n".join(lista), encoding="utf-8")
    junto = tmp / "junto.mov"
    subprocess.run(ff + ["-f", "concat", "-safe", "0", "-i", str(tmp / "lista.txt"), "-c", "copy", str(junto)], check=True)

    cmd = ff + ["-stats", "-i", str(junto)]
    fc, mix = ["[0:v]subtitles=legendas.ass[vout]"], ["[0:a]"]
    for k, s in enumerate(faixas_sfx):
        cmd += ["-i", s["arquivo"]]
        ms = int(s["t0"] * 1000)
        fc.append(f"[{k + 1}:a]atrim=start={s['pula']:.3f},asetpts=PTS-STARTPTS,aformat=sample_rates=48000:channel_layouts=stereo,volume={s['ganho_db']}dB,adelay={ms}|{ms}[s{k}]")
        mix.append(f"[s{k}]")
    fc.append("".join(mix) + f"amix=inputs={len(mix)}:normalize=0:duration=first,loudnorm=I=-14:TP=-1.5:LRA=11[aout]")
    (base / "filtro.txt").write_text(";\n".join(fc), encoding="utf-8")
    saida = (base / edl["saida"]).resolve(); saida.parent.mkdir(parents=True, exist_ok=True)
    cmd += ["-/filter_complex", "filtro.txt", "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-movflags", "+faststart", str(saida)]
    subprocess.run(cmd, check=True, cwd=base)
    print("ok ->", saida)


if __name__ == "__main__":
    main()
