"""Ferramentas que a IA pode chamar. É assim que ela consulta a agenda de verdade
em vez de inventar horário ou preço."""
import re
import time

from barbearia import agenda, db

PAUSA_HUMANO_HORAS = 2

DECLARACOES = [
    {
        "name": "resolver_data",
        "description": "Converte o que o cliente disse (hoje, amanhã, sábado, 21/11, 2026-11-21) "
                       "na data certa e no dia da semana CORRETO. Use SEMPRE antes de falar "
                       "qual dia da semana é, e antes de chamar ver_horarios_livres/agendar. "
                       "Nunca invente dia da semana de cabeça.",
        "parameters": {
            "type": "object",
            "properties": {
                "quando": {
                    "type": "string",
                    "description": "Texto do cliente: 'sábado', 'amanhã', '21/11', '2026-11-21'…",
                },
            },
            "required": ["quando"],
        },
    },
    {
        "name": "resolver_hora",
        "description": "Converte o que o cliente disse sobre hora ('1h', '1 da tarde', 'às 2', "
                       "'15h', '3:30') no padrão 24h HH:MM (13:00, 14:00, 15:30). "
                       "Use quando a hora vier solta/ambígua. Ao falar com o cliente, "
                       "use SEMPRE o campo hora em 24h — nunca '1h' nem 'das 1 às 2'.",
        "parameters": {
            "type": "object",
            "properties": {
                "quando": {
                    "type": "string",
                    "description": "Texto do cliente: '1h', '14:00', '2 da tarde', '15h'…",
                },
            },
            "required": ["quando"],
        },
    },
    {
        "name": "ver_horarios_livres",
        "description": "Consulta a agenda REAL de um dia para um serviço: desconta o que já "
                       "está marcado, almoço e ausências bloqueadas; só devolve horários em "
                       "que a DURAÇÃO do serviço cabe inteira. "
                       "Use SEMPRE antes de oferecer/confirmar horário ou quando o cliente "
                       "pedir 'todos os horários', 'o que tem vago', 'quais livres'. "
                       "Precisa do serviço (a duração muda o que cabe). "
                       "Data AAAA-MM-DD via resolver_data. Fale SOMENTE livres_por_barbeiro — "
                       "nunca invente. Se total_livres=0, diga que não tem vaga. "
                       "Se pedirem um horário fora da lista: está marcado ou indisponível "
                       "(ocupados_por_barbeiro / bloqueios_por_barbeiro).",
        "parameters": {
            "type": "object",
            "properties": {
                "data": {"type": "string", "description": "Data no formato AAAA-MM-DD"},
                "servico": {"type": "string", "description": "Nome do serviço, ex.: Corte, Barba, Corte + Barba"},
                "barbeiro": {"type": "string", "description": "Opcional. Nome do barbeiro preferido"},
            },
            "required": ["data", "servico"],
        },
    },
    {
        "name": "agendar",
        "description": "Marca o horário. Só chame DEPOIS de: (1) ter o nome, (2) serviço da tabela, "
                       "(3) data via resolver_data, (4) horários via ver_horarios_livres, "
                       "(5) você PERGUNTOU 'Posso marcar?' repetindo serviço, dia, hora e barbeiro e o cliente "
                       "respondeu que sim. Sem esse sim o sistema recusa. A data deve ser AAAA-MM-DD.",
        "parameters": {
            "type": "object",
            "properties": {
                "nome_cliente": {"type": "string"},
                "data": {"type": "string", "description": "AAAA-MM-DD (de resolver_data)"},
                "hora": {"type": "string", "description": "HH:MM (deve estar em ver_horarios_livres)"},
                "servico": {"type": "string", "description": "Nome EXATO da tabela de serviços"},
                "barbeiro": {"type": "string", "description": "Opcional. Se vazio, pega quem estiver livre"},
            },
            "required": ["nome_cliente", "data", "hora", "servico"],
        },
    },
    {
        "name": "checar_horario",
        "description": "MODO DONO: verifica se um horário pedido está livre na agenda "
                       "(considerando o serviço). Se estiver ocupado, devolve quem está lá "
                       "(ocupado_com com nome_cliente), o mais próximo e os vagos até fechar. "
                       "Use SEMPRE antes de agendar_para_cliente.",
        "parameters": {
            "type": "object",
            "properties": {
                "data": {"type": "string", "description": "AAAA-MM-DD"},
                "hora": {"type": "string", "description": "HH:MM pedida"},
                "servico": {"type": "string"},
                "barbeiro": {"type": "string", "description": "Opcional. Nome do profissional"},
            },
            "required": ["data", "hora", "servico"],
        },
    },
    {
        "name": "quem_no_horario",
        "description": "MODO DONO: responde 'quem está nesse horário?' / 'quem é às 15h?'. "
                       "Devolve nome do cliente, serviço, início/fim e telefone se houver. "
                       "Não invente — só o que a ferramenta retornar.",
        "parameters": {
            "type": "object",
            "properties": {
                "data": {"type": "string", "description": "AAAA-MM-DD (hoje se o dono não disser)"},
                "hora": {"type": "string", "description": "HH:MM"},
                "barbeiro": {"type": "string", "description": "Opcional"},
            },
            "required": ["data", "hora"],
        },
    },
    {
        "name": "agendar_para_cliente",
        "description": "MODO DONO: marca horário para um cliente (nome) na agenda. "
                       "Só depois de checar_horario e o dono aprovar o horário. "
                       "telefone_cliente é opcional (WhatsApp do cliente).",
        "parameters": {
            "type": "object",
            "properties": {
                "nome_cliente": {"type": "string"},
                "data": {"type": "string", "description": "AAAA-MM-DD"},
                "hora": {"type": "string", "description": "HH:MM aprovada"},
                "servico": {"type": "string"},
                "barbeiro": {"type": "string", "description": "Opcional"},
                "telefone_cliente": {
                    "type": "string",
                    "description": "Opcional. WhatsApp do cliente com DDD",
                },
            },
            "required": ["nome_cliente", "data", "hora", "servico"],
        },
    },
    {
        "name": "meus_agendamentos",
        "description": "Lista os próximos horários marcados por este cliente (para lembrar, cancelar ou remarcar).",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "cancelar_agendamento",
        "description": "Cancela um agendamento do cliente pelo id (pegue o id em meus_agendamentos). "
                       "Para trocar de horário use remarcar_agendamento.",
        "parameters": {
            "type": "object",
            "properties": {"id": {"type": "integer"}},
            "required": ["id"],
        },
    },
    {
        "name": "remarcar_agendamento",
        "description": "Troca um agendamento existente para outro dia/hora (mesmo serviço). "
                       "Confira antes com ver_horarios_livres e confirme com o cliente.",
        "parameters": {
            "type": "object",
            "properties": {
                "id": {"type": "integer"},
                "nova_data": {"type": "string", "description": "AAAA-MM-DD"},
                "nova_hora": {"type": "string", "description": "HH:MM"},
                "barbeiro": {"type": "string", "description": "Opcional. Para trocar de barbeiro"},
            },
            "required": ["id", "nova_data", "nova_hora"],
        },
    },
    {
        "name": "entrar_lista_espera",
        "description": "Coloca o cliente na lista de espera de um dia lotado. Se alguém cancelar, "
                       "ele recebe uma mensagem automática. Ofereça quando não houver horário bom.",
        "parameters": {
            "type": "object",
            "properties": {
                "data": {"type": "string", "description": "AAAA-MM-DD"},
                "servico": {"type": "string"},
                "barbeiro": {"type": "string", "description": "Opcional"},
            },
            "required": ["data", "servico"],
        },
    },
    {
        "name": "ver_tabela_servicos",
        "description": "ÚNICA fonte de serviços/preços. Use antes de citar qualquer serviço. "
                       "Nunca invente item que não venha nesta resposta.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "ver_fidelidade",
        "description": "Mostra quantos atendimentos o cliente já fez e quanto falta para o brinde do cartão fidelidade.",
        "parameters": {"type": "object", "properties": {}},
    },

    {
        "name": "lembrar_cliente",
        "description": "Guarda o nome do cliente, o barbeiro preferido ou uma observação útil "
                       "(ex.: 'gosta de degradê na régua 1'). Use ASSIM QUE o cliente disser o nome "
                       "(primeiro contato) ou qualquer preferência — não espere até agendar.",
        "parameters": {
            "type": "object",
            "properties": {
                "nome": {"type": "string"},
                "barbeiro_preferido": {"type": "string"},
                "observacoes": {"type": "string"},
            },
        },
    },
    {
        "name": "registrar_avaliacao",
        "description": "Guarda a nota (1 a 5) e o comentário que o cliente deu sobre o último atendimento.",
        "parameters": {
            "type": "object",
            "properties": {
                "nota": {"type": "integer", "description": "1 a 5"},
                "comentario": {"type": "string"},
            },
            "required": ["nota"],
        },
    },
    {
        "name": "preferencia_mensagens",
        "description": "Liga ou desliga lembretes, avisos e pedidos de avaliação para este cliente. "
                       "Use aceita=false se ele pedir para não receber mais mensagens (ex.: 'parar', 'sair').",
        "parameters": {
            "type": "object",
            "properties": {"aceita": {"type": "boolean"}},
            "required": ["aceita"],
        },
    },
    {
        "name": "apagar_meus_dados",
        "description": "Apaga os dados do cliente (LGPD) e cancela os horários futuros dele. "
                       "Só chame depois de o cliente confirmar que quer mesmo apagar.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "chamar_atendente_humano",
        "description": "Passa a conversa para uma pessoa da barbearia. Use se o cliente pedir, "
                       "estiver irritado, for reclamação, pedido especial ou algo que você não resolve.",
        "parameters": {
            "type": "object",
            "properties": {"motivo": {"type": "string"}},
            "required": ["motivo"],
        },
    },
]


