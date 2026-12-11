"""Indicadores operacionais: intervalos, agrupamentos (bus bunching), períodos sem atendimento,
faixas horárias, recorrência, lacunas de coleta e comparação com a programação."""
from __future__ import annotations

from datetime import time

import numpy as np
import pandas as pd

STATUS_OK = ("ok", "vazio")
QUEBRA_OPERACAO_MIN = 180   # acima disso, considera fim/início de operação (não é intervalo)


# ---------------------------------------------------------------- faixas horárias
def _hhmm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def faixa_de(ts: pd.Timestamp, faixas: list[dict]) -> str:
    t = ts.time()
    for f in faixas:
        ini, fim = _hhmm(f["inicio"]), _hhmm(f["fim"])
        if (ini <= fim and ini <= t < fim) or (ini > fim and (t >= ini or t < fim)):
            return f["nome"]
    return "Fora das faixas"


def tipo_dia(ts: pd.Timestamp) -> str:
    return {5: "sabado", 6: "domingo"}.get(ts.weekday(), "util")


# ---------------------------------------------------------------- qualidade da coleta
def lacunas_coleta(coletas: pd.DataFrame, limite_s: float) -> pd.DataFrame:
    """Buracos entre coletas bem-sucedidas, por sentido."""
    cols = ["sentido", "inicio", "fim", "duracao_min"]
    if coletas.empty:
        return pd.DataFrame(columns=cols)
    ok = coletas[coletas["status"].isin(STATUS_OK)].sort_values("data_hora_coleta")
    linhas = []
    for sentido, g in ok.groupby("sentido"):
        t = g["data_hora_coleta"].reset_index(drop=True)
        d = t.diff().dt.total_seconds()
        for i in np.where(d > limite_s)[0]:
            linhas.append({"sentido": int(sentido), "inicio": t[i - 1], "fim": t[i],
                           "duracao_min": round(d[i] / 60, 1)})
    return pd.DataFrame(linhas, columns=cols)


def resumo_coleta(coletas: pd.DataFrame) -> pd.DataFrame:
    if coletas.empty:
        return pd.DataFrame()
    return (coletas.groupby("status")
            .agg(chamadas=("id_coleta", "count"), tempo_medio_ms=("tempo_resposta_ms", "mean"),
                 primeira=("data_hora_coleta", "min"), ultima=("data_hora_coleta", "max"))
            .reset_index().sort_values("chamadas", ascending=False))


def frequencia_atualizacao(pos: pd.DataFrame) -> pd.Series:
    """Segundos entre transmissões distintas consecutivas do mesmo veículo (valida a cadência real)."""
    if pos.empty:
        return pd.Series(dtype=float)
    d = (pos.drop_duplicates(["prefixo", "data_hora_posicao_utc"])
         .sort_values(["prefixo", "data_hora_posicao"]))
    s = d.groupby("prefixo")["data_hora_posicao"].diff().dt.total_seconds()
    return s[(s > 0) & (s < 900)]


def cobertura_horaria(coletas: pd.DataFrame, intervalo_s: float) -> pd.DataFrame:
    """Fração das coletas esperadas que tiveram sucesso, por data/hora/sentido."""
    if coletas.empty:
        return pd.DataFrame(columns=["data", "hora", "sentido", "cobertura"])
    c = coletas.copy()
    c["data"] = c["data_hora_coleta"].dt.date
    c["hora"] = c["data_hora_coleta"].dt.hour
    c["ok"] = c["status"].isin(STATUS_OK)
    g = c.groupby(["data", "hora", "sentido"])["ok"].sum().reset_index()
    g["cobertura"] = (g["ok"] / (3600 / intervalo_s)).clip(upper=1.0)
    return g[["data", "hora", "sentido", "cobertura"]]


