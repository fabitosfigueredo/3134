"""Identificação de passagens estimadas pelo ponto de controle, a partir das posições.

Como a API só informa posições (não passagens), uma passagem é inferida quando:
  * uma posição transmitida cai dentro do raio do ponto (detecção "observada"), ou
  * o segmento entre duas posições consecutivas do mesmo veículo cruza o raio
    (detecção "interpolada": o ônibus passou entre duas transmissões).
Detecções do mesmo veículo e sentido próximas no tempo são fundidas numa única passagem,
evitando contagem dupla enquanto o ônibus permanece na área.
Toda passagem gerada aqui é ESTIMADA — não é registro oficial da SPTrans.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .geo import aproximacao_segmento, para_metros

COLUNAS = ["data", "hora_passagem", "prefixo", "sentido", "codigo_linha", "dist_min_m",
           "tipo_deteccao", "confianca", "entrada_area", "saida_area", "n_posicoes_area", "classificacao"]


def preparar_trajetorias(pos: pd.DataFrame) -> pd.DataFrame:
    """Remove posições repetidas (a API devolve a mesma 'ta' em várias coletas) e ordena."""
    df = pos.dropna(subset=["latitude", "longitude", "data_hora_posicao"]).copy()
    df = df[(df["latitude"] != 0) & (df["longitude"] != 0)]
    df = df.drop_duplicates(subset=["prefixo", "data_hora_posicao_utc"], keep="first")
    return df.sort_values(["prefixo", "data_hora_posicao"]).reset_index(drop=True)


def detectar_passagens(pos: pd.DataFrame, lat0: float, lon0: float, raio_m: float,
                       janela_mesma_visita_s: float = 600, max_gap_s: float = 300,
                       max_salto_m: float = 2500) -> pd.DataFrame:
    if pos.empty or not lat0 or not lon0:
        return pd.DataFrame(columns=COLUNAS)

    df = preparar_trajetorias(pos)
    if df.empty:
        return pd.DataFrame(columns=COLUNAS)
    x, y = para_metros(df["latitude"].to_numpy(), df["longitude"].to_numpy(), lat0, lon0)
    df["x"], df["y"] = x, y
    df["dist"] = np.hypot(x, y)
    df["t_ns"] = df["data_hora_posicao"].astype("datetime64[ns]").astype("int64")

    candidatos = []

    # 1) posições dentro do raio
    dentro = df[df["dist"] <= raio_m]
    if not dentro.empty:
        candidatos.append(pd.DataFrame({
            "prefixo": dentro["prefixo"], "sentido": dentro["sentido"], "codigo_linha": dentro["codigo_linha"],
            "t_ns": dentro["t_ns"], "dist": dentro["dist"], "observada": True, "dt_seg": np.nan}))

    # 2) segmentos entre posições consecutivas que cruzam o raio
    prox = df.groupby("prefixo").shift(-1)
    ok = (prox["t_ns"].notna()) & (prox["sentido"] == df["sentido"])
    seg = df[ok].copy()
    nx = prox[ok]
    seg["dt_s"] = (nx["t_ns"] - seg["t_ns"]) / 1e9
    seg["comp"] = np.hypot(nx["x"] - seg["x"], nx["y"] - seg["y"])
    seg = seg[(seg["dt_s"] > 0) & (seg["dt_s"] <= max_gap_s) & (seg["comp"] <= max_salto_m)]
    if not seg.empty:
        nx = nx.loc[seg.index]
        t, dmin = aproximacao_segmento(seg["x"].to_numpy(), seg["y"].to_numpy(),
                                       nx["x"].to_numpy(), nx["y"].to_numpy())
        cruza = dmin <= raio_m
        if cruza.any():
            s = seg[cruza]
            candidatos.append(pd.DataFrame({
                "prefixo": s["prefixo"], "sentido": s["sentido"], "codigo_linha": s["codigo_linha"],
                "t_ns": (s["t_ns"] + t[cruza] * s["dt_s"] * 1e9).astype("int64"),
                "dist": dmin[cruza],
                "observada": (s["dist"].to_numpy() <= raio_m) | (nx.loc[s.index, "dist"].to_numpy() <= raio_m),
                "dt_seg": s["dt_s"]}))

    if not candidatos:
        return pd.DataFrame(columns=COLUNAS)
    c = pd.concat(candidatos, ignore_index=True).sort_values(["prefixo", "sentido", "t_ns"])

    # 3) funde detecções da mesma visita
    gap = c.groupby(["prefixo", "sentido"])["t_ns"].diff() / 1e9
    c["visita"] = (gap.isna() | (gap > janela_mesma_visita_s)).cumsum()

    linhas = []
    for _, g in c.groupby("visita"):
        melhor = g.loc[g["dist"].idxmin()]
        observada = bool(g["observada"].any())
        if observada:
            conf = "alta"
        else:
            dt = g["dt_seg"].min()
            conf = "media" if dt <= 120 else "baixa"
        hora = pd.Timestamp(int(melhor["t_ns"]))
        linhas.append({
            "data": hora.date(), "hora_passagem": hora.floor("s"), "prefixo": melhor["prefixo"],
            "sentido": int(melhor["sentido"]), "codigo_linha": int(melhor["codigo_linha"]),
            "dist_min_m": round(float(g["dist"].min()), 1),
            "tipo_deteccao": "observada" if observada else "interpolada", "confianca": conf,
            "entrada_area": pd.Timestamp(int(g["t_ns"].min())).floor("s"),
            "saida_area": pd.Timestamp(int(g["t_ns"].max())).floor("s"),
            "n_posicoes_area": int(g["dt_seg"].isna().sum()), "classificacao": "estimada"})
    return pd.DataFrame(linhas, columns=COLUNAS).sort_values("hora_passagem").reset_index(drop=True)