# Só o dono enxerga a agenda de outras pessoas (nome/telefone de clientes).
SO_DONO = {"checar_horario", "quem_no_horario", "agendar_para_cliente"}
DECLARACOES_CLIENTE = [d for d in DECLARACOES if d["name"] not in SO_DONO]


def declaracoes(modo_dono: bool) -> list[dict]:
    return DECLARACOES if modo_dono else DECLARACOES_CLIENTE


def avisar_lista_espera(data_iso, barbeiro, enviar):
    """Avisa quem espera; só marca avisado após envio OK (ou opt-out / sem bot)."""
    import logging
    log = logging.getLogger(__name__)
    try:
        from barbearia import autonomia
        if not autonomia.avisar_lista_espera_ligado():
            return
    except Exception:  # noqa: BLE001
        return
    for a in agenda.quem_esperava(data_iso, barbeiro):
        espera_id = a.get("id")
        if not db.aceita_mensagens(a["telefone"]) or db.eh_sem_bot(a["telefone"]):
            # Não quer mensagem: tira da fila sem spam em cancelamentos futuros.
            if espera_id is not None:
                agenda.marcar_lista_espera_avisado(espera_id)
            continue
        dia = agenda.ler_data(a["data"])
        horarios = ", ".join(a.get("horarios") or [])
        fallback = (
            f"Opa! Abriu vaga {agenda.DIAS_SEMANA[dia.weekday()]} ({dia.strftime('%d/%m')}) "
            f"pra {a['servico'].lower()}: {horarios}. Quer que eu reserve algum?"
        )
        txt = fallback
        try:
            from barbearia import autonomia
            # Sem campo dedicado na UI: humaniza com o tom da casa (estilo IA + fallback fixo).
            txt = autonomia.montar_aviso(
                estilo="ia",
                modelo=(
                    "Opa! Abriu vaga {dia_semana} ({data}) pra {servico}: {hora}. "
                    "Quer que eu reserve algum?"
                ),
                tarefa=(
                    "Avisar cliente da lista de espera que abriu vaga e oferecer reservar horário."
                ),
                nome=((db.obter_cliente(a["telefone"]) or {}).get("nome") or "").split(" ")[0]
                or "cliente",
                dia_semana=agenda.DIAS_SEMANA[dia.weekday()],
                data=dia.strftime("%d/%m"),
                servico=(a.get("servico") or "").lower(),
                hora=horarios,
                barbeiro=barbeiro or "",
            ) or fallback
        except Exception:  # noqa: BLE001
            txt = fallback
        try:
            enviar(a["telefone"], txt)
        except Exception:  # noqa: BLE001
            log.exception(
                "Falha ao enviar aviso de lista de espera para %s (id=%s); mantém avisado=0",
                a.get("telefone"), espera_id,
            )
            continue
        if espera_id is not None:
            agenda.marcar_lista_espera_avisado(espera_id)


