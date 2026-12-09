"""Dicas determinísticas por turno — elevam o atendimento sem depender só do prompt."""
from __future__ import annotations

import re
import unicodedata
from typing import Any

import config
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
    try:
        from barbearia import agenda
        achou = agenda._servico_por_palavras(texto_n, nomes, fuzzy=False)
        if achou:
            return achou
    except Exception:  # noqa: BLE001
        pass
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
        r"\bdia\s+\d{1,2}\b", r"\bfim de semana\b", r"\bdaqui\s+\d{1,2}\s+dias?\b",
    ]
    for p in padroes:
        m = re.search(p, t, re.I)
        if m:
            return m.group(0)
    return None


_RX_HORA = re.compile(
    r"meio\s*dia(?:\s*e\s*meia)?"
    r"|\b(?:[01]?\d|2[0-3])\s*(?:h|:)\s*(?:[0-5]\d)?(?!\s*/)(?:\s*e\s*(?:meia|[0-5]?\d))?"
    r"|\b(?:[01]?\d|2[0-3])(?:\s*e\s*(?:meia|[0-5]?\d))?\s*(?:da\s+tarde|da\s+noite|da\s+manha|hrs?|horas?)\b"
    r"|\b(?:[01]?\d|2[0-3])\s*e\s*(?:meia|15|30|45)\b"
    r"|\b(?:as|a)\s+(?:[01]?\d|2[0-3])(?:\s*e\s*(?:meia|[0-5]?\d))?\b(?!\s*/)"
)


def _achar_hora(texto: str) -> str | None:
    """Extrai hora em HH:MM 24h ('1h'/'1 da tarde'/'10 e meia' → 13:00/10:30).

    Só lê número como hora quando há sinal de hora (h, :, 'da tarde', 'às 3') ou a
    mensagem é só o número — '1/12' (data) e 'uma barba' não viram horário."""
    from barbearia import agenda
    t = _sem_acento((texto or "").strip())
    if not t:
        return None
    if re.fullmatch(r"(?:as\s+)?(?:[01]?\d|2[0-3])(?:\s*e\s*(?:meia|[0-5]?\d))?", t):
        try:
            return agenda.interpretar_hora(t)["hora"]
        except Exception:  # noqa: BLE001
            return None
    m = _RX_HORA.search(t)
    if not m:
        return None
    try:
        return agenda.interpretar_hora(m.group(0))["hora"]
    except Exception:  # noqa: BLE001
        return None


def _curto(texto: str) -> str:
    return re.sub(r"[!.?,]", "", (texto or "").strip().lower()).strip()


def _eh_fork_preco_marcar(ultima: str | None) -> bool:
    if not ultima:
        return False
    u = _sem_acento(ultima)
    return bool(re.search(
        r"(tabela|pre[cç]os?).{0,50}(marcar|agenda)|(marcar|agenda).{0,50}(tabela|pre[cç]os?)",
        u,
    ))


def _eh_fork_dois_horarios(ultima: str | None) -> bool:
    if not ultima:
        return False
    return bool(re.search(
        r"\b\d{1,2}:\d{2}\b.+\b(ou|e)\b.+\b\d{1,2}:\d{2}\b",
        ultima,
        re.I,
    ))


def _eh_oferta_vazia(ultima: str | None) -> bool:
    if not ultima:
        return False
    return bool(re.search(r"\b(algum desses|alguma dessas|qual desses)\b", _sem_acento(ultima)))


def _eh_pedido_confirmacao(ultima: str | None) -> bool:
    if not ultima:
        return False
    u = _sem_acento(ultima)
    return bool(re.search(
        r"\b(posso (confirmar|marcar|fechar)|marco|fecho|confirma|pode confirmar|"
        r"fechamos|fechou entao|quero confirmar)\b",
        u,
    )) or ("?" in ultima and re.search(r"\b(confirmar|marcar|fechar)\b", u))


def _lado_fork_preco_marcar(texto_n: str) -> str | None:
    """preco | marcar | ambiguo | None se não for resposta de fork."""
    if texto_n in {"preco", "precos", "tabela", "valores", "servicos"} or re.search(
        r"\b(pre[cç]os?|tabela|valores|ver (a |os )?(tabela|pre[cç]os?|servi[cç]os)|"
        r"manda (a |os )?(tabela|pre[cç]os?))\b",
        texto_n,
    ):
        return "preco"
    if re.search(
        r"\b(marcar|agendar|ja quero|já quero|ja sei|já sei|pode marcar|"
        r"quero marcar|partiu marcar|vamos marcar|direto)\b",
        texto_n,
    ) or texto_n in {"marcar", "agendar", "ja", "já"}:
        return "marcar"
    if _curto(texto_n) in {
        "sim", "s", "ss", "ok", "blz", "beleza", "pode", "pode ser", "isso", "uhum", "fechou",
    }:
        return "ambiguo"
    return None


