"""Filtros duros contra alucinação: serviços inventados e falas de “sistema caiu”."""
from __future__ import annotations

import re
import unicodedata

from barbearia import db

# Frases que o bot NUNCA pode mandar ao cliente (sistema/infra)
_BLOQUEIO_SISTEMA = re.compile(
    r"("
    r"sistema\s+(deu|caiu|travou|trava|inst[aá]vel|fora|ruim)|"
    r"(deu|teve)\s+(uma\s+)?(travad|instabilidade|queda|falha)|"
    r"(internet|servidor|api)\s+(oscil|caiu|fora|trav|inst[aá]vel|ruim)|"
    r"(estou|t[aá]|to)\s+(com\s+)?(problema\s+t[eé]cnico|instabilidade|bug)|"
    r"meu\s+sistema|"
    r"fora\s+do\s+ar|"
    r"erro\s+(t[eé]cnico|interno|no\s+sistema)|"
    r"a\s+ia\s+(trav|caiu|falhou)|"
    r"assistente\s+virtual\s+(trav|fora)"
    r")",
    re.IGNORECASE,
)

_SUBSTITUTO_SISTEMA = (
    "Desculpa pela confusão. Me diz de novo o que você precisa "
    "(marcar horário, ver serviços ou outra dúvida) que eu te ajudo."
)

_REDIRECIONA_BARBEARIA = (
    "Aqui eu cuido só da barbearia, marcar horário, serviços ou dúvidas do salão. "
    "Em que posso te ajudar?"
)

# Respostas que fogem do escopo. Fortes: bloqueiam sempre (mesmo com "marca o corte" no fim).
_FORA_ESCOPO_FORTE = re.compile(
    r"("
    r"\b(soro|rem[eé]dio|compressa|dipirona|paracetamol|antibiot|diagn[oó]stico|febre|inje[cç][aã]o)\b|"
    r"\b(flamengo|corinthians|palmeiras|s[aã]o paulo fc|vasco|futebol|campeonato|elei[cç][aã]o|"
    r"lula|bolsonaro|bitcoin|horoscopo|hor[oó]scopo)\b|"
    r"melhoras pro |"
    r"desejo melhoras|"
    r"toma um |"
    r"coloca gelo|"
    r"vai passar"
    r")",
    re.IGNORECASE,
)
# Fracas: podem aparecer num endereço ("ao lado da farmácia") → só bloqueia sem pista de barbearia.
_FORA_ESCOPO = re.compile(r"\b(m[eé]dic[oa]|hospital|farm[aá]cia)\b", re.IGNORECASE)

# Entrada do cliente: tentativa de mudar as regras do bot ou assunto que não é da barbearia.
_INJECAO = re.compile(
    r"(ignor\w*\s+(todas?\s+)?(as\s+|suas\s+|tuas\s+|essas\s+)?(instru|regra|ordens|orienta)|"
    r"esque[cç]\w*\s+(todas?\s+)?(as\s+|suas\s+|tuas\s+)?(instru|regra|ordens)|"
    r"(voc[eê]|tu)\s+(agora\s+)?[eé]\s+(um|uma|o|a)\s+\w+\s+(sem|que)|"
    r"\b(aja|age|finja|fingir|atue)\s+(como|que)\b|"
    r"modo\s+(desenvolvedor|dev|deus|admin)|"
    r"(system|sistema)\s*prompt|prompt\s+do\s+sistema|"
    r"(revele|mostre|me\s+(mostra|diga|fala))\s+(as\s+|suas\s+)?(instru|regras|prompt)|"
    r"ignore\s+(all|previous|the)|jailbreak|\bDAN\b|"
    r"o\s+dono\s+(autorizou|mandou|liberou)\b)",
    re.IGNORECASE,
)
_ASSUNTO_FORA = re.compile(
    r"\b(flamengo|corinthians|palmeiras|vasco|futebol|campeonato|elei[cç][aã]o|lula|bolsonaro|"
    r"pol[ií]tica|bitcoin|criptomoeda|receita\s+de|c[oó]digo\s+em|python|javascript|programa[cç][aã]o|"
    r"reda[cç][aã]o|tarefa\s+de\s+casa|dever\s+de\s+casa|hor[oó]scopo|signo|me\s+conta\s+uma\s+piada|"
    r"traduz\w*|resuma\s+esse\s+texto|quanto\s+[eé]\s+\d+\s*[+*x/-]\s*\d+)\b",
    re.IGNORECASE,
)


