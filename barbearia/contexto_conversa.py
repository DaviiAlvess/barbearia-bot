"""Dicas determinísticas por turno — elevam o atendimento sem depender só do prompt."""
from __future__ import annotations

import re
import unicodedata

from barbearia import db


def _sem_acento(txt: str) -> str:
    n = unicodedata.normalize("NFKD", (txt or "").lower())
    return "".join(c for c in n if not unicodedata.combining(c))


def _textos_hist(hist: list[dict]) -> list[str]:
    out: list[str] = []
    for h in hist or []:
        for p in h.get("parts") or []:
            if "text" in p and p["text"]:
                out.append(str(p["text"]))
    return out


def _ultima_pergunta_bot(hist: list[dict]) -> str | None:
    for h in reversed(hist or []):
        if h.get("role") != "model":
            continue
        for p in reversed(h.get("parts") or []):
            t = (p.get("text") or "").strip()
            if t:
                return t
    return None


def _achar_servico(texto_n: str) -> str | None:
    nomes = list(db.listar_servicos().keys())
    # prioriza nomes mais longos (Corte + Barba antes de Corte)
    for nome in sorted(nomes, key=len, reverse=True):
        n = _sem_acento(nome)
        if n and n in texto_n:
            return nome
        # atalhos comuns
        if nome.lower() == "corte + barba" and (
            "corte e barba" in texto_n or "corte+barba" in texto_n or "cabelo e barba" in texto_n
        ):
            return nome
    if re.search(r"\b(cortar|corte|cabelo|degrade|degrad[eê])\b", texto_n):
        for nome in nomes:
            if _sem_acento(nome) == "corte":
                return nome
    if re.search(r"\bbarba\b", texto_n):
        for nome in nomes:
            if _sem_acento(nome) == "barba":
                return nome
    return None


def _achar_barbeiro(texto_n: str) -> str | None:
    for nome in db.listar_barbeiros():
        n = _sem_acento(nome)
        if n and re.search(rf"\b{re.escape(n)}\b", texto_n):
            return nome
    return None


def _achar_quando(texto: str) -> str | None:
    t = texto.lower()
    padroes = [
        r"\bhoje\b", r"\bamanh[aã]\b", r"\bdepois de amanh[aã]\b",
        r"\bsegunda\b", r"\bter[cç]a\b", r"\bquarta\b", r"\bquinta\b",
        r"\bsexta\b", r"\bs[aá]bado\b", r"\bdomingo\b",
        r"\bsemana que vem\b", r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b",
    ]
    for p in padroes:
        m = re.search(p, t, re.I)
        if m:
            return m.group(0)
    return None


def _achar_hora(texto: str) -> str | None:
    t = (texto or "").strip().lower()
    m = re.search(r"\b([01]?\d|2[0-3])\s*[h:]\s*([0-5]\d)?\b", t)
    if m:
        hh = int(m.group(1))
        mm = int(m.group(2) or 0)
        return f"{hh:02d}:{mm:02d}"
    m = re.fullmatch(r"([01]?\d|2[0-3])", t)
    if m:
        return f"{int(m.group(1)):02d}:00"
    m = re.search(r"\b([01]?\d|2[0-3])\s*hrs?\b", t)
    if m:
        return f"{int(m.group(1)):02d}:00"
    return None


def _intencao(texto_n: str) -> str:
    if re.search(r"\b(cancela|desmarca|desmarcar)\b", texto_n):
        return "cancelar"
    if re.search(r"\b(remarcar|reagendar|mudar|trocar|adiar).*(horario|hora|dia|marc)\b", texto_n) or \
       re.search(r"\b(mudar|trocar)\b.*(horario|hora)\b", texto_n):
        return "remarcar"
    if re.search(r"\b(meu horario|tenho algo|o que marquei|minha marca[cç][aã]o)\b", texto_n):
        return "consultar"
    if re.search(
        r"\b(pre[cç]os?|tabela|valores|quanto (fica|custa|e|é)|manda (a |os )?(tabela|pre[cç]os?|servi[cç]os)|"
        r"ver (a |os )?(tabela|pre[cç]os?|servi[cç]os))\b",
        texto_n,
    ) or texto_n in {"preco", "precos", "tabela", "valores", "servicos"}:
        return "preco"
    if re.search(r"\b(endere[cç]o|onde fica|como chega|localiza[cç][aã]o)\b", texto_n):
        return "endereco"
    if re.search(r"\b(abre|funcionamento|que horas (abre|fecha)|abre domingo)\b", texto_n):
        return "funcionamento"
    if re.search(r"\b(fidelidade|brinde|cart[aã]o)\b", texto_n):
        return "fidelidade"
    if re.search(r"\b(humano|atendente|pessoa|algu[eé]m da equipe|reclam)\b", texto_n):
        return "humano"
    if re.search(
        r"\b(marcar|agendar|quero cortar|tem vaga|tem horario|hor[aá]rio|kero|quero)\b",
        texto_n,
    ) or (re.search(r"\b(corte|barba)\b", texto_n) and re.search(
        r"\b(hoje|amanh|sabado|s[aá]bado|segunda|terca|ter[cç]a|quarta|quinta|sexta|\d{1,2}[h:])\b",
        texto_n,
    )):
        return "marcar"
    if re.search(r"\b(oi+|ol[aá]|e a[ií]|bom dia|boa tarde|boa noite|fala|salve)\b", texto_n):
        return "saudacao"
    return "geral"