# ---------------------------------------------------------------- intervalos
def calcular_intervalos(passagens: pd.DataFrame, lacunas: pd.DataFrame, faixas: list[dict]) -> pd.DataFrame:
    """Intervalo entre passagens consecutivas no mesmo ponto e sentido (8.1)."""
    if passagens.empty:
        return passagens.assign(intervalo_min=pd.Series(dtype=float))
    p = passagens.sort_values(["sentido", "hora_passagem"]).copy()
    g = p.groupby("sentido")
    p["prefixo_anterior"] = g["prefixo"].shift()
    p["hora_anterior"] = g["hora_passagem"].shift()
    p["confianca_anterior"] = g["confianca"].shift()
    p["intervalo_min"] = (p["hora_passagem"] - p["hora_anterior"]).dt.total_seconds() / 60

    quebra = (p["intervalo_min"] > QUEBRA_OPERACAO_MIN) | (p["hora_passagem"].dt.date != p["hora_anterior"].dt.date)
    p.loc[quebra, ["intervalo_min", "prefixo_anterior", "hora_anterior"]] = np.nan

    # intervalo que atravessa uma lacuna de coleta não é confiável (pode ter havido passagem não vista)
    p["lacuna_coleta"] = False
    if not lacunas.empty:
        for _, l in lacunas.iterrows():
            m = ((p["sentido"] == l["sentido"]) & (p["hora_anterior"] < l["fim"]) & (p["hora_passagem"] > l["inicio"]))
            p.loc[m, "lacuna_coleta"] = True
    p["confiavel"] = (p["intervalo_min"].notna() & ~p["lacuna_coleta"]
                      & (p["confianca"] != "baixa") & (p["confianca_anterior"] != "baixa"))
    p["faixa"] = p["hora_passagem"].apply(lambda t: faixa_de(t, faixas))
    p["tipo_dia"] = p["hora_passagem"].apply(tipo_dia)
    p["hora_do_dia"] = p["hora_passagem"].dt.hour
    return p.reset_index(drop=True)


def indicadores(intervalos: pd.DataFrame, amostra_minima: int = 30) -> dict:
    """Média, mediana, P90, máximo, desvio e CV (8.2 a 8.6) — só intervalos confiáveis."""
    s = intervalos.loc[intervalos.get("confiavel", pd.Series(dtype=bool)) == True, "intervalo_min"] \
        if not intervalos.empty else pd.Series(dtype=float)
    n = int(s.size)
    if n == 0:
        return {"n_intervalos": 0, "media_min": None, "mediana_min": None, "p90_min": None,
                "maior_min": None, "desvio_min": None, "cv": None, "amostra_suficiente": False}
    media = float(s.mean())
    desvio = float(s.std(ddof=1)) if n > 1 else 0.0
    return {"n_intervalos": n, "media_min": round(media, 1), "mediana_min": round(float(s.median()), 1),
            "p90_min": round(float(s.quantile(0.9)), 1), "maior_min": round(float(s.max()), 1),
            "desvio_min": round(desvio, 1), "cv": round(desvio / media, 2) if media else None,
            "amostra_suficiente": n >= amostra_minima}


# ---------------------------------------------------------------- agrupamentos (bus bunching)
def agrupamentos(intervalos: pd.DataFrame, janela_min: float, local: str = "") -> pd.DataFrame:
    """Sequências de 2+ ônibus no mesmo sentido com intervalos consecutivos <= janela (seção 10)."""
    cols = ["data", "inicio", "fim", "sentido", "qtd_onibus", "prefixos", "intervalos_internos_min",
            "duracao_grupo_min", "intervalo_antes_min", "tempo_ate_proxima_min", "proximo_prefixo",
            "lacuna_coleta_proxima", "faixa", "local"]
    if intervalos.empty:
        return pd.DataFrame(columns=cols)
    eventos = []
    for sentido, g in intervalos.sort_values("hora_passagem").groupby("sentido"):
        g = g.reset_index(drop=True)
        junto = (g["intervalo_min"] <= janela_min).to_numpy()   # NaN -> False
        i, n = 0, len(g)
        while i < n:
            if i + 1 < n and junto[i + 1]:
                j = i + 1
                while j + 1 < n and junto[j + 1]:
                    j += 1
                bloco = g.iloc[i:j + 1]
                prox = g.iloc[j + 1] if j + 1 < n else None
                eventos.append({
                    "data": bloco["hora_passagem"].iloc[0].date(),
                    "inicio": bloco["hora_passagem"].iloc[0], "fim": bloco["hora_passagem"].iloc[-1],
                    "sentido": int(sentido), "qtd_onibus": len(bloco),
                    "prefixos": ", ".join(bloco["prefixo"].astype(str)),
                    "intervalos_internos_min": ", ".join(f"{v:.1f}" for v in bloco["intervalo_min"].iloc[1:]),
                    "duracao_grupo_min": round((bloco["hora_passagem"].iloc[-1] - bloco["hora_passagem"].iloc[0]).total_seconds() / 60, 1),
                    "intervalo_antes_min": None if pd.isna(bloco["intervalo_min"].iloc[0]) else round(bloco["intervalo_min"].iloc[0], 1),
                    "tempo_ate_proxima_min": None if prox is None or pd.isna(prox["intervalo_min"]) else round(prox["intervalo_min"], 1),
                    "proximo_prefixo": None if prox is None else prox["prefixo"],
                    "lacuna_coleta_proxima": False if prox is None else bool(prox["lacuna_coleta"]),
                    "faixa": bloco["faixa"].iloc[0], "local": local})
                i = j + 1
            else:
                i += 1
    return pd.DataFrame(eventos, columns=cols)