def _intencao(texto_n: str) -> str:
    if re.search(r"\b(remarca\w*|reagenda\w*|adiar|adia)\b", texto_n) or re.search(
        r"\b(mudar|trocar|passar|muda|troca)\b.{0,25}\b(horario|hora|dia|data|marcacao)\b", texto_n,
    ):
        return "remarcar"
    if re.search(r"\b(cancel\w*|desmarc\w*)\b", texto_n):
        return "cancelar"
    if re.search(
        r"\b(nao vou (poder|conseguir)|vai dar nao|nao vai dar|imprevisto|surgiu um)\b", texto_n,
    ):
        return "imprevisto"
    if re.search(
        r"\b(meu horario|meus horarios|tenho algo|tenho horario|o que marquei|"
        r"minha marca[cç][aã]o|que horas (e|eh|ficou) (o )?meu|quando e meu|ta marcado|"
        r"esta marcado|ficou marcado)\b", texto_n,
    ):
        return "consultar"
    if re.search(r"\b(vou atrasar|atrasad[oa]|chego atrasad|to atrasad|estou atrasad|"
                 r"atrasar uns|tolerancia)\b", texto_n):
        return "atraso"
    if re.search(
        r"\b(pre[cç]os?|tabela|valor(?:es)?|quanto (fica|custa|e|é|sai|ta|esta|cobra)|"
        r"manda (a |os )?(tabela|pre[cç]os?|servi[cç]os)|"
        r"ver (a |os )?(tabela|pre[cç]os?|servi[cç]os)|quais servi[cç]os)\b",
        texto_n,
    ) or texto_n in {"preco", "precos", "tabela", "valores", "servicos"}:
        return "preco"
    if re.search(r"\b(endere[cç]o|onde fica|como chega|localiza[cç][aã]o)\b", texto_n):
        return "endereco"
    if re.search(
        r"\b(abre\w*|fecha\w*|funciona\w*|que horas (abre|fecha)|horario de funcionamento|"
        r"esta aberto|ta aberto|atende\w* (domingo|segunda|feriado|hoje|sabado))\b", texto_n,
    ) and not re.search(r"\b(marcar|agendar|horario pra|quero)\b", texto_n):
        return "funcionamento"
    if re.search(r"\b(fidelidade|brinde|cart[aã]o fidelidade|cart[aã]ozinho|selos?|carimbos?)\b", texto_n):
        return "fidelidade"
    if re.search(
        r"\b(pagamento|pagar|aceita\w* (pix|cartao|credito|debito|dinheiro)|tem pix|"
        r"formas? de pagamento|passa cartao|maquininha)\b", texto_n,
    ):
        return "pagamento"
    if re.search(
        r"\b(humano|atendente|algu[eé]m da equipe|reclama\w*|falar com (o |a |um |uma )?"
        r"(dono|gerente|pessoa|responsavel|alguem|barbeiro de verdade)|pessoa de verdade|"
        r"robo|bot)\b", texto_n,
    ) and not re.search(r"\b(voce e (um )?robo|e (um )?robo|e bot)\b", texto_n):
        return "humano"
    if re.search(
        r"\b(marcar|agendar|quero cortar|tem vaga|tem horario|hor[aá]rio|kero|quero)\b",
        texto_n,
    ) or (re.search(r"\b(corte|barba)\b", texto_n) and re.search(
        r"\b(hoje|amanh|sabado|s[aá]bado|segunda|terca|ter[cç]a|quarta|quinta|sexta|\d{1,2}[h:])\b",
        texto_n,
    )):
        return "marcar"
    if re.fullmatch(
        r"(muito )?(obrigad[oa]|obg|vlw|valeu|brigad[oa]|agradeco|tmj|show|top|"
        r"beleza|blz|ok|okay|perfeito|otimo|massa|fechou)( (mesmo|demais|ai|viu))?[!. ]*"
        r"|(tchau|ate mais|ate logo|falou|flw|abraco|ate|ate amanha)[!. ]*", texto_n.strip(),
    ):
        return "agradecimento"
    if re.search(r"\b(oi+|ol[aá]|e a[ií]|bom dia|boa tarde|boa noite|fala|salve)\b", texto_n):
        return "saudacao"
    return "geral"


