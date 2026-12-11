"""Gera um banco de DEMONSTRAÇÃO com dados sintéticos, para conhecer o dashboard antes da coleta real.

    python demo.py            -> dados/demo.sqlite
    streamlit run dashboard.py -- --banco dados/demo.sqlite

Os dados são simulados (frota circulando, retenções no terminal, uma queda de coleta)
e NÃO representam a operação real da linha.
"""
from __future__ import annotations

import argparse
import random
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from monitor import db
from monitor.config import FUSO_SP, RAIZ
from monitor.geo import haversine

ROTA = [(-23.5674, -46.5075), (-23.5720, -46.5250), (-23.5790, -46.5450), (-23.5830, -46.5620),
        (-23.5843, -46.5760), (-23.5895, -46.5840), (-23.5932, -46.5893)]
PONTO = (-23.5843, -46.5760)
TERM_B = ROTA[-1]          # Tamanduateí
TERM_A = ROTA[0]           # Shopping Aricanduva
CL = {1: 1501, 2: 34269}   # códigos fictícios


def preparar_rota():
    lat = np.array([p[0] for p in ROTA]); lon = np.array([p[1] for p in ROTA])
    seg = haversine(lat[:-1], lon[:-1], lat[1:], lon[1:])
    cum = np.concatenate([[0], np.cumsum(seg)])
    return lat, lon, cum / cum[-1]


LAT, LON, FRAC = preparar_rota()


def ponto_na_rota(f: float, sentido: int):
    f = f if sentido == 1 else 1 - f
    return float(np.interp(f, FRAC, LAT)), float(np.interp(f, FRAC, LON))


def headway(h: float) -> float:
    if 6 <= h < 9 or 17 <= h < 20:
        return 8 * 60
    return 12 * 60 if 9 <= h < 17 else 15 * 60


def duracao_viagem(h: float, rng: random.Random) -> float:
    base = 40 * 60 * (1.35 if (6.5 <= h < 9.5 or 17 <= h < 20) else 1.0)
    d = base * rng.lognormvariate(0, 0.10)
    if rng.random() < 0.08:
        d += rng.uniform(8, 15) * 60
    return d


def simular_dia(dia: date, rng: random.Random, n_veic: int = 14):
    ini = 5 * 3600; fim_desp = 22.5 * 3600; fim = 23.5 * 3600
    retencoes = [(h * 3600, h * 3600 + rng.uniform(22, 30) * 60) for h in (7.4 + rng.uniform(0, .4), 12.8 + rng.uniform(0, .5), 18.0 + rng.uniform(0, .4))]
    prefixos = [str(32000 + 11 * i + rng.randint(0, 9)) for i in range(n_veic)]
    seg = {p: [] for p in prefixos}          # (tipo, ini, fim, sentido, dur)
    estado = {}
    filas = {"A": [], "B": []}
    for i, p in enumerate(prefixos):
        term = "A" if i % 2 == 0 else "B"
        filas[term].append(p); estado[p] = ("fila", term, ini)
    prox = {"A": ini, "B": ini + 300}
    t = ini
    while t < fim:
        h = t / 3600
        for p, e in list(estado.items()):
            if e[0] == "viagem" and t >= e[2] + e[3]:
                seg[p].append(("viagem", e[2], e[2] + e[3], e[1]))
                destino = "B" if e[1] == 1 else "A"
                if t > fim_desp + 1800:
                    estado[p] = ("recolhido",)
                else:
                    filas[destino].append(p); estado[p] = ("fila", destino, t)
        for term in ("A", "B"):
            retido = term == "B" and any(a <= t < b for a, b in retencoes)
            if t >= prox[term] and not retido and t < fim_desp and filas[term]:
                p = filas[term][0]
                if t - estado[p][2] >= 240 or estado[p][2] == ini:
                    filas[term].pop(0)
                    seg[p].append(("fila", estado[p][2], t, 1 if term == "A" else 2))
                    sentido = 1 if term == "A" else 2
                    estado[p] = ("viagem", sentido, t, duracao_viagem(h, rng))
                    prox[term] = max(prox[term] + headway(h), t + 120)
        t += 10
    for p, e in estado.items():
        if e[0] == "fila":
            seg[p].append(("fila", e[2], fim, 1 if e[1] == "A" else 2))
        elif e[0] == "viagem":
            seg[p].append(("viagem", e[2], min(e[2] + e[3], fim), e[1]))
    return seg


