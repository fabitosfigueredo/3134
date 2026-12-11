"""Dashboard operacional — Linha 3134.

    streamlit run dashboard.py                                  (banco do config.toml)
    streamlit run dashboard.py -- --banco dados/demo.sqlite     (demonstração)
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import pydeck as pdk
import streamlit as st

from monitor import analise as _an, db
from monitor.config import FUSO_SP, RAIZ, carregar_config
from monitor.pipeline import Parametros, analisar, nomes_sentido
from monitor.relatorio import gerar_excel

# ---------------------------------------------------------------- paleta (categórica + status)
COR_SENTIDO = {1: "#257de0", 2: "#f47230"}
COR_CRITICO, COR_SERIO, COR_NEUTRO, GRADE = "#dc3c3d", "#f18a59", "#9c9c9c", "#e7e7e7"
TINTA, TINTA2 = "#191919", "#666666"

st.set_page_config(page_title="Monitor Linha 3134", page_icon="🚌", layout="wide")

ap = argparse.ArgumentParser()
ap.add_argument("--banco")
ap.add_argument("--config")
args, _ = ap.parse_known_args(sys.argv[1:])
cfg = carregar_config(args.config)
BANCO = args.banco or cfg["coleta"]["banco"]
if not Path(BANCO).is_absolute():
    BANCO = str(RAIZ / BANCO)


def estilo(fig: go.Figure, altura: int = 380) -> go.Figure:
    fig.update_layout(height=altura, margin=dict(l=10, r=10, t=78, b=10), title_y=0.97, plot_bgcolor="white",
                      paper_bgcolor="white", font=dict(color=TINTA, size=13), hoverlabel=dict(bgcolor="white"),
                      legend=dict(orientation="h", yanchor="bottom", y=1.0, x=0, title=None))
    fig.update_xaxes(showgrid=False, linecolor=GRADE, tickfont=dict(color=TINTA2))
    fig.update_yaxes(gridcolor=GRADE, zeroline=False, tickfont=dict(color=TINTA2))
    return fig


def comprimir_eixo(fig: go.Figure, ts: pd.Series) -> go.Figure:
    """Esconde do eixo X os dias e as horas da madrugada sem nenhum dado (evita gráficos vazios à noite)."""
    ts = pd.to_datetime(ts).dropna()
    if ts.empty:
        return fig
    quebras = []
    dias = pd.date_range(ts.min().normalize(), ts.max().normalize(), freq="D")
    vazios = [d.strftime("%Y-%m-%d") for d in dias if d.date() not in set(ts.dt.date)]
    if vazios:
        quebras.append(dict(values=vazios, dvalue=86_400_000))
    horas = set(ts.dt.hour)
    h_min, h_max = min(horas), max(horas)
    if h_min > 0:   # nenhuma posição entre a última hora com dados e a primeira
        quebras.append(dict(bounds=[(h_max + 1) % 24, h_min], pattern="hour"))
    fig.update_xaxes(rangebreaks=quebras)
    return fig


def com_quebras(df: pd.DataFrame, col: str, max_gap_s: float) -> pd.DataFrame:
    """Insere linhas vazias onde há buraco nos dados, para a linha do gráfico não 'atravessar' a noite."""
    df = df.sort_values(col).reset_index(drop=True)
    gap = df[col].diff().dt.total_seconds() > max_gap_s
    if not gap.any():
        return df
    vazias = df.loc[gap, [col]].copy()
    vazias[col] = vazias[col] - pd.Timedelta(seconds=1)
    return pd.concat([df, vazias]).sort_values(col).reset_index(drop=True)


def fmt(v, suf=""):
    return "—" if v is None or (isinstance(v, float) and pd.isna(v)) else f"{v:g}{suf}" if isinstance(v, (int, float)) else str(v)


# ---------------------------------------------------------------- dados
conn = db.conectar(BANCO)
par_db = db.ler_parametros(conn)
ini_disp, fim_disp = db.intervalo_disponivel(conn)

st.sidebar.title("🚌 Linha 3134")
st.sidebar.caption(f"Banco: `{Path(BANCO).name}`")

if not ini_disp:
    st.title("Monitor de Regularidade — Linha 3134")
    st.info("Ainda não há coletas neste banco.\n\n1. `python descobrir.py` (Etapa 1 — cadastra a linha)\n"
            "2. `python coletar.py` (deixe rodando)\n\nPara conhecer o painel com dados simulados: "
            "`python demo.py` e depois `streamlit run dashboard.py -- --banco dados/demo.sqlite`.")
    st.stop()

d_min = pd.to_datetime(ini_disp).date()
d_max = pd.to_datetime(fim_disp).date()
periodo = st.sidebar.date_input("Período", value=(max(d_min, d_max - timedelta(days=6)), d_max),
                                min_value=d_min, max_value=d_max, format="DD/MM/YYYY")
if not isinstance(periodo, (list, tuple)) or len(periodo) != 2:
    st.sidebar.warning("Escolha a data inicial e a final.")
    st.stop()
inicio, fim = periodo[0].strftime("%Y-%m-%d"), (periodo[1] + timedelta(days=1)).strftime("%Y-%m-%d")

nomes = nomes_sentido(db.ler_linhas(conn))
sentidos = st.sidebar.multiselect("Sentidos", options=sorted(nomes), default=sorted(nomes),
                                  format_func=lambda s: nomes.get(s, f"Sentido {s}"))

pc, tm, an = cfg["ponto_controle"], cfg["terminal"], cfg["analise"]
with st.sidebar.expander("Parâmetros de análise", expanded=False):
    janela = st.select_slider("Janela de agrupamento (min)", options=an["janelas_teste_min"],
                              value=an["janela_agrupamento_min"])
    limiar = st.number_input("Sem atendimento a partir de (min)", 5, 120, int(an["limiar_sem_atendimento_min"]))
    st.markdown("**Ponto de controle**")
    p_lat = st.number_input("Latitude", value=float(par_db.get("ponto_lat") or pc["latitude"]), format="%.6f")
    p_lon = st.number_input("Longitude", value=float(par_db.get("ponto_lon") or pc["longitude"]), format="%.6f")
    p_raio = st.number_input("Raio do ponto (m)", 30, 500, int(pc["raio_m"]), step=10)
    st.markdown("**Terminal**")
    t_lat = st.number_input("Latitude ", value=float(par_db.get("terminal_lat") or tm["latitude"]), format="%.6f")
    t_lon = st.number_input("Longitude ", value=float(par_db.get("terminal_lon") or tm["longitude"]), format="%.6f")
    t_raio = st.number_input("Raio do terminal (m)", 50, 800, int(tm["raio_m"]), step=25)
    t_lim = st.number_input("Destacar concentração a partir de", 2, 20, int(tm["limiar_concentracao"]))

auto = st.sidebar.toggle("Atualizar sozinho a cada 60 s", value=False)
if st.sidebar.button("Recarregar agora"):
    st.cache_data.clear()

params = Parametros.de_config(cfg, dict(
    ponto_lat=p_lat, ponto_lon=p_lon, ponto_raio_m=p_raio, terminal_lat=t_lat, terminal_lon=t_lon,
    terminal_raio_m=t_raio, limiar_concentracao=t_lim, janela_agrupamento_min=janela,
    limiar_sem_atendimento_min=limiar))
versao = conn.execute("SELECT MAX(id_coleta) FROM coletas").fetchone()[0]


@st.cache_data(show_spinner="Processando posições…", max_entries=8)
def carregar(banco: str, inicio: str, fim: str, p: Parametros, versao: int, prog_json: str | None):
    c = db.conectar(banco)
    prog = pd.read_json(prog_json) if prog_json else None
    return analisar(c, inicio, fim, p, prog)


prog_json = st.session_state.get("programacao_json")
res = carregar(BANCO, inicio, fim, params, versao, prog_json)


def filtra(df: pd.DataFrame, col: str = "sentido") -> pd.DataFrame:
    return df[df[col].isin(sentidos)] if (not df.empty and col in df) else df


pas, itv = filtra(res["passagens"]), filtra(res["intervalos"])
ev, bur = filtra(res["agrupamentos"]), filtra(res["sem_atendimento"])
ind = _an.indicadores(itv, params.amostra_minima)
nome_s = lambda s: nomes.get(int(s), f"Sentido {s}")

# ---------------------------------------------------------------- cabeçalho
st.title("Monitor de Regularidade Operacional — Linha 3134")
st.caption(f"{params.ponto_nome} · {periodo[0]:%d/%m/%Y} a {periodo[1]:%d/%m/%Y} · fonte: API Olho Vivo (SPTrans) · "
           "passagens estimadas por geolocalização, não são registros oficiais")
if par_db.get("demo"):
    st.warning("**Banco de demonstração** — dados simulados, não representam a operação real.", icon="🧪")
if not p_lat or not p_lon:
    st.error("O ponto de controle ainda não tem coordenadas. Rode `python descobrir.py --definir-ponto ...` "
             "ou preencha em *Parâmetros de análise*. Sem isso não há passagens nem intervalos.")
if not ind["amostra_suficiente"]:
    st.info(f"Amostra ainda pequena ({ind['n_intervalos']} intervalos confiáveis; mínimo {params.amostra_minima}). "
            "Os números servem de acompanhamento, não de conclusão.")

abas = st.tabs(["Visão geral", "Mapa", "Passagens e intervalos", "Agrupamentos", "Faixas horárias",
                "Terminal", "Qualidade dos dados", "Ocorrências de campo", "Relatório"])


# ================================================================ 1. VISÃO GERAL
def visao_geral():
    pos = res["posicoes"]
    ultima = pos["rodada"].max() if not pos.empty else None
    atual = pos[pos["rodada"] == ultima] if ultima else pos
    serie = res["serie_terminal"]
    c = st.columns(6)
    c[0].metric("Veículos na última coleta", atual["prefixo"].nunique() if not atual.empty else 0)
    c[1].metric("No terminal agora", int(serie["no_terminal"].iloc[-1]) if not serie.empty else 0)
    ult = atual["data_hora_coleta"].max() if not atual.empty else None
    c[2].metric(f"Última atualização{f' ({ult:%d/%m})' if ult is not None else ''}", f"{ult:%H:%M:%S}" if ult is not None else "—")
    c[3].metric("Intervalo médio", fmt(ind["media_min"], " min"))
    c[4].metric("Maior intervalo", fmt(ind["maior_min"], " min"))
    c[5].metric(f"Agrupamentos (≤ {janela:g} min)", len(ev))
    c = st.columns(6)
    c[0].metric("Passagens estimadas", len(pas))
    c[1].metric("Intervalo mediano", fmt(ind["mediana_min"], " min"))
    c[2].metric("P90 do intervalo", fmt(ind["p90_min"], " min"))
    c[3].metric("Coef. de variação", fmt(ind["cv"]), help="Desvio-padrão ÷ média. Quanto maior, mais irregular.")
    c[4].metric(f"Sem atendimento (≥ {limiar:g} min)", int((bur["situacao"] == "confirmado").sum()) if not bur.empty else 0,
                help="Só os confirmados (sem lacuna de coleta).")
    c[5].metric("Máx. simultâneos no terminal", int(serie["no_terminal"].max()) if not serie.empty else 0)

    ph = filtra(res["por_hora"])
    if not ph.empty:
        fig = px.bar(ph.assign(Sentido=ph["sentido"].map(nome_s)), x="hora", y="onibus_por_hora", color="Sentido",
                     barmode="group", color_discrete_sequence=[COR_SENTIDO[s] for s in sorted(ph["sentido"].unique())],
                     labels={"hora": "Hora do dia", "onibus_por_hora": "Ônibus por hora"},
                     hover_data={"dias_observados": True}, title="Quantos ônibus passam por hora no ponto (média dos dias)")
        fig.update_traces(marker_line_width=0)
        fig.update_layout(bargap=0.25, bargroupgap=0.08)
        st.plotly_chart(estilo(fig, 330), width="stretch")


with abas[0]:
    visao_geral()

# ================================================================ 2. MAPA
with abas[1]:
    pos = res["posicoes"]
    if pos.empty:
        st.info("Sem posições no período.")
    else:
        ultima = pos["rodada"].max()
        atual = pos[(pos["rodada"] == ultima) & pos["sentido"].isin(sentidos)].copy()
        momento = atual["data_hora_coleta"].max()
        atual["idade_s"] = (atual["data_hora_coleta"] - atual["data_hora_posicao"]).dt.total_seconds().round()
        atual["sentido_nome"] = atual["sentido"].map(nome_s)
        hexrgb = lambda h: [int(h[i:i + 2], 16) for i in (1, 3, 5)]
        atual["cor"] = atual["sentido"].map(lambda s: hexrgb(COR_SENTIDO.get(int(s), "#9c9c9c")) + [230])
        atual["rotulo"] = atual["prefixo"].astype(str)
        zonas = pd.DataFrame([
            {"nome": params.ponto_nome, "lat": p_lat, "lon": p_lon, "raio": p_raio, "cor": [220, 60, 61, 50]},
            {"nome": params.terminal_nome, "lat": t_lat, "lon": t_lon, "raio": t_raio, "cor": [102, 102, 102, 45]}])
        paradas = pd.read_sql("SELECT DISTINCT nome, endereco, latitude AS lat, longitude AS lon FROM paradas_linha", conn)
        camadas = [
            pdk.Layer("ScatterplotLayer", zonas, get_position="[lon, lat]", get_radius="raio", get_fill_color="cor",
                      stroked=True, get_line_color=[25, 25, 25, 120], line_width_min_pixels=1, pickable=True),
            pdk.Layer("ScatterplotLayer", paradas, get_position="[lon, lat]", get_radius=12,
                      get_fill_color=[156, 156, 156, 160], pickable=True),
            pdk.Layer("ScatterplotLayer", atual, get_position="[longitude, latitude]", get_radius=35,
                      radius_min_pixels=6, get_fill_color="cor", stroked=True, get_line_color=[255, 255, 255],
                      line_width_min_pixels=2, pickable=True),
            pdk.Layer("TextLayer", atual, get_position="[longitude, latitude]", get_text="rotulo", get_size=13,
                      get_color=[25, 25, 25], get_pixel_offset=[0, -18], font_weight=600),
        ]
        centro_lat = atual["latitude"].mean() if not atual.empty else (p_lat or t_lat)
        centro_lon = atual["longitude"].mean() if not atual.empty else (p_lon or t_lon)
        st.caption(f"Posições da coleta de {momento:%d/%m/%Y %H:%M:%S}. Azul = {nome_s(1)} · Laranja = {nome_s(2)}. "
                   "Círculo vermelho = área do ponto de controle; cinza = área do terminal.")
        st.pydeck_chart(pdk.Deck(layers=camadas, initial_view_state=pdk.ViewState(
            latitude=centro_lat, longitude=centro_lon, zoom=13),
            tooltip={"text": "{rotulo}{nome}\n{sentido_nome}{endereco}"}), height=560)
        st.dataframe(atual[["prefixo", "sentido_nome", "data_hora_posicao", "idade_s", "latitude", "longitude"]]
                     .rename(columns={"sentido_nome": "sentido", "data_hora_posicao": "posição de", "idade_s": "idade da posição (s)"})
                     .sort_values("sentido"), hide_index=True, width="stretch")

# ================================================================ 3. PASSAGENS E INTERVALOS
with abas[2]:
    if itv.empty:
        st.info("Nenhuma passagem estimada no período (verifique as coordenadas e o raio do ponto).")
    else:
        d = itv.dropna(subset=["intervalo_min"]).copy()
        d["classe"] = "Normal"
        d.loc[d["intervalo_min"] <= janela, "classe"] = f"Agrupado (≤ {janela:g} min)"
        d.loc[d["intervalo_min"] >= limiar, "classe"] = f"Sem atendimento (≥ {limiar:g} min)"
        d.loc[~d["confiavel"], "classe"] = "Não confiável (lacuna/baixa confiança)"
        cores = {"Normal": "#257de0", f"Agrupado (≤ {janela:g} min)": COR_CRITICO,
                 f"Sem atendimento (≥ {limiar:g} min)": COR_SERIO, "Não confiável (lacuna/baixa confiança)": COR_NEUTRO}
        for s in sorted(d["sentido"].unique()):
            ds = d[d["sentido"] == s]
            fig = px.scatter(ds, x="hora_passagem", y="intervalo_min", color="classe", color_discrete_map=cores,
                             symbol="classe", symbol_map={k: v for k, v in zip(cores, ["circle", "x", "diamond", "circle-open"])},
                             hover_data={"prefixo": True, "prefixo_anterior": True, "confianca": True, "classe": False},
                             labels={"hora_passagem": "Passagem", "intervalo_min": "Intervalo desde o anterior (min)"},
                             title=f"Intervalos entre ônibus — {nome_s(s)}")
            fig.update_traces(marker=dict(size=9, line=dict(width=1, color="white")))
            fig.add_hline(y=janela, line_dash="dot", line_color=COR_CRITICO, line_width=1)
            fig.add_hline(y=limiar, line_dash="dot", line_color=COR_SERIO, line_width=1)
            st.plotly_chart(comprimir_eixo(estilo(fig, 380), ds["hora_passagem"]), width="stretch")
        st.caption("Cada ponto é uma passagem; a altura é o tempo desde o ônibus anterior no mesmo sentido. "
                   "Pontos colados embaixo seguidos de um ponto alto = ônibus agrupados e depois um buraco.")

        c1, c2 = st.columns(2)
        h = px.histogram(d[d["confiavel"]].assign(Sentido=d["sentido"].map(nome_s)), x="intervalo_min", color="Sentido",
                         nbins=40, barmode="overlay", opacity=0.75, title="Distribuição dos intervalos",
                         color_discrete_sequence=[COR_SENTIDO[s] for s in sorted(d["sentido"].unique())],
                         labels={"intervalo_min": "Intervalo (min)"})
        c1.plotly_chart(estilo(h, 320).update_yaxes(title="Quantidade"), width="stretch")
        rows = []
        for s in sorted(d["sentido"].unique()):
            i = _an.indicadores(itv[itv["sentido"] == s], params.amostra_minima)
            rows.append({"Sentido": nome_s(s), **i})
        c2.markdown("**Indicadores por sentido**")
        c2.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")

        st.markdown("**Histórico de passagens**")
        tab = itv[["hora_passagem", "prefixo", "sentido", "intervalo_min", "prefixo_anterior", "confianca",
                   "tipo_deteccao", "dist_min_m", "lacuna_coleta", "faixa"]].copy()
        tab.insert(0, "data", tab["hora_passagem"].dt.strftime("%d/%m/%Y"))
        tab["hora_passagem"] = tab["hora_passagem"].dt.strftime("%H:%M:%S")
        tab["sentido"] = tab["sentido"].map(nome_s)
        tab["intervalo_min"] = tab["intervalo_min"].round(1)
        st.dataframe(tab.sort_values(["data", "hora_passagem"], ascending=False), hide_index=True, width="stretch",
                     column_config={"hora_passagem": "horário", "intervalo_min": "intervalo (min)",
                                    "dist_min_m": "distância mín. (m)"})

# ================================================================ 4. AGRUPAMENTOS
with abas[3]:
    st.markdown("**Índice de agrupamento por janela testada**")
    ia = _an.indice_agrupamento(itv, params.janelas_teste_min) if not itv.empty else pd.DataFrame()
    st.dataframe(ia, hide_index=True, width="stretch", column_config={
        "janela_min": "janela (min)", "eventos": "agrupamentos", "onibus_envolvidos": "ônibus envolvidos",
        "pct_passagens_agrupadas": st.column_config.NumberColumn("% das passagens em grupo", format="%.1f%%"),
        "pct_intervalos_ate_janela": st.column_config.NumberColumn("% dos intervalos ≤ janela", format="%.1f%%")})
    st.caption("A especificação não fixa um limite de irregularidade: compare as janelas e, quando houver, a programação oficial.")

    st.markdown(f"**Ocorrências de agrupamento (janela {janela:g} min)** — {len(ev)} no período")
    if not ev.empty:
        e = ev.copy()
        e["sentido"] = e["sentido"].map(nome_s)
        e["data"] = pd.to_datetime(e["inicio"]).dt.strftime("%d/%m/%Y")
        e["inicio"] = pd.to_datetime(e["inicio"]).dt.strftime("%H:%M:%S")
        e["fim"] = pd.to_datetime(e["fim"]).dt.strftime("%H:%M:%S")
        st.dataframe(e.drop(columns=["local"]).sort_values(["data", "inicio"], ascending=False), hide_index=True,
                     width="stretch", column_config={"tempo_ate_proxima_min": "tempo até o próximo (min)",
                                                    "intervalo_antes_min": "intervalo antes (min)",
                                                    "qtd_onibus": "ônibus", "duracao_grupo_min": "duração do grupo (min)"})
        mapa = ev.assign(hora=pd.to_datetime(ev["inicio"]).dt.hour, dia=pd.to_datetime(ev["inicio"]).dt.strftime("%d/%m"))
        piv = mapa.pivot_table(index="dia", columns="hora", values="qtd_onibus", aggfunc="count", fill_value=0)
        piv = piv.reindex(columns=range(int(mapa["hora"].min()), int(mapa["hora"].max()) + 1), fill_value=0)
        hm = px.imshow(piv, color_continuous_scale=["#ffffff", "#cce3fd", "#6aabf1", "#2370cd", "#0e3d7e"],
                       labels=dict(x="Hora do dia", y="Dia", color="Agrupamentos"), aspect="auto",
                       title="Quando os agrupamentos acontecem (dia × hora)", text_auto=True)
        st.plotly_chart(estilo(hm, 120 + 32 * len(piv)), width="stretch")
    rec = filtra(res["recorrencia_agrupamentos"])
    if not rec.empty:
        st.markdown("**Pontual ou recorrente?** (por hora do dia — recorrente = em ≥ 50% dos dias observados, com pelo menos 3 dias)")
        st.dataframe(rec.assign(sentido=rec["sentido"].map(nome_s)), hide_index=True, width="stretch")

    st.markdown(f"**Períodos sem atendimento (≥ {limiar:g} min)** — com a situação do terminal no mesmo momento")
    if bur.empty:
        st.write("Nenhum no período.")
    else:
        b = bur.copy()
        b["sentido"] = b["sentido"].map(nome_s)
        b["intervalo_min"] = b["intervalo_min"].round(1)
        st.dataframe(b, hide_index=True, width="stretch", column_config={
            "max_no_terminal": "máx. ônibus no terminal durante o buraco", "media_no_terminal": "média no terminal"})

# ================================================================ 5. FAIXAS HORÁRIAS
with abas[4]:
    pf = filtra(res["por_faixa"])
    if pf.empty:
        st.info("Sem intervalos no período.")
    else:
        st.dataframe(pf.assign(sentido=pf["sentido"].map(nome_s)), hide_index=True, width="stretch")
        ordem = [f["nome"] for f in params.faixas]
        bx = px.box(itv[itv["confiavel"]].assign(Sentido=itv["sentido"].map(nome_s)), x="faixa", y="intervalo_min",
                    color="Sentido", category_orders={"faixa": ordem}, points=False,
                    color_discrete_sequence=[COR_SENTIDO[s] for s in sorted(itv["sentido"].unique())],
                    labels={"faixa": "", "intervalo_min": "Intervalo (min)"}, title="Intervalos por faixa horária")
        st.plotly_chart(estilo(bx, 360), width="stretch")
        med = (itv[itv["confiavel"]].assign(dia=itv["hora_passagem"].dt.strftime("%d/%m"))
               .pivot_table(index="dia", columns="hora_do_dia", values="intervalo_min", aggfunc="median"))
        hm = px.imshow(med.round(0), color_continuous_scale=["#cce3fd", "#6aabf1", "#2370cd", "#0e3d7e"],
                       labels=dict(x="Hora do dia", y="Dia", color="Mediana (min)"), aspect="auto", text_auto=True,
                       title="Intervalo mediano por dia e hora")
        st.plotly_chart(estilo(hm, 120 + 32 * len(med)), width="stretch")
    st.caption("As faixas são configuradas em [[faixas]] no config.toml.")

    st.markdown("**Comparação com a programação operacional**")
    st.caption("Envie um CSV com as colunas: sentido (1, 2 ou todos), tipo_dia (util, sabado, domingo ou todos), "
               "inicio (HH:MM), fim (HH:MM), intervalo_programado_min.")
    arq = st.file_uploader("Programação (CSV)", type="csv")
    if arq is not None:
        prog = pd.read_csv(arq, sep=None, engine="python")
        novo = prog.to_json()
        if novo != st.session_state.get("programacao_json"):
            st.session_state["programacao_json"] = novo
            st.rerun()
    if not res["programacao"].empty:
        st.dataframe(res["programacao"], hide_index=True, width="stretch")

# ================================================================ 6. TERMINAL
with abas[5]:
    serie = res["serie_terminal"]
    st.caption(f"{params.terminal_nome} · raio {t_raio} m. Presença no terminal não é irregularidade por si só — "
               "pode ser partida programada, intervalo regulamentar ou manutenção.")
    if serie.empty:
        st.info("Sem dados do terminal no período.")
    else:
        c = st.columns(4)
        c[0].metric("Máximo simultâneo", int(serie["no_terminal"].max()))
        c[1].metric(f"Episódios com ≥ {t_lim}", len(res["episodios_terminal"]))
        pct = 100 * (serie["no_terminal"] >= t_lim).mean()
        c[2].metric(f"% do tempo com ≥ {t_lim}", f"{pct:.1f}%")
        est = res["estadias_terminal"]
        c[3].metric("Permanência mediana", fmt(round(est["permanencia_min"].median(), 1) if not est.empty else None, " min"))
        sq = com_quebras(serie, "data_hora", 600)
        fig = go.Figure(go.Scatter(x=sq["data_hora"], y=sq["no_terminal"], mode="lines", connectgaps=False, line=dict(width=2, color="#257de0", shape="hv"),
                                   customdata=sq[["prefixos_terminal"]], name="no terminal",
                                   hovertemplate="%{x|%d/%m %H:%M}<br>%{y} ônibus<br>%{customdata[0]}<extra></extra>"))
        fig.add_hline(y=t_lim, line_dash="dot", line_color=COR_SERIO, line_width=1,
                      annotation_text=f"limiar {t_lim}", annotation_font_color=TINTA2)
        fig.update_layout(title="Ônibus da linha na área do terminal", yaxis_title="Veículos", hovermode="x unified")
        st.plotly_chart(comprimir_eixo(estilo(fig, 380), serie["data_hora"]), width="stretch")
        st.markdown(f"**Episódios de concentração (≥ {t_lim} veículos)**")
        st.dataframe(res["episodios_terminal"], hide_index=True, width="stretch")
        st.markdown("**Estadias dos veículos no terminal**")
        e = est.copy()
        e["sentido_na_saida"] = e["sentido_na_saida"].map(lambda s: nome_s(s) if pd.notna(s) else "")
        st.dataframe(e.sort_values("entrada", ascending=False), hide_index=True, width="stretch")

# ================================================================ 7. QUALIDADE
with abas[6]:
    st.markdown("**Chamadas à API por situação**")
    st.dataframe(res["resumo_coleta"], hide_index=True, width="stretch")
    st.markdown("**Lacunas de coleta** (intervalos que as atravessam são excluídos dos indicadores)")
    lac = res["lacunas"].copy()
    if not lac.empty:
        lac["tipo"] = lac["duracao_min"].map(lambda m: "provável fim/início de operação ou coletor desligado" if m > 180 else "falha de coleta")
        lac["sentido"] = lac["sentido"].map(nome_s)
    st.dataframe(lac, hide_index=True, width="stretch")
    falhas = res["coletas"][~res["coletas"]["status"].isin(["ok", "vazio"])]
    if not falhas.empty:
        st.markdown("**Falhas registradas**")
        st.dataframe(falhas[["data_hora_coleta", "status", "http_status", "mensagem"]].sort_values("data_hora_coleta", ascending=False),
                     hide_index=True, width="stretch")
    c1, c2 = st.columns(2)
    fg = res["frequencia_gps"]
    if not fg.empty:
        h = px.histogram(fg, nbins=40, title=f"Cadência real das transmissões (mediana {fg.median():.0f} s)",
                         labels={"value": "Segundos entre posições novas do mesmo ônibus"}, color_discrete_sequence=["#257de0"])
        c1.plotly_chart(estilo(h, 300).update_layout(showlegend=False).update_yaxes(title="Quantidade"), width="stretch")
    col = res["coletas"]
    if not col.empty and col["tempo_resposta_ms"].notna().any():
        t = px.histogram(col.dropna(subset=["tempo_resposta_ms"]), x="tempo_resposta_ms", nbins=40,
                         title="Tempo de resposta da API", labels={"tempo_resposta_ms": "ms"}, color_discrete_sequence=["#257de0"])
        c2.plotly_chart(estilo(t, 300).update_yaxes(title="Quantidade"), width="stretch")
    st.caption("Se a cadência real for bem maior que o intervalo de coleta, dá para aumentar o intervalo em config.toml sem perder informação.")

# ================================================================ 8. OCORRÊNCIAS DE CAMPO
with abas[7]:
    st.caption("Registre o que você viu na rua (ex.: seis ônibus parados no terminal). Fotos ficam em dados/fotos/.")
    with st.form("ocorrencia", clear_on_submit=True):
        c1, c2, c3 = st.columns(3)
        d_oc = c1.date_input("Data", value=date.today(), format="DD/MM/YYYY")
        h_oc = c2.time_input("Horário", value=datetime.now(FUSO_SP).time().replace(second=0, microsecond=0))
        q_oc = c3.number_input("Qtd. de ônibus", 0, 50, 0)
        l_oc = st.selectbox("Local", [params.terminal_nome, params.ponto_nome, "Outro"])
        pr_oc = st.text_input("Prefixos (se anotou)", placeholder="ex.: 32045, 32071")
        ds_oc = st.text_area("Descrição")
        fotos = st.file_uploader("Fotos", type=["jpg", "jpeg", "png", "heic"], accept_multiple_files=True)
        if st.form_submit_button("Registrar ocorrência"):
            pasta = RAIZ / "dados" / "fotos"
            pasta.mkdir(parents=True, exist_ok=True)
            caminhos = []
            for f in fotos or []:
                destino = pasta / f"{d_oc:%Y%m%d}_{h_oc:%H%M}_{f.name}"
                destino.write_bytes(f.getbuffer())
                caminhos.append(str(destino.relative_to(RAIZ)))
            conn.execute("""INSERT INTO ocorrencias_campo (data_hora, local, qtd_veiculos, prefixos, descricao, fotos, registrado_em)
                            VALUES (?,?,?,?,?,?,?)""", (f"{d_oc} {h_oc:%H:%M}", l_oc, q_oc, pr_oc, ds_oc,
                                                         json.dumps(caminhos), datetime.now(FUSO_SP).strftime("%Y-%m-%d %H:%M:%S")))
            conn.commit()
            st.success("Ocorrência registrada.")
    oc = db.ler_ocorrencias(conn)
    for _, r in oc.iterrows():
        with st.expander(f"{r['data_hora']} — {r['local']} — {r['qtd_veiculos']} ônibus"):
            st.write(r["descricao"] or "")
            if r["prefixos"]:
                st.write(f"Prefixos: {r['prefixos']}")
            ts = pd.to_datetime(r["data_hora"], errors="coerce")
            sr = res["serie_terminal"]
            if pd.notna(ts) and not sr.empty:
                perto = sr.iloc[(sr["data_hora"] - ts).abs().argsort()[:1]]
                if not perto.empty and abs((perto["data_hora"].iloc[0] - ts).total_seconds()) < 600:
                    st.write(f"Na coleta mais próxima ({perto['data_hora'].iloc[0]:%H:%M}), a API mostrava "
                             f"**{int(perto['no_terminal'].iloc[0])}** ônibus no terminal: {perto['prefixos_terminal'].iloc[0]}")
            fotos_r = json.loads(r["fotos"] or "[]")
            if fotos_r:
                st.image([str(RAIZ / f) for f in fotos_r if (RAIZ / f).exists()], width=260)

# ================================================================ 9. RELATÓRIO
with abas[8]:
    st.markdown("Relatório técnico em Excel com resumo, metodologia, agrupamentos, períodos sem atendimento, "
                "faixas horárias, recorrência, passagens, terminal, lacunas e ocorrências de campo — "
                "pronto para anexar a uma reclamação à SPTrans.")
    if st.button("Gerar relatório do período"):
        xlsx = gerar_excel(res, params, periodo[0].strftime("%d/%m/%Y"), periodo[1].strftime("%d/%m/%Y"),
                           nomes, db.ler_ocorrencias(conn))
        st.download_button("Baixar Excel", xlsx, file_name=f"linha3134_{periodo[0]:%Y%m%d}_{periodo[1]:%Y%m%d}.xlsx",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

if auto:
    import time
    time.sleep(60)   # a versão do banco muda a cada coleta, então o cache se renova sozinho
    st.rerun()
