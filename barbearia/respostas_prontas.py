"""Respostas prontas humanizadas quando o Gemini falha — por intenção do turno."""
from __future__ import annotations

import random
import re
import threading
import time
from typing import Any

import config
from barbearia import agenda, contexto_conversa, db, ferramentas, humanizar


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
    with _trava_rasc:
        r = _rascunhos.get(_chave(telefone))
        if r and r.get("expira", 0) > time.time():
            return dict(r)
        _rascunhos.pop(_chave(telefone), None)
    return {}


def _guardar_rascunho(telefone: str | None, **campos: Any) -> None:
    if not telefone:
        return
    with _trava_rasc:
        atual = _rascunhos.get(_chave(telefone)) or {}
        if atual.get("expira", 0) <= time.time():
            atual = {}
        atual.update({k: v for k, v in campos.items()})
        atual["expira"] = time.time() + RASCUNHO_TTL_SEG
        _rascunhos[_chave(telefone)] = atual


def limpar_rascunho(telefone: str | None) -> None:
    with _trava_rasc:
        _rascunhos.pop(_chave(telefone), None)


def _curto(texto: str) -> str:
    t = contexto_conversa._sem_acento(texto or "")
    return re.sub(r"[^a-z0-9 ]", "", t).strip()


def _parece_nome(texto: str) -> str | None:
    """'João', 'é o Pedro', 'meu nome é Ana Paula' → nome; frases comuns → None."""
    t = (texto or "").strip()
    m = re.match(r"(?i)^(?:meu nome (?:é|e)|me chamo|sou o|sou a|sou|é o|é a|aqui é o|aqui é a)\s+(.+)$", t)
    if m:
        t = m.group(1)
    t = re.sub(r"[.!,]+$", "", t).strip()
    if not re.fullmatch(r"[A-Za-zÀ-ÿ' ]{2,40}", t) or len(t.split()) > 4:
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


def _fechar_marcacao(telefone: str, nome: str, rasc: dict, s: str) -> str:
    r = ferramentas.executar("agendar", {
        "nome_cliente": nome, "data": rasc["data"], "hora": rasc["hora"],
        "servico": rasc["servico"], "barbeiro": rasc.get("barbeiro_vaga"),
    }, telefone)
    if r.get("ok"):
        limpar_rascunho(telefone)
        end = (db.endereco() or "").strip()
        info = agenda.interpretar_data(r["data"])
        pend = " Fica aguardando a confirmação do salão, já te aviso." if r.get(
            "aguarda_aprovacao") else ""
        txt = (f"Fechado{s}! {r['servico']} {_dia_txt(info)} às {r['hora']} "
               f"com o {r['barbeiro']}.{pend}")
        return txt + (f"\n\n📍 {end}" if end else "")
    _guardar_rascunho(telefone, hora=None, barbeiro_vaga=None, proposta=False)
    erro = str(r.get("erro") or "")
    if "já tem" in erro:
        return f"Você já tem um horário nesse período{s}. Quer trocar ele de horário?"
    return (f"Esse horário acabou de ser preenchido{s}. "
            "Me fala outro horário que eu vejo pra você?")