def posicao(segmentos, t, rng):
    for tipo, a, b, sentido in segmentos:
        if a <= t < b:
            if tipo == "viagem":
                lat, lon = ponto_na_rota((t - a) / (b - a), sentido)
                return lat + rng.gauss(0, 0.00008), lon + rng.gauss(0, 0.00008), sentido
            base = TERM_A if sentido == 1 else TERM_B
            return base[0] + rng.uniform(-0.0005, 0.0005), base[1] + rng.uniform(-0.0005, 0.0005), sentido
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--banco", default=str(RAIZ / "dados" / "demo.sqlite"))
    ap.add_argument("--dias", type=int, default=3)
    args = ap.parse_args()
    Path(args.banco).unlink(missing_ok=True)
    conn = db.conectar(args.banco)
    rng = random.Random(3134)

    conn.executemany("INSERT INTO linhas VALUES (?,?,?,?,?,?,?,?,?,?,?)", [
        (CL[1], "3134-10", 10, 1, 0, "SHOP. ARICANDUVA", "METRÔ TAMANDUATEÍ", "SHOP. ARICANDUVA → METRÔ TAMANDUATEÍ", 1, "demo", "{}"),
        (CL[2], "3134-10", 10, 2, 0, "SHOP. ARICANDUVA", "METRÔ TAMANDUATEÍ", "METRÔ TAMANDUATEÍ → SHOP. ARICANDUVA", 1, "demo", "{}")])
    for k, v in {"ponto_lat": PONTO[0], "ponto_lon": PONTO[1], "ponto_origem": "DEMONSTRAÇÃO",
                 "terminal_lat": TERM_B[0], "terminal_lon": TERM_B[1], "demo": True}.items():
        db.gravar_parametro(conn, k, v)

    dias, d = [], date.today() - timedelta(days=1)
    while len(dias) < args.dias:
        if d.weekday() < 5:
            dias.append(d)
        d -= timedelta(days=1)

    for k, dia in enumerate(sorted(dias)):
        seg = simular_dia(dia, rng)
        periodo = {p: rng.uniform(25, 50) for p in seg}
        offset = {p: rng.uniform(0, 50) for p in seg}
        meia_noite = datetime(dia.year, dia.month, dia.day, tzinfo=FUSO_SP)
        queda = (14 * 3600, 14 * 3600 + 15 * 60) if k == 0 else None
        t = 5 * 3600
        while t < 23.5 * 3600:
            momento = meia_noite + timedelta(seconds=t)
            rodada = int(momento.timestamp())
            for sentido in (1, 2):
                utc = momento.astimezone(timezone.utc)
                base = dict(rodada=rodada, utc=utc.strftime("%Y-%m-%dT%H:%M:%SZ"), loc=momento.strftime("%Y-%m-%d %H:%M:%S"))
                if queda and queda[0] <= t < queda[1]:
                    conn.execute("""INSERT INTO coletas (rodada,data_hora_coleta_utc,data_hora_coleta,recurso,codigo_linha,sentido,status,mensagem)
                                    VALUES (?,?,?,?,?,?,?,?)""", (rodada, base["utc"], base["loc"], "Posicao/Linha", CL[sentido], sentido,
                                                                   "falha_rede", "ConnectTimeout (simulado)"))
                    continue
                linhas = []
                for p, segs in seg.items():
                    tx = offset[p] + ((t - offset[p]) // periodo[p]) * periodo[p]
                    r = random.Random(hash((p, round(tx, 1))))
                    pos = posicao(segs, tx, r)
                    if pos and pos[2] == sentido:
                        ta = meia_noite + timedelta(seconds=tx)
                        linhas.append((p, pos[0], pos[1], ta.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), ta.strftime("%Y-%m-%d %H:%M:%S")))
                cur = conn.execute("""INSERT INTO coletas (rodada,data_hora_coleta_utc,data_hora_coleta,recurso,codigo_linha,sentido,status,
                                       http_status,tempo_resposta_ms,qtd_veiculos,hr_api) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                                   (rodada, base["utc"], base["loc"], "Posicao/Linha", CL[sentido], sentido,
                                    "ok" if linhas else "vazio", 200, round(rng.uniform(80, 400), 1), len(linhas), momento.strftime("%H:%M")))
                conn.executemany("""INSERT INTO posicoes (id_coleta,rodada,data_hora_coleta,data_hora_posicao_utc,data_hora_posicao,
                                    codigo_linha,sentido,prefixo,latitude,longitude,acessivel,origem_dado) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                                 [(cur.lastrowid, rodada, base["loc"], l[3], l[4], CL[sentido], sentido, l[0], l[1], l[2], 1, "DEMO")
                                  for l in linhas])
            t += 30
        conn.commit()
        print(f"{dia}: simulado")
    conn.execute("INSERT INTO ocorrencias_campo (data_hora, local, qtd_veiculos, prefixos, descricao, fotos, registrado_em) VALUES (?,?,?,?,?,?,?)",
                 (f"{sorted(dias)[-1]} 18:25", "Terminal Metrô Tamanduateí", 6, "", "EXEMPLO (demo): seis ônibus da linha parados ao mesmo tempo.", "[]", "demo"))
    conn.commit()
    print(f"Banco de demonstração: {args.banco}")


if __name__ == "__main__":
    main()
