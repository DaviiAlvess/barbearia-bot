"""Autonomia do dono: flags Automático/Manual e textos configuráveis.

Tudo vive em `configuracoes` (JSON por chave) + tabelas auxiliares.
Padrões seguros: IA ligada, lembrete automático, clube OFF.
"""
from __future__ import annotations

import json
from copy import deepcopy
from typing import Any

import config
from barbearia import db

# ---------- defaults ----------
_IA = {
    "modo": "automatico",  # automatico | manual (pausa IA no WhatsApp)
    "conhecimento": "",
    "tom": "simpático, firme, leve — resolve sem enrolação",
    "instrucoes_extras": "",
    "confirmacao": "automatica",  # automatica | manual (pendente no painel)
    "pausa_ao_responder_min": 30,  # IA pausa o número se o dono responder no zap
    "horarios": {},  # {"0": null|"09:00-19:00", ...} vazio = usa config.py
}

_LEMBRETE = {
    "modo": "automatico",  # automatico | manual
    "antecedencia_min": 120,
    "modelo": (
        "Fala {nome}! Lembrete: {servico} com {barbeiro} "
        "{dia_semana} {data} às {hora}. Te espero ✂️"
    ),
    "incluir_endereco": True,
    "maps_url": "",
}

_FILA = {
    "modelo_proximo": (
        "Fala {nome}, liberei aqui mais cedo! Se quiser já pode encostar "
        "pro seu {servico} com {barbeiro}."
    ),
    "modelo_atraso": (
        "Fala {nome}, deu uma enrolada aqui. Seu horário com {barbeiro} "
        "deve rodar uns {atraso_min} min. Qualquer coisa te aviso."
    ),
}

_RETENCAO = {
    "modo": "manual",  # automatico | manual | off
    "dias_sem_corte": 20,
    "modelo": (
        "Fala {nome}! Faz um tempinho que você não aparece na {salao}. "
        "Quer que eu veja um horário pra você?"
    ),
}

_POS = {
    "modo": "automatico",  # automatico | manual | off
    "minutos_apos": 30,
    "modelo": (
        "Valeu pela preferência, {nome}! De 1 a 5, que nota você dá pro atendimento? "
        "Se quiser, avalia também no Google: {link_google}"
    ),
    "link_google": "",
}

_FALTA = {
    "exigir_confirmacao_apos": 2,
    "modelo": (
        "Fala {nome}, sentimos sua falta no horário de hoje. "
        "Aconteceu algo? Se quiser, a gente remarca por aqui."
    ),
}

_CLUBE = {
    "ativo": False,
    "cobranca_modo": "manual",  # automatico | manual
    "dias_antes_cobranca": 2,
    "modelo_cobranca": (
        "Fala {nome}! Mensalidade do {plano} ({valor}). "
        "Pix: {pix}. Qualquer dúvida é só chamar."
    ),
    "pix": "",
}


def _load(chave: str, padrao: dict[str, Any]) -> dict[str, Any]:
    bruto = db.obter_config(chave)
    base = deepcopy(padrao)
    if not bruto:
        return base
    try:
        data = json.loads(bruto)
    except json.JSONDecodeError:
        return base
    if not isinstance(data, dict):
        return base
    base.update({k: data[k] for k in base if k in data})
    return base


def _save(chave: str, dados: dict[str, Any]) -> None:
    db.salvar_config(chave, json.dumps(dados, ensure_ascii=False))


def ia() -> dict[str, Any]:
    return _load("autonomia_ia", _IA)


def salvar_ia(dados: dict[str, Any]) -> dict[str, Any]:
    atual = ia()
    for k in _IA:
        if k in dados:
            atual[k] = dados[k]
    if atual.get("modo") not in ("automatico", "manual"):
        atual["modo"] = "automatico"
    if atual.get("confirmacao") not in ("automatica", "manual"):
        atual["confirmacao"] = "automatica"
    try:
        atual["pausa_ao_responder_min"] = max(0, min(int(atual.get("pausa_ao_responder_min") or 0), 240))
    except (TypeError, ValueError):
        atual["pausa_ao_responder_min"] = 30
    _save("autonomia_ia", atual)
    return atual


def lembrete() -> dict[str, Any]:
    return _load("autonomia_lembrete", _LEMBRETE)


def salvar_lembrete(dados: dict[str, Any]) -> dict[str, Any]:
    atual = lembrete()
    for k in _LEMBRETE:
        if k in dados:
            atual[k] = dados[k]
    if atual.get("modo") not in ("automatico", "manual"):
        atual["modo"] = "automatico"
    try:
        atual["antecedencia_min"] = max(5, min(int(atual.get("antecedencia_min") or 120), 24 * 60))
    except (TypeError, ValueError):
        atual["antecedencia_min"] = 120
    atual["incluir_endereco"] = bool(atual.get("incluir_endereco"))
    _save("autonomia_lembrete", atual)
    return atual


