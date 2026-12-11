"""Monitoramento da concentração de veículos no terminal (seção 9).

A presença no terminal NÃO caracteriza irregularidade por si só: o veículo pode estar
aguardando partida programada, em intervalo regulamentar ou em manutenção.
"""
from __future__ import annotations

import pandas as pd

from .geo import haversine


def presenca_por_rodada(pos: pd.DataFrame, lat: float, lon: float, raio_m: float,
                        posicao_antiga_min: float) -> pd.DataFrame:
    """Estado da frota em cada rodada de coleta: quem está no terminal e quem está fora."""
    if pos.empty:
        return pos.assign(no_terminal=pd.Series(dtype=bool))
    p = pos.sort_values("data_hora_coleta").drop_duplicates(["rodada", "prefixo"]).copy()
    p["dist_terminal_m"] = haversine(p["latitude"], p["longitude"], lat, lon)
    p["no_terminal"] = p["dist_terminal_m"] <= raio_m
    idade = (p["data_hora_coleta"] - p["data_hora_posicao"]).dt.total_seconds() / 60
    p["posicao_antiga"] = idade > posicao_antiga_min
    return p


def serie_concentracao(pres: pd.DataFrame, rodadas_ok: pd.DataFrame | None = None) -> pd.DataFrame:
    """Quantidade de veículos no terminal a cada rodada (inclui rodadas com zero)."""
    cols = ["rodada", "data_hora", "no_terminal", "no_terminal_atualizados", "frota_localizada",
            "pct_frota_no_terminal", "prefixos_terminal"]
    if pres.empty:
        return pd.DataFrame(columns=cols)
    p = pres.assign(atualizado=pres["no_terminal"] & ~pres["posicao_antiga"])
    g = p.groupby("rodada")
    s = pd.DataFrame({"data_hora": g["data_hora_coleta"].min(), "no_terminal": g["no_terminal"].sum(),
                      "no_terminal_atualizados": g["atualizado"].sum(), "frota_localizada": g["prefixo"].nunique()})
    prefs = (p[p["no_terminal"]].sort_values("prefixo").groupby("rodada")["prefixo"]
             .agg(lambda x: ", ".join(x.astype(str))))
    s["prefixos_terminal"] = prefs.reindex(s.index).fillna("")
    s = s.reset_index()
    if rodadas_ok is not None and not rodadas_ok.empty:
        vazias = rodadas_ok[~rodadas_ok["rodada"].isin(s["rodada"])]
        if not vazias.empty:
            s = pd.concat([s, pd.DataFrame({"rodada": vazias["rodada"], "data_hora": vazias["data_hora_coleta"],
                                            "no_terminal": 0, "no_terminal_atualizados": 0,
                                            "frota_localizada": 0, "prefixos_terminal": ""})])
    s["no_terminal"] = s["no_terminal"].astype(int)
    s["no_terminal_atualizados"] = s["no_terminal_atualizados"].astype(int)
    s["pct_frota_no_terminal"] = (100 * s["no_terminal"] / s["frota_localizada"].where(s["frota_localizada"] > 0)).round(0)
    return s[cols].sort_values("data_hora").reset_index(drop=True)


def estadias(pres: pd.DataFrame, tolerancia_s: float = 180) -> pd.DataFrame:
    """Entrada, saída e permanência estimada de cada veículo na área do terminal.
    Se o veículo some da coleta por mais que a tolerância, a estadia é fechada sem saída observada."""
    cols = ["prefixo", "entrada", "saida", "permanencia_min", "observacoes", "saida_observada",
            "sentido_na_saida", "data"]
    if pres.empty or not pres["no_terminal"].any():
        return pd.DataFrame(columns=cols)
    p = pres.sort_values(["prefixo", "data_hora_coleta"]).reset_index(drop=True)
    mesmo = p["prefixo"].eq(p["prefixo"].shift())
    gap = p["data_hora_coleta"].diff().dt.total_seconds()
    quebra = ~mesmo | (gap > tolerancia_s)
    muda = quebra | p["no_terminal"].ne(p["no_terminal"].shift())
    p["bloco"] = muda.cumsum()
    # linha seguinte (para saber se a saída foi observada)
    p["prox_hora"] = p["data_hora_coleta"].shift(-1)
    p["prox_sentido"] = p["sentido"].shift(-1)
    p["prox_continua"] = ~quebra.shift(-1, fill_value=True)

    dentro = p[p["no_terminal"]]
    g = dentro.groupby("bloco")
    e = pd.DataFrame({"prefixo": g["prefixo"].first(), "entrada": g["data_hora_coleta"].min(),
                      "ultima": g["data_hora_coleta"].max(), "observacoes": g.size()})
    ult = dentro.loc[g["data_hora_coleta"].idxmax()].set_index("bloco")
    e["saida_observada"] = ult["prox_continua"].astype(bool)
    e["saida"] = ult["prox_hora"].where(e["saida_observada"], e["ultima"])
    e["sentido_na_saida"] = ult["prox_sentido"].where(e["saida_observada"])
    e["permanencia_min"] = ((e["saida"] - e["entrada"]).dt.total_seconds() / 60).round(1)
    e["data"] = e["entrada"].dt.date
    return e[cols].sort_values("entrada").reset_index(drop=True)


def episodios_concentracao(serie: pd.DataFrame, limiar: int, tolerancia_s: float = 120) -> pd.DataFrame:
    """Períodos contínuos com >= limiar veículos simultâneos no terminal."""
    cols = ["inicio", "fim", "duracao_min", "max_simultaneos", "prefixos"]
    if serie.empty:
        return pd.DataFrame(columns=cols)
    s = serie[serie["no_terminal"] >= limiar].sort_values("data_hora")
    if s.empty:
        return pd.DataFrame(columns=cols)
    novo = s["data_hora"].diff().dt.total_seconds().fillna(1e9) > tolerancia_s
    s = s.assign(ep=novo.cumsum())
    linhas = []
    for _, g in s.groupby("ep"):
        prefs = sorted({p for lst in g["prefixos_terminal"] for p in lst.split(", ") if p})
        linhas.append({"inicio": g["data_hora"].min(), "fim": g["data_hora"].max(),
                       "duracao_min": round((g["data_hora"].max() - g["data_hora"].min()).total_seconds() / 60, 1),
                       "max_simultaneos": int(g["no_terminal"].max()), "prefixos": ", ".join(prefs)})
    return pd.DataFrame(linhas, columns=cols)


def cruzar_buracos_terminal(buracos: pd.DataFrame, serie: pd.DataFrame) -> pd.DataFrame:
    """Para cada período sem atendimento no ponto: quantos ônibus estavam parados no terminal."""
    if buracos.empty or serie.empty:
        return buracos.assign(max_no_terminal=pd.Series(dtype=float), media_no_terminal=pd.Series(dtype=float))
    b = buracos.copy()
    mx, md = [], []
    for _, r in b.iterrows():
        janela = serie[(serie["data_hora"] >= r["inicio"]) & (serie["data_hora"] <= r["fim"])]
        mx.append(int(janela["no_terminal"].max()) if not janela.empty else None)
        md.append(round(float(janela["no_terminal"].mean()), 1) if not janela.empty else None)
    b["max_no_terminal"], b["media_no_terminal"] = mx, md
    return b