def _id_agendamento(valor, telefone) -> int:
    """Aceita 12, "12", "#12"; sem id e com 1 horário só, usa esse."""
    txt = str(valor if valor is not None else "").strip().lstrip("#")
    if txt.isdigit():
        return int(txt)
    futuros = agenda.agendamentos_futuros(telefone)
    if len(futuros) == 1:
        return int(futuros[0]["id"])
    if not futuros:
        raise agenda.ErroAgenda("Esse cliente não tem horário marcado.")
    raise agenda.ErroAgenda(
        "Ele tem mais de um horário: pergunte qual (use os ids de meus_agendamentos)."
    )


# ---------- confirmação no servidor ----------
# Cancelar e apagar dados não têm volta. A IA só consegue executar se o cliente acabou
# de responder "sim" a uma pergunta de confirmação do bot — não depende de ela obedecer o prompt.
_ACOES_COM_CONFIRMACAO = {"cancelar_agendamento", "apagar_meus_dados"}
_turno: dict[str, tuple[str, str]] = {}  # telefone -> (mensagem atual, última fala do bot)
_RX_PERGUNTA_CONFIRMA = re.compile(
    r"\?.*$|confirm|certeza|cancel|apag", re.IGNORECASE | re.DOTALL,
)
_AFIRMA = {
    "sim", "s", "pode", "isso", "mesmo", "confirmo", "confirma", "confirmado", "ok", "okay", "claro",
    "certeza", "com", "positivo", "uhum", "aham", "fechado", "fechou", "cancela", "cancele", "cancelar",
    "apaga", "apague", "apagar", "blz", "beleza", "ta", "bora",
}