def fila() -> dict[str, Any]:
    return _load("autonomia_fila", _FILA)


def salvar_fila(dados: dict[str, Any]) -> dict[str, Any]:
    atual = fila()
    for k in _FILA:
        if k in dados:
            atual[k] = dados[k]
    _save("autonomia_fila", atual)
    return atual


def retencao() -> dict[str, Any]:
    return _load("autonomia_retencao", _RETENCAO)


def salvar_retencao(dados: dict[str, Any]) -> dict[str, Any]:
    atual = retencao()
    for k in _RETENCAO:
        if k in dados:
            atual[k] = dados[k]
    if atual.get("modo") not in ("automatico", "manual", "off"):
        atual["modo"] = "manual"
    try:
        atual["dias_sem_corte"] = max(7, min(int(atual.get("dias_sem_corte") or 20), 180))
    except (TypeError, ValueError):
        atual["dias_sem_corte"] = 20
    _save("autonomia_retencao", atual)
    return atual


def pos() -> dict[str, Any]:
    return _load("autonomia_pos", _POS)


def salvar_pos(dados: dict[str, Any]) -> dict[str, Any]:
    atual = pos()
    for k in _POS:
        if k in dados:
            atual[k] = dados[k]
    if atual.get("modo") not in ("automatico", "manual", "off"):
        atual["modo"] = "automatico"
    try:
        atual["minutos_apos"] = max(5, min(int(atual.get("minutos_apos") or 30), 24 * 60))
    except (TypeError, ValueError):
        atual["minutos_apos"] = 30
    _save("autonomia_pos", atual)
    return atual


def falta() -> dict[str, Any]:
    return _load("autonomia_falta", _FALTA)


def salvar_falta(dados: dict[str, Any]) -> dict[str, Any]:
    atual = falta()
    for k in _FALTA:
        if k in dados:
            atual[k] = dados[k]
    try:
        atual["exigir_confirmacao_apos"] = max(0, min(int(atual.get("exigir_confirmacao_apos") or 0), 20))
    except (TypeError, ValueError):
        atual["exigir_confirmacao_apos"] = 2
    _save("autonomia_falta", atual)
    return atual


def clube() -> dict[str, Any]:
    return _load("autonomia_clube", _CLUBE)


def salvar_clube(dados: dict[str, Any]) -> dict[str, Any]:
    atual = clube()
    for k in _CLUBE:
        if k in dados:
            atual[k] = dados[k]
    atual["ativo"] = bool(atual.get("ativo"))
    if atual.get("cobranca_modo") not in ("automatico", "manual"):
        atual["cobranca_modo"] = "manual"
    try:
        atual["dias_antes_cobranca"] = max(0, min(int(atual.get("dias_antes_cobranca") or 0), 14))
    except (TypeError, ValueError):
        atual["dias_antes_cobranca"] = 2
    _save("autonomia_clube", atual)
    return atual


def ia_automatica() -> bool:
    return ia().get("modo") == "automatico"


def confirmacao_automatica() -> bool:
    return ia().get("confirmacao") != "manual"


def render_modelo(modelo: str, **campos: Any) -> str:
    txt = modelo or ""
    dados = {
        "nome": "cliente",
        "salao": db.nome_salao(),
        "endereco": db.endereco() or "",
        "servico": "",
        "barbeiro": "",
        "hora": "",
        "data": "",
        "dia_semana": "",
        "atraso_min": "15",
        "link_google": "",
        "plano": "",
        "valor": "",
        "pix": "",
    }
    dados.update({k: ("" if v is None else str(v)) for k, v in campos.items()})
    try:
        return txt.format(**dados)
    except (KeyError, ValueError):
        return txt


def horarios_funcionamento() -> dict[int, tuple[str, str] | None]:
    """Horários efetivos: override do painel ou config.py."""
    custom = ia().get("horarios") or {}
    saida: dict[int, tuple[str, str] | None] = {}
    for i in range(7):
        if str(i) in custom:
            v = custom[str(i)]
            if not v or v in ("fechado", "null", "None"):
                saida[i] = None
            elif isinstance(v, str) and "-" in v:
                a, b = v.split("-", 1)
                saida[i] = (a.strip(), b.strip())
            else:
                saida[i] = config.HORARIO_FUNCIONAMENTO.get(i)
        else:
            saida[i] = config.HORARIO_FUNCIONAMENTO.get(i)
    return saida