def _marcar_com_agenda(
    telefone: str | None, nome: str | None, servico: str | None, quando: str | None,
    hora: str | None, barbeiro: str | None, s: str,
) -> str | None:
    """Consulta a agenda real e oferece/propõe horário. None = faltam dados."""
    if not (servico and quando):
        return None
    try:
        info = agenda.interpretar_data(quando)
    except agenda.ErroAgenda as e:
        return f"{e}".replace("Pergunte para qual dia a partir de hoje.", "Pra qual dia você quer?")
    if not info.get("aberto"):
        return f"{_dia_txt(info).capitalize()} a gente não abre{s}. Quer ver outro dia?"
    try:
        livres = agenda.horarios_livres(info["data"], servico, barbeiro)
    except agenda.ErroAgenda as e:
        return f"{e} Quer tentar outro dia{s}?"
    lpb = livres.get("livres_por_barbeiro") or {}
    if livres.get("fechado") or not any(lpb.values()):
        extra = f" com o {barbeiro}" if barbeiro else ""
        msg = livres.get("mensagem") if not lpb else ""
        if msg and "folga" in msg:
            return f"{msg} Quer com outro barbeiro ou outro dia{s}?"
        return (f"Pra {_dia_txt(info)} não sobrou vaga de {servico.lower()}{extra}{s}. "
                "Quer que eu veja outro dia?")
    todas = sorted({h for hs in lpb.values() for h in hs}, key=_min)
    _guardar_rascunho(telefone, servico=servico, quando=quando, data=info["data"],
                      barbeiro=barbeiro, hora=None, proposta=False)
    if hora:
        com_vaga = [b for b, hs in lpb.items() if hora in hs]
        if com_vaga:
            b = barbeiro if barbeiro in com_vaga else com_vaga[0]
            _guardar_rascunho(telefone, hora=hora, barbeiro_vaga=b, proposta=True,
                              aguardando_nome=not nome)
            if not nome:
                return (f"Tenho {servico.lower()} {_dia_txt(info)} às {hora} com o {b}{s}. "
                        "Me fala seu nome que eu já deixo marcado?")
            return (f"Tenho {servico.lower()} {_dia_txt(info)} às {hora} com o {b}. "
                    f"Posso marcar no seu nome{s}?")
        perto = sorted(todas, key=lambda h: abs(_min(h) - _min(hora)))[:3]
        perto.sort(key=_min)
        return (f"Às {hora} já está ocupado{s}. Tenho {', '.join(perto[:-1])} ou {perto[-1]}. "
                "Qual fica melhor?" if len(perto) > 1 else
                f"Às {hora} já está ocupado{s}. O mais perto é {perto[0]}. Serve?")
    opcoes = _escolher_tres(todas)
    if len(opcoes) == 1:
        return f"Pra {_dia_txt(info)} só tenho {opcoes[0]}{s}. Serve pra você?"
    return (f"Pra {_dia_txt(info)} tenho {', '.join(opcoes[:-1])} ou {opcoes[-1]} "
            f"({servico.lower()}). Qual prefere{s}?")


