"""Etapa 1 — Validação cadastral.

    python descobrir.py                       consulta a linha, os sentidos e as paradas
    python descobrir.py --definir-ponto -23.58,-46.59       grava as coordenadas do ponto de controle
    python descobrir.py --definir-ponto parada:123456       usa as coordenadas de uma parada da API
    python descobrir.py --definir-terminal parada:654321    idem para o terminal
"""
from __future__ import annotations

import argparse
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from monitor import db
from monitor.api import criar_cliente
from monitor.coleta import salvar_linhas
from monitor.config import FUSO_SP, RAIZ, carregar_config
from monitor.geo import haversine

saida: list[str] = []


def out(msg: str = ""):
    print(msg)
    saida.append(msg)


def norm(s: str | None) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return s.upper()


def resolver_coordenada(valor: str, conn) -> tuple[float, float, str]:
    if valor.lower().startswith("parada:"):
        cp = int(valor.split(":", 1)[1])
        row = conn.execute("SELECT latitude, longitude, nome, endereco FROM paradas_linha WHERE codigo_parada=?",
                           (cp,)).fetchone()
        if not row:
            sys.exit(f"Parada {cp} não encontrada no banco. Rode `python descobrir.py` antes.")
        return row[0], row[1], f"parada {cp} — {row[2]} {row[3] or ''}".strip()
    lat, lon = (float(x) for x in valor.split(","))
    return lat, lon, "coordenada informada manualmente"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--definir-ponto", help="LAT,LON ou parada:CODIGO")
    ap.add_argument("--definir-terminal", help="LAT,LON ou parada:CODIGO")
    args = ap.parse_args()

    cfg = carregar_config(args.config)
    conn = db.conectar(cfg["coleta"]["banco"])

    if args.definir_ponto or args.definir_terminal:
        for chave, valor in (("ponto", args.definir_ponto), ("terminal", args.definir_terminal)):
            if valor:
                lat, lon, origem = resolver_coordenada(valor, conn)
                db.gravar_parametro(conn, f"{chave}_lat", lat)
                db.gravar_parametro(conn, f"{chave}_lon", lon)
                db.gravar_parametro(conn, f"{chave}_origem", origem)
                print(f"{chave}: ({lat:.6f}, {lon:.6f}) gravado no banco [{origem}]")
        return

    letreiro = cfg["linha"]["letreiro"]
    tipos = cfg["linha"]["tipos_linha"]
    cli = criar_cliente(cfg)
    cli.autenticar()
    out(f"Autenticado ({cli.modo}) em {datetime.now(FUSO_SP):%d/%m/%Y %H:%M:%S} — {cli.base_url}\n")

    # ---------------- linha e sentidos
    r = cli.buscar_linha(letreiro)
    itens = r.dados or []
    out(f"== Linha/Buscar '{letreiro}' ({r.tempo_ms:.0f} ms) — {len(itens)} resultado(s)")
    for it in itens:
        out(f"  cl={it.get('cl'):>6}  {it.get('lt')}-{it.get('tl')}  sl={it.get('sl')}  "
            f"tp='{it.get('tp')}'  ts='{it.get('ts')}'  circular={it.get('lc')}")
    escolhidas = salvar_linhas(conn, itens, tipos, letreiro)
    if not escolhidas:
        sys.exit(f"\nNenhum código compatível com {letreiro} e tipos {tipos}. Ajuste [linha] no config.toml.")
    variantes = {f"{i.get('lt')}-{i.get('tl')}" for i in itens if str(i.get("lt")) == letreiro}
    if len(variantes) > 1:
        out(f"  ATENÇÃO: há variantes {sorted(variantes)}; monitorando apenas tipos {tipos or 'todos'}.")
    out("\nCódigos que serão monitorados:")
    for it in escolhidas:
        tp, ts = it.get("tp"), it.get("ts")
        out(f"  sentido {it['sl']}: cl={it['cl']}  ({tp} → {ts})" if it["sl"] == 1 else
            f"  sentido {it['sl']}: cl={it['cl']}  ({ts} → {tp})")
    cls = {it["cl"] for it in escolhidas}
    if len(cls) < 2:
        out("  ATENÇÃO: só um código encontrado — verifique se a linha é circular.")

    # ---------------- paradas
    agora = datetime.now(FUSO_SP).strftime("%Y-%m-%d %H:%M:%S")
    todas = []
    for it in escolhidas:
        rp = cli.paradas_por_linha(it["cl"])
        ps = rp.dados or []
        out(f"\n== Parada/BuscarParadasPorLinha cl={it['cl']}: {len(ps)} paradas")
        for p in ps:
            conn.execute("INSERT OR REPLACE INTO paradas_linha VALUES (?,?,?,?,?,?,?)",
                         (it["cl"], p.get("cp"), p.get("np"), p.get("ed"), p.get("py"), p.get("px"), agora))
            todas.append({**p, "cl": it["cl"], "sl": it["sl"]})
    conn.commit()

    def listar(filtro: str, titulo: str):
        achadas = [p for p in todas if filtro in norm(p.get("np")) or filtro in norm(p.get("ed"))]
        out(f"\n-- {titulo}: {len(achadas)}")
        for p in achadas:
            out(f"  parada:{p['cp']:<9} sentido {p['sl']}  {p.get('np')!s:<35} {p.get('ed')!s:<40} ({p.get('py')}, {p.get('px')})")
    listar("VILA PRUDENTE", "Paradas da linha com 'Vila Prudente' no nome/endereço")
    listar("TAMANDUATE", "Paradas da linha com 'Tamanduateí' no nome/endereço")

    rb = cli.buscar_paradas("Vila Prudente")
    out(f"\n-- Parada/Buscar 'Vila Prudente' (API geral): {len(rb.dados or [])} resultado(s)")
    for p in (rb.dados or [])[:30]:
        out(f"  parada:{p.get('cp'):<9} {p.get('np')!s:<35} {p.get('ed')!s:<40} ({p.get('py')}, {p.get('px')})")

    # ---------------- ponto já configurado?
    par = db.ler_parametros(conn)
    lat0 = par.get("ponto_lat") or cfg["ponto_controle"]["latitude"]
    lon0 = par.get("ponto_lon") or cfg["ponto_controle"]["longitude"]
    if lat0 and lon0 and todas:
        out(f"\n-- Paradas da linha mais próximas do ponto de controle ({lat0}, {lon0}):")
        dist = sorted(((float(haversine(lat0, lon0, p["py"], p["px"])), p) for p in todas), key=lambda x: x[0])
        for d, p in dist[:8]:
            out(f"  {d:6.0f} m  parada:{p['cp']:<9} sentido {p['sl']}  {p.get('np')} — {p.get('ed')}")
    else:
        out("\nPonto de controle ainda sem coordenadas. Escolha uma parada acima e rode:\n"
            "  python descobrir.py --definir-ponto parada:CODIGO\n"
            "ou copie a coordenada do Google Maps (clique direito no ponto) e rode:\n"
            "  python descobrir.py --definir-ponto LAT,LON")

    # ---------------- teste de posição / frequência
    out("\n== Posicao/Linha (teste de coleta)")
    agora_utc = datetime.now(timezone.utc)
    for it in escolhidas:
        rv = cli.posicao_linha(it["cl"])
        vs = (rv.dados or {}).get("vs") or []
        idades = []
        for v in vs:
            try:
                idades.append((agora_utc - datetime.fromisoformat(v["ta"].replace("Z", "+00:00"))).total_seconds())
            except Exception:
                pass
        med = sorted(idades)[len(idades) // 2] if idades else None
        out(f"  cl={it['cl']} sentido {it['sl']}: {len(vs)} veículos  hr={(rv.dados or {}).get('hr')}  "
            f"idade mediana da posição: {med:.0f} s" if med is not None else
            f"  cl={it['cl']} sentido {it['sl']}: {len(vs)} veículos")
        if vs:
            out("    prefixos: " + ", ".join(sorted(str(v.get("p")) for v in vs)))

    arq = RAIZ / "dados" / f"descoberta_{datetime.now(FUSO_SP):%Y%m%d_%H%M}.txt"
    arq.parent.mkdir(exist_ok=True)
    arq.write_text("\n".join(saida), encoding="utf-8")
    print(f"\nRelatório da descoberta salvo em {arq}")


if __name__ == "__main__":
    main()