def _norm(txt: str) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKD", (txt or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9 ]", " ", t).strip()


def e_confirmacao(texto: str) -> bool:
    t = " ".join(_norm(texto).split())
    if not t or re.search(r"\bnao\b|\bnunca\b|\bdepois\b|\bmanter\b", t):
        return False
    palavras = t.split()
    # só vale se TODAS as palavras forem de concordância ("sim pode cancelar"); "quero cancelar" não vale
    return len(palavras) <= 4 and all(p in _AFIRMA for p in palavras)


def iniciar_turno(telefone: str, mensagem: str, ultima_fala_bot: str) -> None:
    _turno[telefone] = (mensagem or "", ultima_fala_bot or "")


def encerrar_turno(telefone: str) -> None:
    _turno.pop(telefone, None)


def _falta_confirmar(nome: str, telefone: str) -> dict | None:
    """None = pode executar. Fora de um atendimento (painel/testes/dono) não bloqueia."""
    if nome not in _ACOES_COM_CONFIRMACAO or telefone not in _turno:
        return None
    mensagem, ultima = _turno[telefone]
    perguntou = bool(ultima) and "?" in ultima and bool(_RX_PERGUNTA_CONFIRMA.search(ultima))
    if perguntou and e_confirmacao(mensagem):
        return None
    return {
        "ok": False,
        "erro": "NÃO executado: o cliente ainda não confirmou. Pergunte 'Confirma?' deixando claro "
                "o que será feito e espere ele responder sim.",
        "aguardando_confirmacao": True,
    }


# ---------- confirmação do horário antes de marcar ----------
# Marcar/remarcar só roda se o bot acabou de PROPOR aquele horário (uma única hora na pergunta)
# e o cliente respondeu que sim. Escolher a hora ("14h") ainda não é confirmar: o bot tem que
# repetir o pacote e perguntar "posso marcar?". Vale mesmo se a IA ignorar o prompt.
_ACOES_HORARIO = {"agendar", "remarcar_agendamento"}
_RX_HORA = re.compile(r"\b([01]?\d|2[0-3])(?::([0-5]\d)|h([0-5]\d)?)\b", re.IGNORECASE)
_AFIRMA_MARCAR = {
    "sim", "s", "pode", "isso", "ok", "okay", "claro", "confirmo", "confirma", "confirmado", "fechado",
    "fechou", "beleza", "blz", "bora", "show", "perfeito", "combinado", "marca", "marque", "marcar",
    "certo", "uhum", "aham", "positivo", "quero", "vamos", "manda", "fecha", "fecho", "isso mesmo",
}
_RECUSA_MARCAR = re.compile(r"\bnao\b|\boutro\b|\boutra\b|\bmudar\b|\btrocar\b|\bdepois\b|\bmas\b|\bsera\b")


