"""Funções geográficas (distâncias em metros)."""
from __future__ import annotations

import numpy as np

R_TERRA = 6_371_000.0


def haversine(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 2 * R_TERRA * np.arcsin(np.sqrt(a))


def para_metros(lat, lon, lat0, lon0):
    """Projeção local equiretangular centrada em (lat0, lon0) — suficiente para alguns km."""
    x = np.radians(np.asarray(lon) - lon0) * R_TERRA * np.cos(np.radians(lat0))
    y = np.radians(np.asarray(lat) - lat0) * R_TERRA
    return x, y


def aproximacao_segmento(x1, y1, x2, y2):
    """Ponto do segmento (x1,y1)-(x2,y2) mais próximo da origem.
    Retorna (fração t em [0,1], distância mínima em metros). Vetorizado."""
    dx, dy = x2 - x1, y2 - y1
    comp2 = dx * dx + dy * dy
    with np.errstate(invalid="ignore", divide="ignore"):
        t = np.where(comp2 > 0, -(x1 * dx + y1 * dy) / comp2, 0.0)
    t = np.clip(t, 0.0, 1.0)
    px, py = x1 + t * dx, y1 + t * dy
    return t, np.hypot(px, py)
