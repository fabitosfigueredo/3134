"""Leitura da configuração (config.toml) e do token (variável de ambiente / .env)."""
from __future__ import annotations

import os
import tomllib
from pathlib import Path
from zoneinfo import ZoneInfo

RAIZ = Path(__file__).resolve().parent.parent
FUSO_SP = ZoneInfo("America/Sao_Paulo")


def carregar_config(caminho: str | Path | None = None) -> dict:
    caminho = Path(caminho) if caminho else RAIZ / "config.toml"
    with open(caminho, "rb") as f:
        cfg = tomllib.load(f)
    banco = Path(cfg["coleta"]["banco"])
    if not banco.is_absolute():
        cfg["coleta"]["banco"] = str(RAIZ / banco)
    return cfg


def _ler_dotenv(caminho: Path) -> dict:
    valores = {}
    if caminho.exists():
        for linha in caminho.read_text(encoding="utf-8").splitlines():
            linha = linha.strip()
            if not linha or linha.startswith("#") or "=" not in linha:
                continue
            chave, valor = linha.split("=", 1)
            valores[chave.strip()] = valor.strip().strip('"').strip("'")
    return valores


def obter_segredo(nome: str) -> str:
    valor = os.environ.get(nome) or _ler_dotenv(RAIZ / ".env").get(nome)
    if not valor:
        raise SystemExit(f"{nome} não encontrado. Coloque no arquivo .env (veja .env.exemplo) "
                         "ou defina a variável de ambiente.")
    return valor


def obter_token() -> str:
    return obter_segredo("SPTRANS_TOKEN")