def indice_agrupamento(intervalos: pd.DataFrame, janelas: list[float]) -> pd.DataFrame:
    """Para cada janela testada: eventos, ônibus envolvidos e % das passagens em agrupamento."""
    linhas = []
    total = len(intervalos)
    for jan in janelas:
        ev = agrupamentos(intervalos, jan)
        envolvidos = int(ev["qtd_onibus"].sum()) if not ev.empty else 0
        validos = intervalos["intervalo_min"].dropna() if total else pd.Series(dtype=float)
        linhas.append({"janela_min": jan, "eventos": len(ev), "onibus_envolvidos": envolvidos,
                       "pct_passagens_agrupadas": round(100 * envolvidos / total, 1) if total else 0.0,
                       "pct_intervalos_ate_janela": round(100 * (validos <= jan).mean(), 1) if len(validos) else 0.0})
    return pd.DataFrame(linhas)


# ---------------------------------------------------------------- períodos sem atendimento
def periodos_sem_atendimento(intervalos: pd.DataFrame, limiar_min: float) -> pd.DataFrame:
    if intervalos.empty:
        return pd.DataFrame()
    b = intervalos[intervalos["intervalo_min"] >= limiar_min].copy()
    b["situacao"] = np.where(b["confiavel"], "confirmado",
                             np.where(b["lacuna_coleta"], "inconclusivo (lacuna de coleta)",
                                      "inconclusivo (detecção de baixa confiança)"))
    return b[["hora_anterior", "hora_passagem", "sentido", "intervalo_min", "prefixo_anterior",
              "prefixo", "faixa", "situacao"]].rename(columns={
        "hora_anterior": "inicio", "hora_passagem": "fim", "prefixo_anterior": "ultimo_antes",
        "prefixo": "primeiro_depois"}).sort_values("intervalo_min", ascending=False).reset_index(drop=True)


# ---------------------------------------------------------------- recorte por faixa / hora
def por_faixa(intervalos: pd.DataFrame, eventos: pd.DataFrame, buracos: pd.DataFrame,
              faixas: list[dict], amostra_minima: int) -> pd.DataFrame:
    if intervalos.empty:
        return pd.DataFrame()
    linhas = []
    ordem = [f["nome"] for f in faixas] + ["Fora das faixas"]
    for (faixa, sentido), g in intervalos.groupby(["faixa", "sentido"]):
        ind = indicadores(g, amostra_minima)
        linhas.append({"faixa": faixa, "sentido": int(sentido), "passagens": len(g), **ind,
                       "agrupamentos": int(((eventos["faixa"] == faixa) & (eventos["sentido"] == sentido)).sum()) if not eventos.empty else 0,
                       "periodos_sem_atendimento": int(((buracos["faixa"] == faixa) & (buracos["sentido"] == sentido)).sum()) if not buracos.empty else 0})
    df = pd.DataFrame(linhas)
    df["ordem"] = df["faixa"].apply(lambda f: ordem.index(f) if f in ordem else 99)
    return df.sort_values(["ordem", "sentido"]).drop(columns="ordem").reset_index(drop=True)