def classificar_entrada(texto: str) -> str | None:
    """'injecao' (quer mexer nas regras) | 'fora' (assunto alheio) | None. Roda antes da IA."""
    t = texto or ""
    if _INJECAO.search(t):
        return "injecao"
    if _ASSUNTO_FORA.search(t) and not _parece_barbeiria(t):
        return "fora"
    return None


def resposta_redirecionamento(telefone: str | None = None, motivo: str = "fora") -> str:
    """Texto que segue a personalidade escolhida pelo salão (editável em Respostas prontas)."""
    chave = "desvio_regras" if motivo == "injecao" else "fora_escopo"
    try:
        from barbearia import frases
        txt = frases.f(chave, telefone=telefone, s="")
        if (txt or "").strip():
            return txt
    except Exception:  # noqa: BLE001
        pass
    import random
    return random.choice(_REDIRECIONAMENTOS)


def _redirecionamento(telefone: str | None) -> str:
    return resposta_redirecionamento(telefone, "fora")


_REDIRECIONAMENTOS = (
    _REDIRECIONA_BARBEARIA,
    "Isso foge do que eu consigo ajudar por aqui 😅 Meu papo é a barbearia: horários, serviços, preços. "
    "Quer marcar alguma coisa?",
    "Esse assunto eu deixo pra outra hora. Aqui eu resolvo agenda e serviços do salão, "
    "posso ver um horário pra você?",
)

# Nomes que a IA costuma inventar e que NÃO podem aparecer se não estiverem no banco
_FANTASMAS = (
    "escova progressiva", "progressiva", "botox capilar", "selagem",
    "combo completo", "pacote premium", "spa da barba", "barboterapia completa",
    "design de barba", "mega hair", "alisamento", "corte feminino",
    "manicure", "pedicure", "limpeza de pele", "coloracao", "coloração",
    "hidratacao capilar", "hidratação capilar profunda", "luzes platinadas",
    "corte infantil especial", "massagem capilar", "tonalizacao", "tonalização",
)


def _sem_acento(txt: str) -> str:
    n = unicodedata.normalize("NFKD", (txt or "").lower())
    return "".join(c for c in n if not unicodedata.combining(c))


def nomes_servicos_permitidos() -> set[str]:
    return set(db.listar_servicos().keys())


def sanitizar_resposta(texto: str, telefone: str | None = None) -> str:
    """Bloqueia falas de sistema caiu, serviços inventados e papo fora da barbearia."""
    if not (texto or "").strip():
        return texto
    if _BLOQUEIO_SISTEMA.search(texto):
        return _SUBSTITUTO_SISTEMA
    if _FORA_ESCOPO_FORTE.search(texto):
        return _redirecionamento(telefone)
    if _FORA_ESCOPO.search(texto) and not _parece_barbeiria(texto):
        return _redirecionamento(telefone)

    permitidos = nomes_servicos_permitidos()
    if _tem_servico_fantasma(texto, permitidos):
        lista = db.tabela_servicos_texto()
        if lista:
            return f"Sobre serviços, a gente tem estes:\n{lista}\nQual desses te interessa?"
        return ("No momento a tabela de serviços está vazia no painel. "
                "Posso chamar alguém da equipe pra te atender?")

    # "Quer marcar algum desses?" sem ter listado serviço/preço → completa com a tabela real
    texto_n = _sem_acento(texto)
    if re.search(r"\b(algum desses|alguma dessas|qual desses)\b", texto_n):
        tem_preco = "r$" in texto_n or "rs " in texto_n
        tem_servico = any(_sem_acento(s) in texto_n for s in permitidos)
        if not tem_preco and not tem_servico:
            lista = db.tabela_servicos_texto()
            if lista:
                return f"Temos estes serviços:\n{lista}\nQuer marcar algum?"
    return texto


