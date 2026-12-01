"""Deixa a resposta com cara de gente: quebra em balões e calcula tempo de 'digitando...'."""
from __future__ import annotations

import random
import re

MAX_BALOES = 3

# Frases típicas de IA / call center no começo do balão
_ROBOTISMO = [
    (re.compile(r"^\s*claro[!.,]?\s*", re.I), ""),
    (re.compile(r"^\s*com certeza[!.,]?\s*", re.I), ""),
    (re.compile(r"^\s*perfeito[!.,]?\s*", re.I), "Beleza. "),
    (re.compile(r"^\s*ótima escolha[!.,]?\s*", re.I), "Fechado. "),
    (re.compile(r"^\s*excelente[!.,]?\s*", re.I), ""),
    (re.compile(r"^\s*fico (muito )?feliz em ajudar[!.,]?\s*", re.I), ""),
    (re.compile(r"^\s*estou à disposição[!.,]?\s*", re.I), ""),
    (re.compile(r"^\s*como posso (te |lhe )?ajudar( hoje)?[?.!]?\s*", re.I), ""),
    (re.compile(r"\bassistente virtual\b", re.I), "atendimento"),
    (re.compile(r"\binteligência artificial\b", re.I), "atendimento"),
]


def limpar(texto: str) -> str:
    texto = re.sub(r"\*\*(.+?)\*\*", r"\1", texto)      # tira negrito de markdown
    texto = re.sub(r"(?m)^\s*#+\s*", "", texto)          # tira títulos
    texto = re.sub(r"(?m)^\s*[-*]\s+", "• ", texto)      # listas viram bolinhas
    return texto.strip()


def suavizar_tom(texto: str) -> str:
    """Tira abertura robótica e deixa o balão mais de zap."""
    t = (texto or "").strip()
    if not t:
        return t
    for padrao, sub in _ROBOTISMO:
        t = padrao.sub(sub, t)
    t = re.sub(r"[ \t]{2,}", " ", t).strip()
    if t and t[0].islower():
        t = t[0].upper() + t[1:]
    return t


def em_baloes(texto: str) -> list[str]:
    limpo = suavizar_tom(limpar(texto or ""))
    partes = [p.strip() for p in re.split(r"\n\s*\n", limpo) if p.strip()]
    # Se veio um textão num bloco só, tenta quebrar por frase
    if len(partes) == 1 and len(partes[0]) > 320:
        frases = [f.strip() for f in re.split(r"(?<=[.!?…])\s+", partes[0]) if f.strip()]
        if len(frases) >= 2:
            partes = _agrupar_frases(frases, max_chars=280)
    if len(partes) > MAX_BALOES:  # junta o excesso no último balão
        partes = partes[: MAX_BALOES - 1] + ["\n".join(partes[MAX_BALOES - 1 :])]
    return [suavizar_tom(p) for p in partes if p]


def _agrupar_frases(frases: list[str], max_chars: int = 280) -> list[str]:
    out: list[str] = []
    atual = ""
    for fr in frases:
        candidato = f"{atual} {fr}".strip() if atual else fr
        if len(candidato) <= max_chars:
            atual = candidato
        else:
            if atual:
                out.append(atual)
            atual = fr
    if atual:
        out.append(atual)
    return out


def tempo_digitando(balao: str) -> float:
    """Segundos de 'digitando...' proporcionais ao tamanho (como alguém digitando no celular)."""
    return round(min(6.0, 0.8 + len(balao) / 28) * random.uniform(0.85, 1.15), 1)


# Fallback se a IA falhar — NUNCA falar de sistema/internet/travamento
SEM_IA = [
    "Desculpa, não peguei direito. Pode mandar de novo, por favor?",
    "Poxa, me perde. Repete o que você precisa que eu te ajudo agora?",
    "Não entendi bem aqui. Me fala de novo: quer marcar horário ou ver os serviços?",
    "Opa, pode repetir? Assim eu te ajudo certinho — marcar, preço ou outra dúvida.",
]
