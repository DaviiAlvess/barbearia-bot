"""Consulta de CEP (ViaCEP) para preencher endereço do salão."""
from __future__ import annotations

import re
from typing import Any

import requests

VIA_CEP = "https://viacep.com.br/ws/{cep}/json/"
BRASIL_API = "https://brasilapi.com.br/api/cep/v1/{cep}"
_HEADERS = {"User-Agent": "barbearia-bot/1.0 (+painel-endereco)", "Accept": "application/json"}


def normalizar_cep(cep: str) -> str:
    digitos = re.sub(r"\D", "", cep or "")
    return digitos[:8]


def formatar_cep(cep: str) -> str:
    d = normalizar_cep(cep)
    if len(d) != 8:
        return d
    return f"{d[:5]}-{d[5:]}"


def montar_endereco(
    *,
    logradouro: str = "",
    numero: str = "",
    complemento: str = "",
    bairro: str = "",
    cidade: str = "",
    uf: str = "",
) -> str:
    """Monta a linha única usada pelo bot / lembretes."""
    rua = (logradouro or "").strip()
    num = (numero or "").strip()
    comp = (complemento or "").strip()
    bai = (bairro or "").strip()
    cid = (cidade or "").strip()
    estado = (uf or "").strip().upper()

    esquerda = rua
    if num:
        esquerda = f"{esquerda}, {num}" if esquerda else num
    if comp:
        esquerda = f"{esquerda} ({comp})" if esquerda else comp

    direita_parts = [p for p in (bai, f"{cid}/{estado}" if cid and estado else (cid or estado)) if p]
    direita = " - ".join(direita_parts) if direita_parts else ""

    if esquerda and direita:
        return f"{esquerda} - {direita}"[:200]
    return (esquerda or direita)[:200]


def _ok_resultado(digitos: str, logradouro: str, bairro: str, cidade: str, uf: str) -> dict[str, Any]:
    return {
        "ok": True,
        "cep": formatar_cep(digitos),
        "logradouro": logradouro,
        "bairro": bairro,
        "cidade": cidade,
        "uf": uf,
        "endereco_base": montar_endereco(
            logradouro=logradouro, bairro=bairro, cidade=cidade, uf=uf,
        ),
    }


def _via_cep(digitos: str) -> dict[str, Any] | None:
    r = requests.get(VIA_CEP.format(cep=digitos), timeout=8, headers=_HEADERS)
    r.raise_for_status()
    dados = r.json()
    if not isinstance(dados, dict):
        return None
    # ViaCEP devolve erro: true ou "true" quando não acha
    if dados.get("erro") in (True, "true", "True", 1, "1"):
        return None
    return _ok_resultado(
        digitos,
        (dados.get("logradouro") or "").strip(),
        (dados.get("bairro") or "").strip(),
        (dados.get("localidade") or "").strip(),
        (dados.get("uf") or "").strip().upper(),
    )


def _brasil_api(digitos: str) -> dict[str, Any] | None:
    r = requests.get(BRASIL_API.format(cep=digitos), timeout=8, headers=_HEADERS)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    dados = r.json()
    if not isinstance(dados, dict):
        return None
    return _ok_resultado(
        digitos,
        (dados.get("street") or "").strip(),
        (dados.get("neighborhood") or "").strip(),
        (dados.get("city") or "").strip(),
        (dados.get("state") or "").strip().upper(),
    )


def buscar_cep(cep: str) -> dict[str, Any]:
    """Consulta CEP (ViaCEP, com fallback BrasilAPI)."""
    digitos = normalizar_cep(cep)
    if len(digitos) != 8:
        return {"ok": False, "erro": "CEP precisa ter 8 dígitos."}
    ultimo_erro = "CEP não encontrado."
    for provedor in (_via_cep, _brasil_api):
        try:
            achou = provedor(digitos)
            if achou:
                return achou
        except (requests.RequestException, ValueError, TypeError):
            ultimo_erro = "Não consegui consultar o CEP agora. Tente de novo."
            continue
    return {"ok": False, "erro": ultimo_erro}