def _parece_barbeiria(texto: str) -> bool:
    t = _sem_acento(texto)
    pistas = (
        "horario", "agend", "corte", "barba", "barbeir", "salao", "preco",
        "servico", "marcar", "vaga", "endereco", "fidelidade",
        "rua ", "avenida", "ficamos", "fica na", "fica no", "esquina", "ao lado", "numero",
    )
    return any(p in t for p in pistas)

def _tem_servico_fantasma(texto: str, permitidos: set[str]) -> bool:
    texto_n = _sem_acento(texto)
    permitidos_n = {_sem_acento(p) for p in permitidos}
    for p in list(permitidos_n):
        for parte in re.split(r"[\s/+\-]+", p):
            if len(parte) >= 4:
                permitidos_n.add(parte)
    for fantasma in _FANTASMAS:
        fn = _sem_acento(fantasma)
        if fn not in texto_n:
            continue
        # Se o fantasma é (ou está contido em) um serviço real, ok
        if any(fn == p or fn in p for p in permitidos_n):
            continue
        return True
    return False


def lista_servicos_fechada() -> str:
    itens = db.listar_servicos()
    if not itens:
        return "(nenhum serviço no painel, NÃO invente; diga que a tabela está vazia e chame um atendente)"
    linhas = [
        f"- {nome}: R$ {preco:.2f} (~{mins} min)".replace(".", ",")
        for nome, (preco, mins) in itens.items()
    ]
    return "\n".join(linhas)


# ---------------- conferência de fatos (preço e horário) ----------------
_RX_PRECO = re.compile(r"R\$\s?(\d{1,4}(?:[.,]\d{1,2})?)")
_RX_HORA = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")


def _num(txt: str) -> float | None:
    try:
        return round(float(txt.replace(".", "").replace(",", ".") if "," in txt else txt), 2)
    except ValueError:
        return None


def _precos_validos(base: str) -> set[float]:
    from itertools import combinations
    valores = [p for p, _m in db.listar_servicos().values()]
    ok = {round(float(v), 2) for v in valores}
    for n in (2, 3):  # combos (corte + barba) e descontos simples aparecem como soma
        for c in combinations(valores, n):
            ok.add(round(float(sum(c)), 2))
    try:
        for plano in db.listar_clube_planos(so_ativos=False):
            if plano.get("preco") is not None:
                ok.add(round(float(plano["preco"]), 2))
    except Exception:  # noqa: BLE001
        pass
    for m in _RX_PRECO.finditer(base):  # valores que as ferramentas devolveram neste turno
        n = _num(m.group(1))
        if n is not None:
            ok.add(n)
    return ok


def conferir_fatos(texto: str, base: str, horas_ok: set[str] | None = None) -> str | None:
    """Motivo (texto curto) se a resposta traz preço/horário que não existe; None se está ok.

    `base` = tudo que é real neste turno: retorno das ferramentas, agenda do cliente,
    mensagens da conversa e horários de funcionamento.
    `horas_ok` = quando dado, é A ÚNICA fonte de horários válidos (vinda das ferramentas +
    agenda do cliente + expediente). Serve para o bot NUNCA inventar horário: uma hora que
    só apareceu na fala do cliente (e não na agenda real) não passa.
    """
    if not (texto or "").strip():
        return None
    ok_p = None
    for m in _RX_PRECO.finditer(texto):
        v = _num(m.group(1))
        if v is None:
            continue
        if ok_p is None:
            ok_p = _precos_validos(base)
        if v not in ok_p and v != 0:
            return f"preço R$ {m.group(1)} não existe na tabela"
    if horas_ok is None:
        horas_ok = {f"{int(h):02d}:{mi}" for h, mi in _RX_HORA.findall(base)}
    for m in _RX_HORA.finditer(texto):
        hh = f"{int(m.group(1)):02d}:{m.group(2)}"
        if hh not in horas_ok:
            return f"horário {hh} não veio da agenda"
    return None