def passagens_por_hora(passagens: pd.DataFrame, cobertura: pd.DataFrame, cobertura_minima: float = 0.8) -> pd.DataFrame:
    """Ônibus por hora no ponto (média entre dias), usando só horas com coleta suficiente."""
    if passagens.empty:
        return pd.DataFrame()
    p = passagens.assign(data=passagens["hora_passagem"].dt.date, hora=passagens["hora_passagem"].dt.hour)
    cont = p.groupby(["data", "hora", "sentido"]).size().rename("passagens").reset_index()
    base = cobertura[cobertura["cobertura"] >= cobertura_minima][["data", "hora", "sentido"]]
    base = base.merge(cont, on=["data", "hora", "sentido"], how="left").fillna({"passagens": 0})
    return (base.groupby(["hora", "sentido"])
            .agg(onibus_por_hora=("passagens", "mean"), dias_observados=("data", "nunique"))
            .round(1).reset_index())


def recorrencia(eventos: pd.DataFrame, intervalos: pd.DataFrame, coluna_hora: str = "inicio",
                dias_minimos: int = 3, pct_recorrente: float = 50) -> pd.DataFrame:
    """Distingue ocorrência pontual de padrão recorrente (requisito 13.9), por hora do dia e sentido."""
    if eventos.empty or intervalos.empty:
        return pd.DataFrame()
    obs = (intervalos.assign(data=intervalos["hora_passagem"].dt.date)
           .groupby(["hora_do_dia", "sentido"])["data"].nunique().rename("dias_observados"))
    ev = eventos.assign(hora_do_dia=pd.to_datetime(eventos[coluna_hora]).dt.hour,
                        data=pd.to_datetime(eventos[coluna_hora]).dt.date)
    occ = ev.groupby(["hora_do_dia", "sentido"]).agg(ocorrencias=("data", "size"), dias_com_ocorrencia=("data", "nunique"))
    df = occ.join(obs, how="left").reset_index()
    df["pct_dias"] = (100 * df["dias_com_ocorrencia"] / df["dias_observados"]).round(0)

    def classificar(r):
        if r["dias_observados"] < dias_minimos:
            return "amostra insuficiente"
        return "recorrente" if r["pct_dias"] >= pct_recorrente else "pontual"
    df["classificacao"] = df.apply(classificar, axis=1)
    return df.sort_values(["sentido", "hora_do_dia"]).reset_index(drop=True)


# ---------------------------------------------------------------- programação operacional
def comparar_programacao(intervalos: pd.DataFrame, programacao: pd.DataFrame) -> pd.DataFrame:
    """programacao: colunas sentido (1, 2 ou 'todos'), tipo_dia (util/sabado/domingo/todos),
    inicio (HH:MM), fim (HH:MM), intervalo_programado_min."""
    if intervalos.empty or programacao is None or programacao.empty:
        return pd.DataFrame()
    linhas = []
    for _, r in programacao.iterrows():
        ini, fim = _hhmm(str(r["inicio"])), _hhmm(str(r["fim"]))
        t = intervalos["hora_passagem"].dt.time
        m = (t >= ini) & (t < fim) if ini <= fim else (t >= ini) | (t < fim)
        if str(r["sentido"]).lower() != "todos":
            m &= intervalos["sentido"] == int(r["sentido"])
        if str(r["tipo_dia"]).lower() != "todos":
            m &= intervalos["tipo_dia"] == str(r["tipo_dia"]).lower()
        g = intervalos[m & intervalos["confiavel"]]
        prog = float(r["intervalo_programado_min"])
        s = g["intervalo_min"]
        linhas.append({**r.to_dict(), "intervalos_observados": len(s),
                       "mediana_observada_min": round(s.median(), 1) if len(s) else None,
                       "media_observada_min": round(s.mean(), 1) if len(s) else None,
                       "pct_acima_1_5x_programado": round(100 * (s > 1.5 * prog).mean(), 1) if len(s) else None,
                       "pct_abaixo_metade_programado": round(100 * (s < 0.5 * prog).mean(), 1) if len(s) else None})
    return pd.DataFrame(linhas)
