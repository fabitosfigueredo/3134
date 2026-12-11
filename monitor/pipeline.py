"""Executa a análise completa para um período — usado pelo dashboard e pelo relatório."""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from . import analise, db, terminal
from .passagens import detectar_passagens


@dataclass
class Parametros:
    ponto_nome: str
    ponto_lat: float
    ponto_lon: float
    ponto_raio_m: float
    terminal_nome: str
    terminal_lat: float
    terminal_lon: float
    terminal_raio_m: float
    limiar_concentracao: int
    posicao_antiga_min: float
    janela_agrupamento_min: float
    janelas_teste_min: list
    limiar_sem_atendimento_min: float
    lacuna_coleta_s: float
    janela_mesma_visita_s: float
    max_gap_trajetoria_s: float
    max_salto_m: float
    amostra_minima: int
    intervalo_coleta_s: float
    faixas: list = field(default_factory=list)

    @classmethod
    def de_config(cls, cfg: dict, sobrescritas: dict | None = None) -> "Parametros":
        a, pc, t = cfg["analise"], cfg["ponto_controle"], cfg["terminal"]
        p = cls(pc["nome"], pc["latitude"], pc["longitude"], pc["raio_m"],
                t["nome"], t["latitude"], t["longitude"], t["raio_m"], t["limiar_concentracao"],
                t["posicao_antiga_min"], a["janela_agrupamento_min"], a["janelas_teste_min"],
                a["limiar_sem_atendimento_min"], a["lacuna_coleta_s"], a["janela_mesma_visita_s"],
                a["max_gap_trajetoria_s"], a["max_salto_m"], a["amostra_minima"],
                cfg["coleta"]["intervalo_s"], cfg.get("faixas", []))
        for k, v in (sobrescritas or {}).items():
            if hasattr(p, k) and v not in (None, 0, 0.0):
                setattr(p, k, v)
        return p


def analisar(conn, inicio: str, fim: str, p: Parametros, programacao: pd.DataFrame | None = None) -> dict:
    pos = db.ler_posicoes(conn, inicio, fim)
    col = db.ler_coletas(conn, inicio, fim)
    linhas = db.ler_linhas(conn)

    lac = analise.lacunas_coleta(col, p.lacuna_coleta_s)
    pas = detectar_passagens(pos, p.ponto_lat, p.ponto_lon, p.ponto_raio_m,
                             p.janela_mesma_visita_s, p.max_gap_trajetoria_s, p.max_salto_m)
    itv = analise.calcular_intervalos(pas, lac, p.faixas)
    ev = analise.agrupamentos(itv, p.janela_agrupamento_min, p.ponto_nome)
    bur = analise.periodos_sem_atendimento(itv, p.limiar_sem_atendimento_min)
    cob = analise.cobertura_horaria(col, p.intervalo_coleta_s)

    pres = terminal.presenca_por_rodada(pos, p.terminal_lat, p.terminal_lon, p.terminal_raio_m, p.posicao_antiga_min)
    rodadas_ok = (col[col["status"].isin(analise.STATUS_OK)].groupby("rodada")["data_hora_coleta"].min().reset_index()
                  if not col.empty else pd.DataFrame())
    serie = terminal.serie_concentracao(pres, rodadas_ok)
    est = terminal.estadias(pres, tolerancia_s=max(180, 4 * p.intervalo_coleta_s))
    epi = terminal.episodios_concentracao(serie, p.limiar_concentracao, tolerancia_s=max(120, 3 * p.intervalo_coleta_s))
    bur = terminal.cruzar_buracos_terminal(bur, serie) if not bur.empty else bur

    return {
        "posicoes": pos, "coletas": col, "linhas": linhas, "lacunas": lac, "passagens": pas,
        "intervalos": itv, "agrupamentos": ev, "sem_atendimento": bur, "cobertura": cob,
        "indicadores": analise.indicadores(itv, p.amostra_minima),
        "indice_agrupamento": analise.indice_agrupamento(itv, p.janelas_teste_min),
        "por_faixa": analise.por_faixa(itv, ev, bur, p.faixas, p.amostra_minima),
        "por_hora": analise.passagens_por_hora(pas, cob),
        "recorrencia_agrupamentos": analise.recorrencia(ev, itv, "inicio"),
        "recorrencia_sem_atendimento": analise.recorrencia(bur, itv, "fim"),
        "presenca_terminal": pres, "serie_terminal": serie, "estadias_terminal": est,
        "episodios_terminal": epi, "frequencia_gps": analise.frequencia_atualizacao(pos),
        "resumo_coleta": analise.resumo_coleta(col),
        "programacao": analise.comparar_programacao(itv, programacao) if programacao is not None else pd.DataFrame(),
    }


def nomes_sentido(linhas: pd.DataFrame) -> dict:
    if linhas.empty:
        return {1: "Sentido 1", 2: "Sentido 2"}
    ativas = linhas[linhas["ativa"] == 1] if "ativa" in linhas else linhas
    return {int(r["sentido"]): r["descricao_sentido"] for _, r in ativas.iterrows()}
