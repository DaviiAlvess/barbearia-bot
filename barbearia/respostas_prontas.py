"""Respostas prontas humanizadas quando o Gemini falha, por intenção do turno."""
from __future__ import annotations

import random
import re
import threading
import time
from typing import Any

import config
from barbearia import agenda, contexto_conversa, db, ferramentas, frases, guardrails, humanizar


def _saud(nome: str | None) -> str:
    partes = (nome or "").split()
    n = partes[0].strip() if partes else ""
    return f", {n}" if n else ""


def _tabela() -> str:
    try:
        r = ferramentas.executar("ver_tabela_servicos", {}, "fallback")
        return (r or {}).get("texto") or db.tabela_servicos_texto()
    except Exception:  # noqa: BLE001
        return db.tabela_servicos_texto()


# ---------------------------------------------------------------------------
# Marcação de verdade mesmo sem IA (cota do Gemini, queda da API).
# Guarda o rascunho da marcação por cliente: serviço/dia/barbeiro/hora já ditos
# e a proposta feita, para o "sim" seguinte agendar de fato.
RASCUNHO_TTL_SEG = 20 * 60
_rascunhos: dict[tuple[str, str], dict[str, Any]] = {}
_trava_rasc = threading.Lock()
_SIM = {
    "sim", "s", "ss", "pode", "pode sim", "pode ser", "pode marcar", "marca", "fechou",
    "fechado", "blz", "beleza", "ok", "confirma", "confirmo", "isso", "isso mesmo",
    "quero", "quero sim", "bora", "manda", "certo", "combinado", "show", "top",
}
_NAO = {"nao", "n", "nao quero", "deixa", "deixa pra la", "depois", "outro", "outro horario"}


def _chave(telefone: str | None) -> tuple[str, str]:
    try:
        from barbearia import tenancy
        sid = str(tenancy.salao_id(obrigatorio=False) or "")
    except Exception:  # noqa: BLE001
        sid = ""
    return sid, str(telefone or "")


def rascunho(telefone: str | None) -> dict[str, Any]:
    """Cache em memória + banco: um deploy/reinício não faz o cliente recomeçar o agendamento."""
    with _trava_rasc:
        r = _rascunhos.get(_chave(telefone))
        if r and r.get("expira", 0) > time.time():
            return dict(r)
        _rascunhos.pop(_chave(telefone), None)
    if telefone:
        salvo = db.obter_rascunho(str(telefone))
        if salvo:
            with _trava_rasc:
                _rascunhos[_chave(telefone)] = dict(salvo)
            return dict(salvo)
    return {}


def _guardar_rascunho(telefone: str | None, **campos: Any) -> None:
    if not telefone:
        return
    existente = rascunho(telefone)  # cache ou banco (depois de um reinício só o banco tem)
    with _trava_rasc:
        atual = existente
        atual.update({k: v for k, v in campos.items()})
        atual["expira"] = time.time() + RASCUNHO_TTL_SEG
        _rascunhos[_chave(telefone)] = atual
        copia = dict(atual)
    db.salvar_rascunho(str(telefone), {k: v for k, v in copia.items() if k != "expira"}, copia["expira"])


def limpar_rascunho(telefone: str | None) -> None:
    with _trava_rasc:
        _rascunhos.pop(_chave(telefone), None)
    if telefone:
        db.apagar_rascunho(str(telefone))


def _curto(texto: str) -> str:
    t = contexto_conversa._sem_acento(texto or "")
    return re.sub(r"[^a-z0-9 ]", "", t).strip()


_NAO_NOME = {"ta", "bom", "mano", "marcar", "pode", "sim", "nao", "beleza", "blz", "ok", "okay", "certo",
             "confirmo", "confirma", "isso", "claro", "fechado", "fechou", "quero", "uhum", "aham",
             "cancela", "cancelar", "remarcar", "horario", "dia", "hora", "obrigado", "obrigada"}