def _horas_em(texto: str) -> set[str]:
    return {f"{int(h):02d}:{(m or m2 or '00')}" for h, m, m2 in _RX_HORA.findall(texto or "")}


def e_confirmacao_horario(texto: str, hora: str) -> bool:
    """'sim', 'pode', 'sim pode marcar', 'pode ser às 14:00'. Não vale 'quero 15h', 'não' nem pergunta."""
    t = " ".join(_norm(texto).split())
    if not t or "?" in (texto or "") or _RECUSA_MARCAR.search(t):
        return False
    horas = _horas_em(texto)
    if horas and horas != {hora}:
        return False
    palavras = [p for p in t.split() if not _RX_HORA.fullmatch(p)]
    return 0 < len(palavras) <= 7 and palavras[0] in _AFIRMA_MARCAR


def _hora_do_pedido(args: dict) -> str:
    bruta = str(args.get("hora") or args.get("nova_hora") or "")
    achadas = _horas_em(bruta) or ({bruta.strip()} if re.fullmatch(r"\d{2}:\d{2}", bruta.strip()) else set())
    return next(iter(achadas)) if len(achadas) == 1 else ""


def _falta_confirmar_horario(nome: str, args: dict, telefone: str) -> dict | None:
    """None = pode marcar. Fora de um atendimento (painel/testes/dono) não bloqueia."""
    if nome not in _ACOES_HORARIO or telefone not in _turno:
        return None
    mensagem, ultima = _turno[telefone]
    hora = _hora_do_pedido(args if isinstance(args, dict) else {})
    propos = bool(ultima) and "?" in ultima and bool(hora) and _horas_em(ultima) == {hora}
    if propos and e_confirmacao_horario(mensagem, hora):
        return None
    return {
        "ok": False,
        "erro": "NÃO marcado: o cliente ainda não confirmou ESTE horário. Agora, neste turno, "
                "pergunte uma vez, citando serviço, dia, hora (24h) e barbeiro, e o valor se souber: "
                "'Tenho Corte + Barba sábado às 14:00 com o Rafael, R$ 55,00. Posso marcar no seu nome?'. "
                "NÃO diga 'fechado', 'marcado' nem 'agendado' e só chame a ferramenta de novo depois "
                "que o cliente responder que sim.",
        "aguardando_confirmacao": True,
    }


def _sanear_cliente(nome, observacoes):
    """Nome e observações entram no prompt nas próximas conversas: só texto curto e inofensivo."""
    import re as _re
    n = (str(nome).strip() if nome else "")
    if n and not _re.fullmatch(r"[A-Za-zÀ-ÿ' ]{2,40}", n) or len(n.split()) > 4:
        n = ""
    o = _re.sub(r"[\[\]{}<>\r\n\t`]+", " ", str(observacoes or "")).strip()[:120]
    return (n or None), (o or None)


def _nome_do_cliente_ok(telefone: str, nome_cli) -> bool:
    """Evita salvar como nome do cliente o nome de quem ele está chamando (ex.: 'Davi')."""
    if not nome_cli or telefone not in _turno:
        return True  # fora de um atendimento (painel, testes, dono): não interfere
    from barbearia import guardrails
    mensagem, ultima = _turno[telefone]
    salvo = (db.obter_cliente(telefone) or {}).get("nome") or ""
    return guardrails.nome_confirmado_pelo_cliente(str(nome_cli), mensagem, ultima, salvo)


_AVISO_NOME_DA_CASA = (
    "'{n}' é o nome de alguém da barbearia; o cliente provavelmente estava CHAMANDO essa pessoa, "
    "não dizendo o nome dele. Não chame o cliente de {n}. Pergunte com jeito como ELE se chama "
    "(ou se o nome dele também é {n}) e só então continue."
)


