"""Relatório técnico em Excel com as evidências do período."""
from __future__ import annotations

import io
from datetime import datetime

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .pipeline import Parametros

METODOLOGIA = [
    "Fonte: API Olho Vivo (SPTrans), recurso Posicao/Linha, consultado a cada {intervalo:.0f} s pela ferramenta própria.",
    "As posições são a última localização transmitida por cada veículo; o histórico é construído pela ferramenta (a API não fornece histórico).",
    "Passagens pelo ponto são ESTIMADAS a partir das coordenadas: raio de {raio:.0f} m ao redor de {ponto} ({lat:.6f}, {lon:.6f}).",
    "Detecção 'observada' = posição transmitida dentro do raio; 'interpolada' = o trajeto entre duas transmissões cruza o raio.",
    "Confiança: alta (observada), média (interpolada com transmissões a até 2 min), baixa (interpolada com transmissões mais espaçadas).",
    "Intervalo = horário da passagem atual − horário da passagem anterior, no mesmo ponto e sentido. Intervalos que atravessam lacunas de coleta são excluídos dos indicadores.",
    "Agrupamento: 2 ou mais ônibus consecutivos do mesmo sentido com intervalos de até {janela:g} min (janelas de {janelas} min também avaliadas).",
    "Período sem atendimento: intervalo igual ou superior a {limiar:g} min. Esse limiar é um parâmetro de análise, não um limite regulamentar.",
    "Terminal: veículos a até {raio_t:.0f} m de {terminal}. A presença no terminal não caracteriza irregularidade por si só (pode haver partida programada, intervalo regulamentar ou manutenção).",
    "Previsões de chegada não são usadas como horário de atendimento. Conclusões definitivas exigem a programação horária oficial da linha.",
]


def _formatar(ws, df: pd.DataFrame):
    cab = PatternFill("solid", fgColor="1F3A5F")
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = cab
        c.alignment = Alignment(vertical="center", wrap_text=True)
    ws.freeze_panes = "A2"
    for i, col in enumerate(df.columns, 1):
        amostra = [len(str(col))] + [len(str(v)) for v in df[col].head(200)]
        ws.column_dimensions[get_column_letter(i)].width = min(max(amostra) + 2, 60)
    if len(df):
        ws.auto_filter.ref = ws.dimensions


def _limpar(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for c in df.columns:
        if isinstance(df[c].dtype, pd.DatetimeTZDtype):
            df[c] = df[c].dt.tz_localize(None)
    return df


def gerar_excel(res: dict, p: Parametros, inicio: str, fim: str, nomes_sentido: dict,
                ocorrencias: pd.DataFrame | None = None) -> bytes:
    ind = res["indicadores"]
    sent = lambda df: df.assign(sentido=df["sentido"].map(lambda s: nomes_sentido.get(int(s), s) if pd.notna(s) else "")) if (not df.empty and "sentido" in df) else df

    resumo = pd.DataFrame([
        ("Período analisado", f"{inicio} a {fim}"),
        ("Gerado em", datetime.now().strftime("%d/%m/%Y %H:%M")),
        ("Ponto de controle", f"{p.ponto_nome} ({p.ponto_lat:.6f}, {p.ponto_lon:.6f}), raio {p.ponto_raio_m:.0f} m"),
        ("Passagens estimadas", len(res["passagens"])),
        ("Intervalos válidos (confiáveis)", ind["n_intervalos"]),
        ("Intervalo médio (min)", ind["media_min"]),
        ("Intervalo mediano (min)", ind["mediana_min"]),
        ("P90 do intervalo (min)", ind["p90_min"]),
        ("Maior intervalo (min)", ind["maior_min"]),
        ("Coeficiente de variação", ind["cv"]),
        ("Amostra suficiente?", "sim" if ind["amostra_suficiente"] else f"não (mínimo {p.amostra_minima} intervalos)"),
        (f"Agrupamentos (janela {p.janela_agrupamento_min:g} min)", len(res["agrupamentos"])),
        (f"Períodos sem atendimento (≥ {p.limiar_sem_atendimento_min:g} min)", len(res["sem_atendimento"])),
        ("Máx. veículos simultâneos no terminal", int(res["serie_terminal"]["no_terminal"].max()) if not res["serie_terminal"].empty else 0),
        (f"Episódios com ≥ {p.limiar_concentracao} veículos no terminal", len(res["episodios_terminal"])),
        ("Lacunas de coleta", len(res["lacunas"])),
    ], columns=["Indicador", "Valor"])

    metodologia = pd.DataFrame({"Metodologia e limitações": [m.format(
        intervalo=p.intervalo_coleta_s, raio=p.ponto_raio_m, ponto=p.ponto_nome, lat=p.ponto_lat, lon=p.ponto_lon,
        janela=p.janela_agrupamento_min, janelas=", ".join(str(j) for j in p.janelas_teste_min),
        limiar=p.limiar_sem_atendimento_min, raio_t=p.terminal_raio_m, terminal=p.terminal_nome) for m in METODOLOGIA]})

    itv = res["intervalos"]
    itv_cols = [c for c in ["data", "hora_passagem", "sentido", "prefixo", "prefixo_anterior", "intervalo_min",
                            "confianca", "lacuna_coleta", "confiavel", "faixa", "tipo_dia"] if c in itv]
    abas = {
        "Resumo": resumo,
        "Metodologia": metodologia,
        "Agrupamentos": sent(res["agrupamentos"]),
        "Sem atendimento": sent(res["sem_atendimento"]),
        "Índice de agrupamento": res["indice_agrupamento"],
        "Faixas horárias": sent(res["por_faixa"]),
        "Ônibus por hora": sent(res["por_hora"]),
        "Recorrência agrupamentos": sent(res["recorrencia_agrupamentos"]),
        "Recorrência sem atend.": sent(res["recorrencia_sem_atendimento"]),
        "Passagens": sent(res["passagens"]),
        "Intervalos": sent(itv[itv_cols]) if not itv.empty else itv,
        "Terminal - episódios": res["episodios_terminal"],
        "Terminal - estadias": sent(res["estadias_terminal"].rename(columns={"sentido_na_saida": "sentido"})),
        "Lacunas de coleta": sent(res["lacunas"]),
        "Qualidade da coleta": res["resumo_coleta"],
    }
    if not res["programacao"].empty:
        abas["Programação x observado"] = res["programacao"]
    if ocorrencias is not None and not ocorrencias.empty:
        abas["Ocorrências de campo"] = ocorrencias

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        for nome, df in abas.items():
            df = _limpar(df if df is not None else pd.DataFrame())
            if df.empty:
                df = pd.DataFrame({"Sem registros no período": []})
            df.to_excel(xw, sheet_name=nome[:31], index=False)
            _formatar(xw.sheets[nome[:31]], df)
        xw.sheets["Metodologia"].column_dimensions["A"].width = 140
    return buf.getvalue()