def _nome_ia() -> str:
    try:
        from barbearia import persona
        return persona._nome_assistente()
    except Exception:  # noqa: BLE001
        return config.NOME_ATENDENTE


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
            return random.choice([
                f"Opa{s}, por aqui não consigo ouvir áudio. Me escreve rapidinho o que você precisa?",
                f"Não consigo abrir áudio aqui{s} 😅 Me manda por escrito que eu já resolvo.",
            ])
        if "localização" in texto:
            end = (db.endereco() or "").strip()
            return f"A gente fica em {end}{s}. Quer marcar um horário?" if end else \
                f"Recebi{s}! Quer marcar um horário?"
        return f"Recebi{s}! Me fala por escrito o que você precisa que eu te ajudo."

    # Marcação em andamento (feita por este modo reserva): continua de onde parou
    rasc = rascunho(telefone)
    curto = _curto(texto)
    if rasc and telefone:
        if rasc.get("proposta") and rasc.get("hora"):
            nome_dito = _parece_nome(texto) if rasc.get("aguardando_nome") else None
            if nome_dito:
                db.salvar_cliente(telefone, nome=nome_dito)
                return _fechar_marcacao(telefone, nome_dito, rasc, _saud(nome_dito))
            if curto in _SIM:
                if nome:
                    return _fechar_marcacao(telefone, cliente.get("nome") or nome, rasc, s)
                _guardar_rascunho(telefone, aguardando_nome=True)
                return "Beleza! Me fala seu nome que eu já deixo marcado?"
            if curto in _NAO:
                _guardar_rascunho(telefone, hora=None, proposta=False)
                return f"Tranquilo{s}. Prefere outro horário ou outro dia?"
        if intencao in ("geral", "marcar") or hora or quando:
            servico = servico or rasc.get("servico")
            quando = quando or rasc.get("quando")
            barbeiro = barbeiro or rasc.get("barbeiro")
            if intencao == "geral" and (servico or quando or hora):
                intencao = "marcar"

    if intencao == "preco":
        tabela = _tabela()
        return random.choice([
            f"Olha os valores{s}:\n{tabela}\n\nQuer marcar algum?",
            f"Tabela atual{s}:\n{tabela}\n\nSe quiser, eu já vejo um horário pra você.",
        ])

    if intencao == "endereco":
        end = (db.endereco() or "").strip() or (config.ENDERECO or "").strip()
        if end:
            return random.choice([
                f"A gente fica em {end}{s}. Quer que eu marque um horário?",
                f"Endereço{s}: {end}\nSe quiser vir, é só falar o dia.",
            ])

    if intencao == "funcionamento":
        corpo = contexto_conversa._texto_funcionamento()
        return random.choice([
            f"Horário da casa{s}:\n{corpo}\n\nQuer marcar em algum desses dias?",
            f"Funcionamos assim{s}:\n{corpo}",
        ])

    if intencao == "pagamento":
        pag = (getattr(config, "FORMAS_PAGAMENTO", "") or "").strip() or "Pix, dinheiro e cartão"
        return random.choice([
            f"Aceitamos {pag}{s}. Quer marcar?",
            f"Formas de pagamento{s}: {pag}.",
        ])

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
        return (
            f"A cada {meta} atendimentos você ganha {brinde}.{extra}\n"
            f"Quer marcar um horário{s}?"
        ).strip()

    if intencao == "consultar":
        if pendentes:
            p = pendentes[0]
            return (
                f"Você tem {p['servico']} com {p['barbeiro']} "
                f"{p['dia_semana']} {p['data']} às {p['hora']}{s}. "
                f"Quer remarcar ou cancelar?"
            )
        return random.choice([
            f"Não achei horário marcado no seu nome{s}. Quer que eu marque um?",
            f"Por aqui não tem nada marcado pra você{s}. Vamos agendar?",
        ])

    if intencao == "cancelar":
        if pendentes:
            p = pendentes[0]
            return (
                f"Você tem {p['servico']} com {p['barbeiro']} "
                f"{p['dia_semana']} {p['data']} às {p['hora']}. "
                f"É esse que quer cancelar{s}? Confirma com um sim."
            )
        return f"Não achei horário pra cancelar{s}. Quer marcar um novo?"

    if intencao == "remarcar":
        if pendentes:
            p = pendentes[0]
            return (
                f"Seu horário atual: {p['servico']} com {p['barbeiro']} "
                f"{p['dia_semana']} {p['data']} às {p['hora']}. "
                f"Pra qual dia você quer mudar{s}?"
            )
        return f"Não achei marcação pra remarcar{s}. Quer agendar do zero?"

    if intencao == "humano":
        return random.choice([
            f"Beleza{s}, vou te passar pra alguém da equipe. Um minutinho.",
            f"Fechado{s}. Já chamo um atendente humano pra te ajudar.",
        ])

    if intencao == "fork_ambiguo":
        return random.choice([
            f"Só pra eu não te confundir{s}: você quer ver a tabela de preços ou já marcar o horário?",
            f"Me diz qual das duas{s}: preços ou marcar?",
        ])

    if intencao == "horario_ambiguo":
        return random.choice([
            f"Qual dos horários você prefere{s}? Me fala o que ficou melhor.",
            f"Me confirma qual horário{s} — o primeiro ou o segundo que eu te passei?",
        ])

    if intencao == "marcar":
        real = _marcar_com_agenda(telefone, nome, servico, quando, hora, barbeiro, s)
        if real:
            return real
        if telefone and (servico or quando or barbeiro):
            _guardar_rascunho(telefone, servico=servico, quando=quando, barbeiro=barbeiro)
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
            return (
                f"Beleza{s}, anotei {resumo}. "
                f"Me fala só {' e '.join(falta)} que eu fecho pra você."
            )
        if falta:
            return random.choice([
                f"Vamos marcar{s}. Me fala {' e '.join(falta)}.",
                f"Fechado{s}. Pra eu achar vaga, preciso de {' / '.join(falta)}.",
            ])
        return (
            f"Fechado{s}: {resumo}. "
            f"Me confirma com um sim que eu verifico se tá livre e já marco."
        )

    if intencao == "saudacao":
        if pendentes:
            p = pendentes[0]
            return (
                f"E aí{s}! Tudo certo? Lembrando: você tem {p['servico']} "
                f"{p['dia_semana']} às {p['hora']}. Quer marcar outra coisa ou só tirar dúvida?"
            )
        equipe = _equipe()
        extra = f" Aqui atendem {equipe}." if equipe else ""
        return random.choice([
            f"E aí{s}! Tudo bem? Sou o {_nome_ia()}.{extra} Quer marcar, ver preço ou outra dúvida?",
            f"Opa{s}! Beleza? Sou o {_nome_ia()} da {db.nome_salao()}. Em que eu te ajudo?",
        ])

    # geral / desconhecido — ainda tenta ser útil
    if cota and not (servico or quando or hora):
        return random.choice([
            f"Tô com bastante movimento agora{s}. Me fala o serviço e o dia que eu vejo os "
            "horários pra você.",
            f"Opa{s}! Quer marcar? Me diz o serviço e o dia que eu te passo os horários livres.",
        ])
    if servico or quando or hora:
        return montar(
            texto,
            pacote={**pacote, "intencao": "marcar", "servico": servico,
                    "barbeiro": barbeiro, "quando": quando, "hora": hora, "nome": nome},
            cliente=cliente,
            pendentes=pendentes,
            telefone=telefone,
        )

    return random.choice(humanizar.SEM_IA)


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