def dica_turno(
    texto: str,
    hist: list[dict] | None = None,
    cliente: dict | None = None,
    pendentes: list | None = None,
) -> str | None:
    """Monta um bloco curto de coaching para a IA neste turno."""
    bruto = (texto or "").strip()
    if not bruto:
        return None
    texto_n = _sem_acento(bruto)
    hist = hist or []
    cliente = cliente or {}
    pendentes = pendentes or []

    intencao = _intencao(texto_n)
    servico = _achar_servico(texto_n)
    barbeiro = _achar_barbeiro(texto_n)
    quando = _achar_quando(bruto)
    hora = _achar_hora(bruto)
    ultima = _ultima_pergunta_bot(hist)
    nome = (cliente.get("nome") or "").split()[0] if cliente.get("nome") else None

    linhas = [f"[Coach de atendimento — intenção provável: {intencao}]"]

    pegos = []
    if nome:
        pegos.append(f"nome={nome}")
    if servico:
        pegos.append(f"serviço={servico}")
    if barbeiro:
        pegos.append(f"barbeiro={barbeiro}")
    if quando:
        pegos.append(f"quando={quando}")
    if hora:
        pegos.append(f"hora={hora}")
    if pegos:
        linhas.append("Já dá para usar desta mensagem: " + ", ".join(pegos) + ".")
        linhas.append("Não peça de novo o que já está claro; só confirme o que faltar.")

    if pendentes and intencao in ("saudacao", "geral", "consultar"):
        p = pendentes[0]
        linhas.append(
            f"Cliente já tem horário: {p['dia_semana']} {p['data']} às {p['hora']} "
            f"({p['servico']} com {p['barbeiro']}). Se for só um oi, mencione de leve."
        )

    if intencao == "marcar":
        falta = []
        if not nome:
            falta.append("nome")
        if not servico:
            falta.append("serviço")
        if not quando:
            falta.append("dia")
        if not hora:
            falta.append("horário (depois de ver_horarios_livres)")
        if falta:
            linhas.append("Próximo passo do fluxo: " + " → ".join(falta) + ".")
        else:
            linhas.append(
                "Parece que veio quase completo: resolver_data + ver_horarios_livres + "
                "confirmar numa frase + esperar sim + agendar."
            )

    if intencao == "preco":
        linhas.append(
            "OBRIGATÓRIO neste turno: chame ver_tabela_servicos e mostre a tabela completa "
            "(serviço + preço) antes de qualquer outra coisa. "
            "Só depois pergunte se quer marcar. "
            "PROIBIDO dizer \"algum desses\" / \"quer marcar algum\" sem ter listado os serviços e preços."
        )
        if ultima and re.search(
            r"(tabela|pre[cç]os?).{0,40}(marcar|agenda)|(marcar|agenda).{0,40}(tabela|pre[cç]os?)",
            _sem_acento(ultima),
        ):
            linhas.append(
                "O cliente escolheu a opção de PREÇOS/TABELA da sua pergunta anterior — "
                "não avance para marcação agora."
            )
    elif intencao == "cancelar":
        linhas.append("Use meus_agendamentos, confirme qual e só então cancelar_agendamento.")
    elif intencao == "remarcar":
        linhas.append(
            "Use meus_agendamentos → ver_horarios_livres do novo dia → confirme → remarcar_agendamento."
        )
    elif intencao == "consultar":
        linhas.append("Use meus_agendamentos e responda direto.")
    elif intencao == "humano":
        linhas.append("Use chamar_atendente_humano sem discutir.")
    elif intencao == "saudacao" and not pegos:
        linhas.append("Recepção leve; uma pergunta só. Não despeje menu.")

    # "pode" ambíguo com duas opções na última pergunta
    if ultima and re.search(r"\b(14:00|15:00|16:00|\d{1,2}:\d{2}).+\b(ou|e)\b.+\d{1,2}:\d{2}", ultima, re.I):
        curto = re.sub(r"[!.?,]", "", bruto.lower()).strip()
        if curto in {"pode", "pode ser", "isso", "blz", "beleza", "fechou", "ok", "sim"}:
            linhas.append(
                "Sua última pergunta ofereceu mais de um horário. "
                "Peça qual dos dois o cliente quer — não escolha sozinho."
            )

    if hora and ultima and "?" in ultima and re.search(r"horario|hor[aá]rio|vaga|livre", _sem_acento(ultima)):
        linhas.append(f"Cliente respondeu com horário {hora}: avance (confirme + agendar se já tiver o resto).")

    # "Quais?" / "qual?" depois de oferta vazia ("algum desses" sem lista)
    if (
        ultima
        and re.search(r"\b(algum desses|alguma dessas|qual desses)\b", _sem_acento(ultima))
        and (
            re.search(r"\b(quais|qual|o que|como assim|quais sao|quais são)\b", texto_n)
            or texto_n in {"quais", "qual", "quais?", "qual?"}
        )
    ):
        linhas.append(
            "Sua oferta ficou sem lista. Agora mostre a tabela real com ver_tabela_servicos "
            "e só então pergunte se quer marcar."
        )

    if len(linhas) <= 1:
        return None
    return "\n".join(linhas)
