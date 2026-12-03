"""Consulta de CEP (ViaCEP) para preencher endereço do salão."""
from __future__ import annotations

import re
from typing import Any

import requests

VIA_CEP = "https://viacep.com.br/ws/{cep}/json/"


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


def buscar_cep(cep: str) -> dict[str, Any]:
    """Consulta ViaCEP. Devolve campos prontos ou erro amigável."""
    digitos = normalizar_cep(cep)
    if len(digitos) != 8:
        return {"ok": False, "erro": "CEP precisa ter 8 dígitos."}
    try:
        r = requests.get(VIA_CEP.format(cep=digitos), timeout=8)
        r.raise_for_status()
        dados = r.json()
    except (requests.RequestException, ValueError):
        return {"ok": False, "erro": "Não consegui consultar o CEP agora. Tente de novo."}
    if not isinstance(dados, dict) or dados.get("erro"):
        return {"ok": False, "erro": "CEP não encontrado."}
    logradouro = (dados.get("logradouro") or "").strip()
    bairro = (dados.get("bairro") or "").strip()
    cidade = (dados.get("localidade") or "").strip()
    uf = (dados.get("uf") or "").strip().upper()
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