def _parece_nome(texto: str) -> str | None:
    """'João', 'é o Pedro', 'meu nome é Ana Paula' → nome; frases comuns → None."""
    t = (texto or "").strip()
    m = re.match(r"(?i)^(?:meu nome (?:é|e)|me chamo|sou o|sou a|sou|é o|é a|aqui é o|aqui é a)\s+(.+)$", t)
    if m:
        t = m.group(1)
    t = re.sub(r"[.!,]+$", "", t).strip()
    if not re.fullmatch(r"[A-Za-zÀ-ÿ' ]{2,40}", t) or len(t.split()) > 4:
        return None
    palavras = set(_curto(t).split())
    if palavras & _NAO_NOME or _curto(t) in _SIM:
        return None
    if _curto(t) in _SIM | _NAO | {"oi", "ola", "bom dia", "boa tarde", "boa noite", "obrigado",
                                   "valeu", "tchau", "corte", "barba", "hoje", "amanha"}:
        return None
    return " ".join(p.capitalize() for p in t.split())


def _dia_txt(info: dict) -> str:
    rot = info.get("rotulo") or info.get("dia_semana") or ""
    if rot in ("hoje", "amanhã"):
        return f"{rot} ({info.get('dd_mm')})"
    return f"{info.get('dia_semana')} ({info.get('dd_mm')})"