def _texto_funcionamento() -> str:
    dias = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]
    try:
        from barbearia import autonomia
        mapa = autonomia.horarios_funcionamento()
    except Exception:  # noqa: BLE001
        mapa = config.HORARIO_FUNCIONAMENTO
    linhas = []
    for i, nome in enumerate(dias):
        slot = mapa.get(i)
        if not slot:
            linhas.append(f"- {nome}: fechado")
        else:
            linhas.append(f"- {nome}: {slot[0]} às {slot[1]}")
    try:
        from barbearia import persona as _persona
        extra = f"\nAlmoço: {_persona._texto_almoco()}."
    except Exception:  # noqa: BLE001
        almoco = getattr(config, "ALMOCO", None)
        extra = f"\nAlmoço: {almoco[0]}–{almoco[1]}." if almoco else ""
    return "Funcionamento:\n" + "\n".join(linhas) + extra


def dica_turno(
    texto: str,
    hist: list[dict] | None = None,
    cliente: dict | None = None,
    pendentes: list | None = None,
) -> str | None:
    """Monta um bloco curto de coaching para a IA neste turno."""
    pacote = preparar_turno(texto, hist=hist, cliente=cliente, pendentes=pendentes)
    return pacote.get("coach")


def preparar_turno(
    texto: str,
    hist: list[dict] | None = None,
    cliente: dict | None = None,
    pendentes: list | None = None,
) -> dict[str, Any]:
    """Coach + injeções determinísticas (tabela, endereço, etc.) para o turno."""
    bruto = (texto or "").strip()
    vazio: dict[str, Any] = {"coach": None, "injecoes": [], "intencao": "geral", "bloquear_sim_curto": False}
    if not bruto:
        return vazio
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
    injecoes: list[dict[str, str]] = []
    bloquear_sim = False

    # Resposta à fork tabela x marcar sobrescreve intenção
    if _eh_fork_preco_marcar(ultima):
        lado = _lado_fork_preco_marcar(texto_n)
        if lado == "preco":
            intencao = "preco"
        elif lado == "marcar":
            intencao = "marcar"
        elif lado == "ambiguo":
            intencao = "fork_ambiguo"
            bloquear_sim = True

    if _eh_fork_dois_horarios(ultima) and _curto(bruto) in {
        "pode", "pode ser", "isso", "blz", "beleza", "fechou", "ok", "sim", "s",
    }:
        intencao = "horario_ambiguo"
        bloquear_sim = True

    if _eh_oferta_vazia(ultima) and (
        re.search(r"\b(quais|qual|o que|como assim|quais sao|quais são)\b", texto_n)
        or texto_n in {"quais", "qual", "quais?", "qual?"}
        or intencao in {"geral", "saudacao"}
    ):
        intencao = "preco"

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

    if intencao == "fork_ambiguo":
        linhas.append(
            "Sua última pergunta tinha DUAS opções (tabela/preços OU marcar). "
            "O cliente respondeu de forma ambígua (ex.: sim). "
            "Pergunte qual das duas ele quer — não escolha sozinho e não pule etapas."
        )
        bloquear_sim = True
    elif intencao == "horario_ambiguo":
        linhas.append(
            "Sua última pergunta ofereceu mais de um horário. "
            "Peça qual dos dois o cliente quer — não escolha sozinho."
        )
        bloquear_sim = True
    elif intencao == "marcar":
        if _eh_fork_preco_marcar(ultima):
            linhas.append(
                "Cliente escolheu MARCAR (não pediu tabela agora). "
                "Siga o fluxo de agendamento; não force a tabela de novo."
            )
        falta = []
        if not nome:
            falta.append("nome")
        if not servico:
            falta.append("serviço")
        # cada profissional tem agenda própria: com 2+, pergunte com quem ANTES dos horários
        barbeiro_pref = (cliente.get("barbeiro_preferido") or "").strip()
        try:
            from barbearia import db as _db
            _n_barb = len(_db.listar_barbeiros())
        except Exception:  # noqa: BLE001
            _n_barb = 0
        if _n_barb >= 2 and not barbeiro and not barbeiro_pref:
            falta.append("profissional (pergunte com qual, cada um tem agenda própria)")
        if not quando:
            falta.append("dia")
        if not hora:
            falta.append("horário (depois de ver_horarios_livres do profissional)")
        if falta:
            linhas.append("Próximo passo do fluxo: " + " → ".join(falta) + ".")
        else:
            linhas.append(
                "Parece que veio quase completo: resolver_data + ver_horarios_livres + "
                "confirmar numa frase + esperar sim + agendar."
            )
    elif intencao == "preco":
        linhas.append(
            "OBRIGATÓRIO neste turno: mostre a tabela completa "
            "(serviço + preço) antes de qualquer outra coisa. "
            "Só depois pergunte se quer marcar. "
            "PROIBIDO dizer \"algum desses\" / \"quer marcar algum\" sem ter listado os serviços e preços."
        )
        if _eh_fork_preco_marcar(ultima):
            linhas.append(
                "O cliente escolheu a opção de PREÇOS/TABELA da sua pergunta anterior — "
                "não avance para marcação agora."
            )
        injecoes.append({"tipo": "tabela", "rotulo": "Tabela real"})
    elif intencao == "endereco":
        linhas.append("Informe só o endereço real abaixo; não invente ponto de referência.")
        end = (db.endereco() or "").strip()
        if end:
            injecoes.append({"tipo": "endereco", "rotulo": "Endereço real", "texto": end})
    elif intencao == "funcionamento":
        linhas.append("Use só o funcionamento real abaixo; não invente dia aberto.")
        injecoes.append({
            "tipo": "funcionamento",
            "rotulo": "Funcionamento real",
            "texto": _texto_funcionamento(),
        })
    elif intencao == "pagamento":
        linhas.append("Cite só as formas de pagamento reais abaixo.")
        pag = (getattr(config, "FORMAS_PAGAMENTO", "") or "").strip()
        if pag:
            injecoes.append({
                "tipo": "pagamento",
                "rotulo": "Pagamento real",
                "texto": f"Formas de pagamento: {pag}",
            })
    elif intencao == "fidelidade":
        linhas.append("Use o resumo real de fidelidade; não invente meta/brinde.")
        meta = getattr(config, "FIDELIDADE_META", 10)
        brinde = getattr(config, "FIDELIDADE_BRINDE", "um corte grátis")
        injecoes.append({
            "tipo": "fidelidade",
            "rotulo": "Regra de fidelidade",
            "texto": f"A cada {meta} atendimentos o cliente ganha {brinde}.",
        })
    elif intencao == "cancelar":
        linhas.append("Use meus_agendamentos, confirme qual e só então cancelar_agendamento.")
    elif intencao == "remarcar":
        linhas.append(
            "Use meus_agendamentos → ver_horarios_livres do novo dia → confirme → remarcar_agendamento."
        )
    elif intencao == "consultar":
        linhas.append("Use meus_agendamentos e responda direto.")
    elif intencao == "imprevisto":
        linhas.append(
            "Cliente teve imprevisto. Se ele tem horário marcado, pergunte numa frase se prefere "
            "remarcar ou cancelar (remarcar primeiro, com leveza). Sem sermão."
        )
    elif intencao == "atraso":
        linhas.append(
            "Cliente vai atrasar. Agradeça o aviso, diga a tolerância de atraso da casa "
            "(Outras informações) e, se passar disso, ofereça remarcar. Curto."
        )
    elif intencao == "humano":
        linhas.append("Use chamar_atendente_humano sem discutir.")
    elif intencao == "saudacao" and not pegos:
        linhas.append("Recepção leve; uma pergunta só. Não despeje menu.")

    if hora and ultima and "?" in ultima and re.search(r"horario|hor[aá]rio|vaga|livre", _sem_acento(ultima)):
        linhas.append(f"Cliente respondeu com horário {hora}: avance (confirme + agendar se já tiver o resto).")

    if _eh_pedido_confirmacao(ultima) and _curto(bruto) in {
        "sim", "s", "ss", "pode", "fechou", "blz", "beleza", "ok", "confirma", "confirmo", "isso",
    }:
        linhas.append(
            "Cliente confirmou a proposta. Se já tiver serviço/dia/hora validados com ferramentas, "
            "chame agendar. Nunca diga que está marcado sem retorno ok da ferramenta."
        )

    # Serviço escolhido depois da tabela / "quer marcar algum?"
    if servico and ultima and re.search(
        r"\b(marcar|servico|servi[cç]o|tabela|pre[cç]o|qual)\b",
        _sem_acento(ultima),
    ):
        linhas.append(
            f"Cliente apontou o serviço {servico}. Siga marcação: dia → ver_horarios_livres → confirmar."
        )

    coach = "\n".join(linhas) if len(linhas) > 1 else None
    return {
        "coach": coach,
        "injecoes": injecoes,
        "intencao": intencao,
        "bloquear_sim_curto": bloquear_sim,
        "ultima": ultima,
        "servico": servico,
        "barbeiro": barbeiro,
        "quando": quando,
        "hora": hora,
        "nome": nome,
    }
