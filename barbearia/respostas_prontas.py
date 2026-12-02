"""Respostas prontas humanizadas quando o Gemini falha — por intenção do turno."""
from __future__ import annotations

import random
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

    if cota:
        return random.choice([
            f"Tô com bastante movimento agora{s}. Me manda de novo em alguns minutos que eu te atendo na hora, beleza?",
            f"Agora tá bem cheio por aqui{s}. Me chama de novo daqui a pouco que eu fecho contigo.",
        ])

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
            f"E aí{s}! Tudo bem? Sou o {config.NOME_ATENDENTE}.{extra} Quer marcar, ver preço ou outra dúvida?",
            f"Opa{s}! Beleza? Sou o {config.NOME_ATENDENTE} da {db.nome_salao()}. Em que eu te ajudo?",
        ])

    # geral / desconhecido — ainda tenta ser útil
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