def _escolher_tres(horas: list[str]) -> list[str]:
    if len(horas) <= 3:
        return horas
    return [horas[0], horas[len(horas) // 2], horas[-1]]


def _min(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def _p_txt(p: dict) -> str:
    dd = f"{p['data'][8:10]}/{p['data'][5:7]}"
    return f"{p['servico']} com o {p['barbeiro']} {p['dia_semana']} ({dd}) às {p['hora']}"


def _escolher_pendente(texto: str, pendentes: list) -> dict | None:
    """'1', 'o segundo', 'o de sábado', '10:00' → qual horário o cliente apontou."""
    t = contexto_conversa._sem_acento(texto or "")
    ordinais = {"1": 0, "primeiro": 0, "um": 0, "2": 1, "segundo": 1, "dois": 1,
                "3": 2, "terceiro": 2, "tres": 2}
    for palavra, idx in ordinais.items():
        if re.search(rf"\b{palavra}\b", t) and idx < len(pendentes):
            return pendentes[idx]
    hora = contexto_conversa._achar_hora(texto)
    achados = [p for p in pendentes if (hora and p["hora"] == hora)
               or contexto_conversa._sem_acento(p["dia_semana"])[:3] in t
               or f"{p['data'][8:10]}/{p['data'][5:7]}" in t]
    return achados[0] if len(achados) == 1 else None


def _lista_pendentes(pendentes: list) -> str:
    return "\n".join(f"{i + 1}) {_p_txt(p)}" for i, p in enumerate(pendentes))


def _fechar_marcacao(telefone: str, nome: str, rasc: dict, s: str) -> str:
    if rasc.get("remarcar_id"):
        r = ferramentas.executar("remarcar_agendamento", {
            "id": rasc["remarcar_id"], "nova_data": rasc["data"], "nova_hora": rasc["hora"],
            "barbeiro": rasc.get("barbeiro_vaga"),
        }, telefone, confirmado=True)
        if r.get("ok"):
            limpar_rascunho(telefone)
            novo = r["novo"]
            info = agenda.interpretar_data(novo["data"])
            return _f("remarcado", telefone, s, servico=novo["servico"], dia=_dia_txt(info),
                      hora=novo["hora"], barbeiro=novo["barbeiro"])
        _guardar_rascunho(telefone, hora=None, barbeiro_vaga=None, proposta=False)
        return _f("horario_tomado", telefone, s)
    r = ferramentas.executar("agendar", {
        "nome_cliente": nome, "data": rasc["data"], "hora": rasc["hora"],
        "servico": rasc["servico"], "barbeiro": rasc.get("barbeiro_vaga"),
    }, telefone, confirmado=True)
    if r.get("ok"):
        limpar_rascunho(telefone)
        end = (db.endereco() or "").strip()
        info = agenda.interpretar_data(r["data"])
        chave = "marcado_pendente" if r.get("aguarda_aprovacao") else "marcado"
        txt = _f(chave, telefone, s, servico=r["servico"], dia=_dia_txt(info), hora=r["hora"],
                 barbeiro=r["barbeiro"])
        return txt + (f"\n\n📍 {end}" if end else "")
    _guardar_rascunho(telefone, hora=None, barbeiro_vaga=None, proposta=False)
    erro = str(r.get("erro") or "")
    if "já tem" in erro:
        return _f("ja_tem_horario", telefone, s)
    return _f("horario_tomado", telefone, s)


def _marcar_com_agenda(
    telefone: str | None, nome: str | None, servico: str | None, quando: str | None,
    hora: str | None, barbeiro: str | None, s: str,
) -> str | None:
    """Consulta a agenda real e oferece/propõe horário. None = faltam dados."""
    if not (servico and quando):
        return None
    _guardar_rascunho(telefone, servico=servico, barbeiro=barbeiro)
    try:
        info = agenda.interpretar_data(quando)
    except agenda.ErroAgenda as e:
        _guardar_rascunho(telefone, quando=None)
        return f"{e}".replace("Pergunte para qual dia a partir de hoje.", "Pra qual dia você quer?")
    if not info.get("aberto"):
        _guardar_rascunho(telefone, quando=None)
        return _f("fechado_dia", telefone, s, dia=_dia_txt(info))
    try:
        livres = agenda.horarios_livres(info["data"], servico, barbeiro)
    except agenda.ErroAgenda as e:
        return f"{e} Quer tentar outro dia{s}?"
    lpb = livres.get("livres_por_barbeiro") or {}
    if livres.get("fechado") or not any(lpb.values()):
        extra = f" com o {barbeiro}" if barbeiro else ""
        msg = livres.get("mensagem") if not lpb else ""
        if msg and "folga" in msg:
            return _f("barbeiro_folga", telefone, s, barbeiro=barbeiro, dia=_dia_txt(info))
        return _f("dia_lotado", telefone, s, dia=_dia_txt(info), servico=servico, extra=extra)
    todas = sorted({h for hs in lpb.values() for h in hs}, key=_min)
    _guardar_rascunho(telefone, servico=servico, quando=quando, data=info["data"],
                      barbeiro=barbeiro, hora=None, proposta=False)
    if hora:
        com_vaga = [b for b, hs in lpb.items() if hora in hs]
        if com_vaga:
            b = barbeiro if barbeiro in com_vaga else com_vaga[0]
            _guardar_rascunho(telefone, hora=hora, barbeiro_vaga=b, proposta=True,
                              aguardando_nome=not nome)
            chave = "proposta" if nome else "proposta_sem_nome"
            return _f(chave, telefone, s, servico=servico, dia=_dia_txt(info), hora=hora,
                      barbeiro=b)
        perto = sorted(todas, key=lambda h: abs(_min(h) - _min(hora)))[:3]
        perto.sort(key=_min)
        return _f("ocupado_alternativas", telefone, s, hora=hora, opcoes=_ou_lista(perto))
    # Mostra TODOS os horários válidos (no intervalo da agenda), separados por período.
    if len(todas) == 1:
        return _f("oferta_um", telefone, s, dia=_dia_txt(info), opcoes=todas[0], servico=servico)
    return _f("oferta_horarios", telefone, s, dia=_dia_txt(info), opcoes=agenda.lista_por_periodo(todas),
              servico=servico)


def _nome_ia() -> str:
    try:
        from barbearia import persona
        return persona._nome_assistente()
    except Exception:  # noqa: BLE001
        return config.NOME_ATENDENTE


def _ou_lista(itens: list[str]) -> str:
    """['09:00', '10:00', '11:00'] → '09:00, 10:00 ou 11:00'."""
    return itens[0] if len(itens) == 1 else ", ".join(itens[:-1]) + f" ou {itens[-1]}"


def _base(s: str) -> dict:
    nome = s[2:] if s.startswith(", ") else ""
    return {"s": s, "nome": nome, "periodo": frases.periodo(agenda.agora().hour),
            "salao": db.nome_salao(), "ia": _nome_ia()}


def _f(chave: str, telefone: str | None, s: str, **campos) -> str:
    return frases.f(chave, telefone=telefone, **{**_base(s), **campos})


def _e_lista(itens: list[str]) -> str:
    """['o serviço', 'o dia', 'seu nome'] → 'o serviço, o dia e seu nome'."""
    return itens[0] if len(itens) == 1 else ", ".join(itens[:-1]) + f" e {itens[-1]}"


def _equipe() -> str:
    nomes = list(db.listar_barbeiros())
    if not nomes:
        return ""
    if len(nomes) == 1:
        return nomes[0]
    return ", ".join(nomes[:-1]) + f" e {nomes[-1]}"


def montar(
    texto: str,
    *,
    pacote: dict[str, Any] | None = None,
    cliente: dict[str, Any] | None = None,
    pendentes: list | None = None,
    telefone: str | None = None,
    cota: bool = False,
) -> str:
    """Escolhe uma resposta pronta adequada à situação (ainda com tom de zap)."""
    cliente = cliente or {}
    pendentes = pendentes or []
    pacote = pacote or {}
    intencao = pacote.get("intencao") or "geral"
    partes_nome = (cliente.get("nome") or "").split()
    nome = pacote.get("nome") or (partes_nome[0] if partes_nome else None)
    servico = pacote.get("servico")
    barbeiro = pacote.get("barbeiro")
    quando = pacote.get("quando")
    hora = pacote.get("hora")
    s = _saud(nome)

    if (texto or "").startswith("[o cliente mandou"):
        if "áudio" in texto:
            return _f("audio", telefone, s)
        end = (db.endereco() or "").strip()
        if "localização" in texto and end:
            return _f("localizacao", telefone, s, endereco=end)
        return _f("midia", telefone, s)

    # Marcação em andamento (feita por este modo reserva): continua de onde parou
    rasc = rascunho(telefone)
    curto = _curto(texto)
    if rasc and telefone and rasc.get("acao") == "cancelar":
        alvo = next((p for p in pendentes if p["id"] == rasc.get("id")), None)
        if not alvo and len(pendentes) > 1:
            alvo = _escolher_pendente(texto, pendentes)
            if alvo:
                _guardar_rascunho(telefone, id=alvo["id"])
                return _f("cancelar_escolhido", telefone, s, horario=_p_txt(alvo))
        negou = curto in _NAO or bool(re.search(r"\bnao\b", curto))
        if negou or curto in {"manter", "mantem", "deixa"}:
            limpar_rascunho(telefone)
            return _f("cancelar_desistiu", telefone, s)
        if alvo and (curto in _SIM or intencao == "cancelar"):
            r = ferramentas.executar("cancelar_agendamento", {"id": alvo["id"]}, telefone)
            limpar_rascunho(telefone)
            return _f("cancelado" if r.get("ok") else "cancelar_falhou", telefone, s)
        if curto in _NAO or curto in {"manter", "mantem", "deixa"}:
            limpar_rascunho(telefone)
            return _f("cancelar_desistiu", telefone, s)
        if not alvo and len(pendentes) > 1 and intencao not in ("remarcar",):
            return _f("cancelar_qual", telefone, s, lista=_lista_pendentes(pendentes))
        limpar_rascunho(telefone)
        rasc = {}
    if rasc and telefone and rasc.get("acao") == "remarcar" and not rasc.get("remarcar_id"):
        alvo = _escolher_pendente(texto, pendentes)
        if alvo:
            _guardar_rascunho(telefone, remarcar_id=alvo["id"], servico=alvo["servico"])
            return _f("remarcar_escolhido", telefone, s, servico=alvo["servico"])
        return _f("remarcar_qual", telefone, s, lista=_lista_pendentes(pendentes))
    if rasc and telefone:
        if rasc.get("remarcar_id"):
            nome = nome or "cliente"
            if intencao in ("remarcar", "saudacao", "consultar"):
                intencao = "geral"
        if rasc.get("proposta") and rasc.get("hora"):
            nome_dito = _parece_nome(texto) if rasc.get("aguardando_nome") else None
            if nome_dito:
                db.salvar_cliente(telefone, nome=nome_dito)
                return _fechar_marcacao(telefone, nome_dito, rasc, _saud(nome_dito))
            if curto in _SIM:
                if nome:
                    return _fechar_marcacao(telefone, cliente.get("nome") or nome, rasc, s)
                _guardar_rascunho(telefone, aguardando_nome=True)
                return _f("pede_nome", telefone, s)
            if curto in _NAO:
                _guardar_rascunho(telefone, hora=None, proposta=False)
                return _f("proposta_recusada", telefone, s)
        nome_solto = _parece_nome(texto) if not nome and intencao == "geral" else None
        if nome_solto and guardrails.nome_eh_da_casa(nome_solto):
            nome_solto = None  # "Davi" = chamando o Davi da casa, não o nome do cliente
        if nome_solto and not (servico or quando or hora):
            db.salvar_cliente(telefone, nome=nome_solto)
            nome, s = nome_solto, _saud(nome_solto)
            intencao = "marcar"
        if intencao in ("geral", "marcar") or hora or quando:
            servico = servico or rasc.get("servico")
            quando = quando or rasc.get("quando")
            barbeiro = barbeiro or rasc.get("barbeiro")
            hora = hora or (rasc.get("hora_dita") if not rasc.get("proposta") else None)
            if intencao == "geral" and (servico or quando or hora):
                intencao = "marcar"

    if intencao == "preco" and servico:
        preco_min = db.listar_servicos().get(servico)
        if preco_min:
            return _f("preco_servico", telefone, s, servico=servico, preco=db.brl(preco_min[0]),
                      minutos=preco_min[1])
    if intencao == "preco":
        return _f("tabela", telefone, s, tabela=_tabela())

    if intencao == "endereco":
        end = (db.endereco() or "").strip() or (config.ENDERECO or "").strip()
        if end:
            return _f("endereco", telefone, s, endereco=end)

    if intencao == "funcionamento" and quando:
        try:
            info = agenda.interpretar_data(quando)
            exp = agenda.expediente(agenda.ler_data(info["data"]))
        except agenda.ErroAgenda:
            info, exp = None, None
        if info:
            dia = _dia_txt(info)
            if not exp:
                return _f("fechado_dia", telefone, s, dia=dia)
            return _f("abre_dia", telefone, s, dia=dia, abre=exp[0].strftime("%H:%M"),
                      fecha=exp[1].strftime("%H:%M"))
    if intencao == "funcionamento":
        corpo = contexto_conversa._texto_funcionamento().replace("Funcionamento:\n", "")
        return _f("funcionamento", telefone, s, horarios=corpo)

    if intencao == "pagamento":
        pag = (getattr(config, "FORMAS_PAGAMENTO", "") or "").strip() or "Pix, dinheiro e cartão"
        return _f("pagamento", telefone, s, pagamento=pag)

    if intencao == "fidelidade":
        meta = getattr(config, "FIDELIDADE_META", 10)
        brinde = getattr(config, "FIDELIDADE_BRINDE", "um corte grátis")
        extra = ""
        if telefone:
            try:
                fid = agenda.fidelidade(telefone)
                if isinstance(fid, dict) and fid.get("atendimentos") is not None:
                    extra = f" No seu caso: {fid.get('atendimentos')} atendimento(s)."
            except Exception:  # noqa: BLE001
                pass
        return _f("fidelidade", telefone, s, meta=meta, brinde=brinde, extra=extra)

    if intencao == "consultar":
        if len(pendentes) == 1:
            return _f("consultar_um", telefone, s, horario=_p_txt(pendentes[0]))
        if pendentes:
            return _f("consultar_varios", telefone, s, lista=_lista_pendentes(pendentes))
        return _f("consultar_nenhum", telefone, s)

    if intencao in ("cancelar", "imprevisto") and telefone:
        if len(pendentes) == 1:
            p = pendentes[0]
            _guardar_rascunho(telefone, acao="cancelar", id=p["id"])
            chave = "imprevisto" if intencao == "imprevisto" else "cancelar_confirma"
            return _f(chave, telefone, s, horario=_p_txt(p))
        if pendentes:
            _guardar_rascunho(telefone, acao="cancelar", id=None)
            return _f("cancelar_qual", telefone, s, lista=_lista_pendentes(pendentes))
        return _f("cancelar_nenhum", telefone, s)

    if intencao == "remarcar" and telefone:
        if len(pendentes) == 1:
            p = pendentes[0]
            _guardar_rascunho(telefone, acao="remarcar", remarcar_id=p["id"], servico=p["servico"],
                              quando=None, data=None, hora=None, proposta=False)
            return _f("remarcar_dia", telefone, s, horario=_p_txt(p))
        if pendentes:
            _guardar_rascunho(telefone, acao="remarcar", remarcar_id=None)
            return _f("remarcar_qual", telefone, s, lista=_lista_pendentes(pendentes))
        return _f("remarcar_nenhum", telefone, s)

    if intencao == "agradecimento" and not (rasc and rasc.get("proposta")):
        return _f("agradecimento", telefone, s)

    if intencao == "humano":
        return _f("humano", telefone, s)

    if intencao == "fork_ambiguo":
        return _f("fork_ambiguo", telefone, s)

    if intencao == "horario_ambiguo":
        return _f("horario_ambiguo", telefone, s)

    if intencao == "marcar":
        real = _marcar_com_agenda(telefone, nome, servico, quando, hora, barbeiro, s)
        if real:
            return real
        if telefone and (servico or quando or barbeiro or hora):
            _guardar_rascunho(telefone, **{k: v for k, v in {
                "servico": servico, "quando": quando, "barbeiro": barbeiro, "hora_dita": hora,
            }.items() if v})
        partes = []
        if servico:
            partes.append(servico)
        if barbeiro:
            partes.append(f"com {barbeiro}")
        if quando:
            partes.append(quando)
        if hora:
            partes.append(f"às {hora}")
        resumo = " ".join(partes).strip()
        falta = []
        if not servico:
            falta.append("o serviço")
        if not quando:
            falta.append("o dia")
        if not hora:
            falta.append("o horário")
        if not nome:
            falta.append("seu nome")
        falta = [f for f in falta if f != "o horário"] or falta  # horário vem da agenda
        if resumo and falta:
            return _f("anotei_pede", telefone, s, resumo=resumo, falta=_e_lista(falta))
        if falta:
            return _f("pede_dados", telefone, s, falta=_e_lista(falta))
        return (
            f"Fechado{s}: {resumo}. "
            f"Me confirma com um sim que eu verifico se tá livre e já marco."
        )

    if intencao == "saudacao":
        if pendentes:
            return _f("saudacao_com_horario", telefone, s, horario=_p_txt(pendentes[0]))
        return _f("saudacao", telefone, s)

    # geral / desconhecido — ainda tenta ser útil
    if cota and not (servico or quando or hora):
        return _f("movimento", telefone, s)
    if servico or quando or hora:
        return montar(
            texto,
            pacote={**pacote, "intencao": "marcar", "servico": servico,
                    "barbeiro": barbeiro, "quando": quando, "hora": hora, "nome": nome},
            cliente=cliente,
            pendentes=pendentes,
            telefone=telefone,
        )

    return _f("nao_entendi", telefone, s)


def baloes_fallback(
    texto: str,
    *,
    pacote: dict[str, Any] | None = None,
    cliente: dict[str, Any] | None = None,
    pendentes: list | None = None,
    telefone: str | None = None,
    cota: bool = False,
) -> list[str]:
    bruto = montar(
        texto, pacote=pacote, cliente=cliente, pendentes=pendentes,
        telefone=telefone, cota=cota,
    )
    return humanizar.em_baloes(bruto) or [random.choice(humanizar.SEM_IA)]
