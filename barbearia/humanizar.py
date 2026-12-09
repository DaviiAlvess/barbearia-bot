"""Deixa a resposta com cara de gente: quebra em balões e calcula tempo de 'digitando...'."""
from __future__ import annotations

import random
import re

MAX_BALOES = 3

# Frases típicas de IA / call center
_ROBOTISMO = [
    (re.compile(r"^\s*claro[!.,]?\s*", re.I), ""),
    (re.compile(r"^\s*com certeza[!.,]?\s*", re.I), ""),
    (re.compile(r"^\s*perfeito[!.,]?\s*", re.I), "{ok} "),
    (re.compile(r"^\s*ótima escolha[!.,]?\s*", re.I), "{fechado} "),
    (re.compile(r"^\s*excelente[!.,]?\s*", re.I), ""),
    (re.compile(r"^\s*será um prazer[!.,]?\s*", re.I), ""),
    (re.compile(r"^\s*fico (muito )?feliz em ajudar[!.,]?\s*", re.I), ""),
    (re.compile(r"^\s*estou à disposição[!.,]?\s*", re.I), ""),
    (re.compile(r"^\s*como posso (te |lhe )?ajudar( hoje)?[?.!]?\s*", re.I), ""),
    (re.compile(r"^\s*em que posso (te |lhe )?ajudar( hoje)?[?.!]?\s*", re.I), ""),
    (re.compile(r"\bassistente virtual\b", re.I), "atendimento"),
    (re.compile(r"\binteligência artificial\b", re.I), "atendimento"),
    (re.compile(r"\bcomo um modelo de linguagem\b", re.I), ""),
    (re.compile(r"\bqualquer outra d[uú]vida[, ]*(é s[oó] (pedir|chamar))?[!.]?\s*", re.I), ""),
    (re.compile(r"\bfico no aguardo[!.]?\s*", re.I), ""),
]


def limpar(texto: str) -> str:
    texto = re.sub(r"\*\*(.+?)\*\*", r"\1", texto)      # tira negrito de markdown
    texto = re.sub(r"(?m)^\s*#+\s*", "", texto)          # tira títulos
    texto = re.sub(r"(?m)^\s*[-*]\s+", "", texto)        # tira marcador de lista (cara de IA)
    texto = re.sub(r"(?m)^\s*\d+[\)\.]\s+", "", texto)   # menu numerado residual
    return humanizar_marcas(texto).strip()


def humanizar_marcas(texto: str) -> str:
    """Tira as marcas que denunciam IA: travessão e ênfase com _ — sem quebrar hora, telefone ou preço.

    Hífen colado em número/palavra (09:00-19:00, 99999-0000, bem-vindo) é preservado; só o hífen
    'solto' entre espaços e o travessão (—, –) viram vírgula.
    """
    t = texto or ""
    t = re.sub(r"\s*[—–]\s*", ", ", t)                   # travessão de IA → vírgula
    t = re.sub(r" +- +", ", ", t)                         # " - " usado como travessão → vírgula
    t = re.sub(r"(?<![0-9A-Za-zÀ-ÿ])_([^_\n]+)_(?![0-9A-Za-zÀ-ÿ])", r"\1", t)  # _ênfase_ → ênfase
    t = t.replace("_", " ")                               # underscore solto vira espaço
    t = re.sub(r"(?m)^[ \t]*,[ \t]*", "", t)             # vírgula sobrando no começo da linha
    t = re.sub(r"[ \t]{2,}", " ", t)
    return t


def suavizar_tom(texto: str) -> str:
    """Tira abertura/frases robóticas e deixa o balão mais de zap."""
    t = (texto or "").strip()
    if not t:
        return t
    # A palavra que entra no lugar segue a personalidade ("Beleza." não cabe no VIP)
    formal = False
    try:
        from barbearia import frases
        formal = frases.config_estilo()["formalidade"] == "respeitoso"
    except Exception:  # noqa: BLE001
        pass
    troca = {"{ok}": "Certo." if formal else "Beleza.",
             "{fechado}": "Combinado." if formal else "Fechado."}
    for padrao, sub in _ROBOTISMO:
        t = padrao.sub(troca.get(sub.strip(), sub), t)
    t = re.sub(r"[ \t]{2,}", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    if t and t[0].islower():
        t = t[0].upper() + t[1:]
    return t


def respeitar_estilo(texto: str) -> str:
    """Garantia no servidor: emoji desligado em Automações não passa (o 📍 do endereço fica)."""
    try:
        from barbearia import frases
        if frases.config_estilo()["emoji"]:
            return texto
        return frases.tirar_emoji(texto)
    except Exception:  # noqa: BLE001
        return texto


def em_baloes(texto: str) -> list[str]:
    limpo = suavizar_tom(limpar(texto or ""))
    if not limpo:
        return []
    # Confirmação + endereço → dois balões (mais humano no zap)
    if "📍" in limpo and "\n\n" not in limpo:
        partes_pin = [p.strip() for p in limpo.split("📍", 1)]
        if len(partes_pin) == 2 and partes_pin[0] and partes_pin[1]:
            limpo = f"{partes_pin[0]}\n\n📍 {partes_pin[1].lstrip()}"
    partes = [p.strip() for p in re.split(r"\n\s*\n", limpo) if p.strip()]
    # Textão num bloco só → quebra por frase
    if len(partes) == 1 and len(partes[0]) > 220:
        frases = [f.strip() for f in re.split(r"(?<=[.!?…])\s+", partes[0]) if f.strip()]
        if len(frases) >= 2:
            partes = _agrupar_frases(frases, max_chars=200)
    if len(partes) > MAX_BALOES:
        partes = partes[: MAX_BALOES - 1] + ["\n".join(partes[MAX_BALOES - 1 :])]
    return [suavizar_tom(p) for p in partes if p]


def _agrupar_frases(frases: list[str], max_chars: int = 200) -> list[str]:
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
    """Segundos de 'digitando...' proporcionais ao tamanho (curto — prioriza velocidade)."""
    return round(min(3.2, 0.35 + len(balao) / 55) * random.uniform(0.85, 1.1), 1)


# Fallback se a IA falhar — NUNCA falar de sistema/internet/travamento
SEM_IA = [
    "Desculpa, não peguei direito. Pode mandar de novo, por favor?",
    "Foi mal, me perdi aqui. Repete o que você precisa que eu te ajudo agora?",
    "Não entendi bem aqui. Me fala de novo: quer marcar horário ou ver os serviços?",
    "Opa, pode repetir? Assim eu te ajudo certinho — marcar, preço ou outra dúvida.",
]