def executar(nome, args, telefone, enviar=None, confirmado=False):
    """confirmado=True: quem chama já conferiu o "sim" do cliente (fluxo de respostas prontas)."""
    barrado = _falta_confirmar(nome, telefone)
    if not barrado and not confirmado:
        barrado = _falta_confirmar_horario(nome, args, telefone)
    if barrado:
        return barrado
    """Roda a ferramenta e devolve um dict (que volta para a IA).
    enviar(telefone, texto) é usado para mandar mensagem para outras pessoas
    (dono da barbearia, clientes da lista de espera)."""
    try:
        if nome in SO_DONO:
            from barbearia.atendente import _eh_dono
            if not _eh_dono(telefone):
                return {"erro": "Essa consulta é só para o dono do salão. "
                                "Use ver_horarios_livres para o cliente."}
        args = args if isinstance(args, dict) else {}
        if nome == "resolver_data":
            return agenda.interpretar_data(args.get("quando") or args.get("data") or "")
        if nome == "resolver_hora":
            return agenda.interpretar_hora(args.get("quando") or args.get("hora") or "")
        if nome == "ver_horarios_livres":
            return agenda.horarios_livres(args.get("data"), args.get("servico", ""), args.get("barbeiro"))
        if nome in ("agendar", "remarcar_agendamento"):
            hora_pedida = agenda.ler_lista_horarios(str(args.get("hora") or args.get("nova_hora") or ""))
            if hora_pedida and not agenda.horario_na_grade(None, hora_pedida[0]):
                return {"erro": "Esse horário não está na grade de horários do salão. Chame "
                                "ver_horarios_livres e ofereça só os horários da lista pronta."}
        if nome == "agendar":
            if not _nome_do_cliente_ok(telefone, args.get("nome_cliente")):
                return {"erro": _AVISO_NOME_DA_CASA.format(n=str(args.get("nome_cliente")).strip())}
            r = agenda.agendar(telefone, args.get("nome_cliente"), args.get("data"),
                               args.get("hora"), args.get("servico", ""), args.get("barbeiro"))
            db.salvar_cliente(telefone, nome=args.get("nome_cliente"))
            return r
        if nome == "checar_horario":
            r = agenda.checar_horario_pedido(
                args.get("data"), args.get("hora"), args.get("servico", ""), args.get("barbeiro"),
            )
            # Pré-reserva curta enquanto confirma (evita corrida de horário)
            if isinstance(r, dict) and r.get("livre"):
                barbeiro_livre = next(
                    (b for b, info in (r.get("por_barbeiro") or {}).items() if info.get("livre")),
                    None,
                )
                if barbeiro_livre and r.get("data") and r.get("hora_pedida") and r.get("duracao_min"):
                    try:
                        from datetime import datetime, timedelta
                        ini = datetime.strptime(
                            f"{r['data']} {r['hora_pedida']}", "%Y-%m-%d %H:%M",
                        )
                        fim = ini + timedelta(minutes=int(r["duracao_min"]))
                        db.reservar_horario_temp(
                            telefone, barbeiro_livre,
                            ini.strftime("%Y-%m-%d %H:%M"),
                            fim.strftime("%Y-%m-%d %H:%M"),
                            ttl_seg=180,
                        )
                        r = {**r, "pre_reservado_seg": 180, "barbeiro_pre_reserva": barbeiro_livre}
                    except Exception:  # noqa: BLE001
                        pass
            return r
        if nome == "quem_no_horario":
            return agenda.quem_no_horario(
                args.get("data"), args.get("hora"), args.get("barbeiro"),
            )
        if nome == "agendar_para_cliente":
            from barbearia.atendente import _eh_dono
            if not _eh_dono(telefone):
                return {"erro": "Só o dono cadastrado pode marcar horário para outra pessoa."}
            tel_informado = db.normalizar_telefone(args.get("telefone_cliente") or "")
            tel_cli = tel_informado or db.telefone_ficticio_novo()
            nome_cli = (args.get("nome_cliente") or "").strip()
            if not nome_cli:
                return {"erro": "Informe o nome da pessoa."}
            r = agenda.agendar(
                tel_cli, nome_cli, args.get("data"), args.get("hora"),
                args.get("servico", ""), args.get("barbeiro"),
            )
            if tel_informado:
                db.salvar_cliente(tel_cli, nome=nome_cli)
            return {**r, "telefone_cliente": tel_cli, "nome_cliente": nome_cli}
        if nome == "meus_agendamentos":
            return {"agendamentos": agenda.agendamentos_futuros(telefone)}
        if nome == "cancelar_agendamento":
            r = agenda.cancelar(telefone, _id_agendamento(args.get("id"), telefone))
            if enviar:
                c = r["cancelado"]
                avisar_lista_espera(c["inicio"][:10], c["barbeiro"], enviar)
            return r
        if nome == "remarcar_agendamento":
            r = agenda.remarcar(telefone, _id_agendamento(args.get("id"), telefone), args.get("nova_data"),
                                args.get("nova_hora"), args.get("barbeiro"))
            if enviar:
                avisar_lista_espera(r["antigo"][:10], r["antigo_barbeiro"], enviar)
            return r
        if nome == "entrar_lista_espera":
            return agenda.entrar_lista_espera(telefone, args.get("data"), args.get("servico", ""),
                                              args.get("barbeiro"))
        if nome == "ver_tabela_servicos":
            tabela = [
                {"servico": n, "preco": p, "minutos": m}
                for n, (p, m) in db.listar_servicos().items()
            ]
            return {"servicos": tabela, "texto": db.tabela_servicos_texto()}
        if nome == "ver_fidelidade":
            return agenda.fidelidade(telefone)
        if nome == "lembrar_cliente":
            barbeiro = args.get("barbeiro_preferido")
            if barbeiro:
                barbeiro = agenda.achar_barbeiro(barbeiro)
            nome_ok, obs_ok = _sanear_cliente(args.get("nome"), args.get("observacoes"))
            aviso_nome = None
            if nome_ok and not _nome_do_cliente_ok(telefone, nome_ok):
                aviso_nome = _AVISO_NOME_DA_CASA.format(n=nome_ok)
                nome_ok = None  # não grava o nome errado; o resto (barbeiro, observação) segue
            db.salvar_cliente(telefone, nome_ok, barbeiro, obs_ok)
            return {"ok": True, "aviso": aviso_nome} if aviso_nome else {"ok": True}
        if nome == "registrar_avaliacao":
            r = agenda.registrar_avaliacao(telefone, args.get("nota"), args.get("comentario"))
            from barbearia.atendente import telefone_dono
            dono = telefone_dono()
            if enviar and dono and r["nota"] <= 3:
                enviar(dono, f"⚠️ Avaliação {r['nota']}/5 para {r['barbeiro']} (cliente {telefone}): "
                             f"{args.get('comentario') or 'sem comentário'}")
            return r
        if nome == "preferencia_mensagens":
            db.definir_aceita_mensagens(telefone, bool(args.get("aceita")))
            return {"ok": True, "aceita_mensagens": bool(args.get("aceita"))}
        if nome == "apagar_meus_dados":
            cancelados = 0
            for ag in agenda.agendamentos_futuros(telefone):
                agenda.cancelar(telefone, ag["id"])
                cancelados += 1
            db.apagar_dados_cliente(telefone)
            return {"ok": True, "horarios_cancelados": cancelados}
        if nome == "chamar_atendente_humano":
            db.pausar_bot(telefone, time.time() + PAUSA_HUMANO_HORAS * 3600)
            from barbearia.atendente import telefone_dono
            dono = telefone_dono()
            if enviar and dono:
                enviar(dono, f"🔔 {db.nome_salao()}: cliente {telefone} precisa de atendimento. "
                            f"Motivo: {args.get('motivo')}")
            return {"ok": True, "info": "Um atendente vai assumir. Avise o cliente de forma natural."}
        return {"erro": f"Ferramenta desconhecida: {nome}"}
    except agenda.ErroAgenda as e:
        return {"erro": str(e)}
    except (TypeError, ValueError) as e:
        return {"erro": f"Parâmetro inválido: {e}"}
    except Exception:  # noqa: BLE001
        # Nunca deixa uma falha interna derrubar a conversa: a IA recebe o erro
        # e oferece outra saída ao cliente em vez de ficar muda.
        import logging
        logging.getLogger(__name__).exception("Ferramenta %s falhou (%s)", nome, telefone)
        return {"erro": "Não consegui concluir agora. Ofereça tentar de novo ou outra opção, "
                        "sem dizer que o sistema falhou."}
