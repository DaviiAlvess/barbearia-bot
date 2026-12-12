"""Autonomia do dono: flags Automático/Manual e textos configuráveis.

Tudo vive em `configuracoes` (JSON por chave) + tabelas auxiliares.
Padrões seguros: IA responde quem manda mensagem; disparos frios OFF
(lembrete/pós/follow-up/lista de espera) até o dono ligar no painel.
"""
from __future__ import annotations

import contextlib
import json
import re
from copy import deepcopy
from datetime import timedelta
from typing import Any

import config
from barbearia import agenda, db

# Presets de personalidade (primeiro nível no painel). "custom" = tom livre.
PERSONALIDADES: dict[str, dict[str, Any]] = {
    "parceiro": {
        "rotulo": "Parceiro da casa",
        "dica": "Leve, direto, sem firula. O clássico de barbearia.",
        "tom": "parceiro de barbearia: simpático, firme, leve, resolve sem enrolação",
        "formalidade": "leve",
        "usar_emoji": True,
        "tamanho_resposta": "curta",
    },
    "descontraido": {
        "rotulo": "Descontraído",
        "dica": "Mais papo, humor leve, pode usar emoji.",
        "tom": "descontraído e próximo: humor leve, fala como amigo, sem perder o foco em marcar",
        "formalidade": "leve",
        "usar_emoji": True,
        "tamanho_resposta": "media",
    },
    "profissional": {
        "rotulo": "Profissional",
        "dica": "Objetivo e educado, sem gíria.",
        "tom": "profissional e objetivo: educado, claro, sem gíria nem enrolação",
        "formalidade": "respeitoso",
        "usar_emoji": False,
        "tamanho_resposta": "media",
    },
    "vip": {
        "rotulo": "Atendimento VIP",
        "dica": "Acolhedor, premium, linguagem mais fina.",
        "tom": "atendimento VIP: acolhedor, cuidadoso, linguagem refinada sem ser frio",
        "formalidade": "respeitoso",
        "usar_emoji": False,
        "tamanho_resposta": "completa",
    },
    "custom": {
        "rotulo": "Personalizado",
        "dica": "Você escreve o tom do jeito que quiser.",
        "tom": None,
        "formalidade": "equilibrado",
        "usar_emoji": True,
        "tamanho_resposta": "media",
    },
}

# ---------- defaults ----------
_IA = {
    "modo": "automatico",  # automatico | manual (pausa IA no WhatsApp)
    "conhecimento": "",
    "tom": PERSONALIDADES["parceiro"]["tom"],
    "personalidade": "parceiro",  # chave em PERSONALIDADES
    "formalidade": "leve",  # leve | equilibrado | respeitoso
    "usar_emoji": True,
    "tamanho_resposta": "curta",  # curta | media | completa
    "nome_assistente": "",  # opcional: como a IA se apresenta
    # Personalidade criada pelo salão (vale com "Personalizado")
    "apresentacao": "",  # como cumprimenta no primeiro oi; aceita {nome} {periodo} {salao} {ia}
    "palavras_usar": "",  # expressões da casa, separadas por vírgula
    "palavras_evitar": "",  # nunca dizer, separadas por vírgula
    "exemplos_frases": "",  # uma frase por linha, do jeito que o dono fala
    "instrucoes_extras": "",
    "confirmacao": "automatica",  # automatica | manual (pendente no painel)
    "pausa_ao_responder_min": 30,  # IA pausa o número se o dono responder no zap
    "calar_pessoal": True,  # conversa pessoal (escola, família…): o bot se cala e avisa o dono
    "horarios": {},  # {"0": null|"09:00-19:00", ...} vazio = usa config.py
}

_LEMBRETE = {
    "modo": "manual",  # automatico | manual  (quando manda) — padrão: só na Agenda
    "estilo": "ia",  # ia | fixo  (como escreve o texto)
    "antecedencia_min": 120,
    "modelo": (
        "Fala {nome}! Lembrete: {servico} com {barbeiro} "
        "{dia_semana} {data} às {hora}. Te espero ✂️"
    ),
    "incluir_endereco": True,
    "maps_url": "",
}

_FILA = {
    "estilo": "ia",
    "avisar_espera": False,  # lista de espera: OFF até o dono ligar
    "modelo_proximo": (
        "Fala {nome}, liberei aqui mais cedo! Se quiser já pode encostar "
        "pro seu {servico} com {barbeiro}."
    ),
    "modelo_atraso": (
        "Fala {nome}, deu uma enrolada aqui. Seu horário com {barbeiro} "
        "deve rodar uns {atraso_min} min. Qualquer coisa te aviso."
    ),
}

_FOLLOWUP = {
    "modo": "off",  # off | automatico — cobrir conversa parada; padrão OFF
}

_CAMPANHAS = {
    "ativo": False,  # desligado por padrão: o dono liga em /campanhas
}

_ATENDIMENTO = {
    # Quando o bot responde. Por padrão: sempre (24/7), sem pausa.
    "pausado_ate": "",       # ISO "YYYY-MM-DDTHH:MM": até lá o bot fica em silêncio
    "usar_horario": False,   # True = só responde dentro de 'por_dia'
    "por_dia": {},           # {"0".."6": "HH:MM-HH:MM" ou "" (dia desligado)}; vazio = dia ligado 24h
}

_RETENCAO = {
    "modo": "manual",  # automatico | manual | off
    "estilo": "ia",
    "dias_sem_corte": 20,
    "modelo": (
        "Fala {nome}! Faz um tempinho que você não aparece na {salao}. "
        "Quer que eu veja um horário pra você?"
    ),
}

_POS = {
    "modo": "off",  # automatico | manual | off — padrão: não pede avaliação sozinho
    "estilo": "ia",
    "minutos_apos": 30,
    "modelo": (
        "Valeu pela preferência, {nome}! De 1 a 5, que nota você dá pro atendimento? "
        "Se quiser, avalia também no Google: {link_google}"
    ),
    "link_google": "",
}

_FALTA = {
    "estilo": "ia",
    "exigir_confirmacao_apos": 2,
    "modelo": (
        "Fala {nome}, sentimos sua falta no horário de hoje. "
        "Aconteceu algo? Se quiser, a gente remarca por aqui."
    ),
}

_CLUBE = {
    "ativo": False,
    "cobranca_modo": "manual",  # automatico | manual
    "estilo": "ia",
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


_TOM_PADRAO_ANTIGO = "simpático, firme, leve, resolve sem enrolação"


def _alinhar_personalidade(cfg: dict[str, Any]) -> dict[str, Any]:
    """Se o tom salvo não bate com o preset, trata como Personalizado.

    Configs antigas (antes dos presets) não tinham a chave `personalidade` e
    caíam no default "parceiro" — isso mentia na UI e, ao salvar, destruía o tom.
    """
    pers = str(cfg.get("personalidade") or "parceiro").strip().lower()
    if pers not in PERSONALIDADES:
        pers = "custom"
    tom = str(cfg.get("tom") or "").strip()
    if pers != "custom":
        preset_tom = str(PERSONALIDADES[pers].get("tom") or "").strip()
        # tom padrão antigo (antes dos presets) não é personalização do dono
        if tom == _TOM_PADRAO_ANTIGO:
            tom = preset_tom
            cfg["tom"] = preset_tom
        if tom and preset_tom and tom != preset_tom:
            pers = "custom"
    cfg["personalidade"] = pers
    return cfg


def ia() -> dict[str, Any]:
    return _alinhar_personalidade(_load("autonomia_ia", _IA))


def salvar_ia(dados: dict[str, Any]) -> dict[str, Any]:
    atual = ia()
    for k in _IA:
        if k in dados:
            atual[k] = dados[k]
    if atual.get("modo") not in ("automatico", "manual"):
        atual["modo"] = "automatico"
    if atual.get("confirmacao") not in ("automatica", "manual"):
        atual["confirmacao"] = "automatica"
    pers = str(atual.get("personalidade") or "parceiro").strip().lower()
    if pers not in PERSONALIDADES:
        pers = "custom"
    atual["personalidade"] = pers
    preset = PERSONALIDADES[pers]
    if pers != "custom" and preset.get("tom"):
        preset_tom = str(preset.get("tom") or "").strip()
        tom_atual = str(atual.get("tom") or "").strip()
        # Só promove a Personalizado se o form/API mandou `tom` diferente do preset.
        # Troca só de personalidade (sem `tom` em dados) aplica o texto do preset.
        # Evita apagar tom legado quando a UI ainda manda "parceiro" + tom custom.
        if "tom" in dados and tom_atual and preset_tom and tom_atual != preset_tom:
            pers = "custom"
            atual["personalidade"] = "custom"
        else:
            # Preset manda no tom. Chips (formalidade/emoji/tamanho) vêm do form
            # (a UI sincroniza ao clicar no preset) ou do próprio preset se omitidos.
            atual["tom"] = preset["tom"]
            if "formalidade" not in dados:
                atual["formalidade"] = preset.get("formalidade") or "leve"
            if "usar_emoji" not in dados:
                atual["usar_emoji"] = bool(preset.get("usar_emoji"))
            if "tamanho_resposta" not in dados:
                atual["tamanho_resposta"] = preset.get("tamanho_resposta") or "curta"
    if atual.get("formalidade") not in ("leve", "equilibrado", "respeitoso"):
        atual["formalidade"] = "leve"
    if atual.get("tamanho_resposta") not in ("curta", "media", "completa"):
        atual["tamanho_resposta"] = "curta"
    atual["usar_emoji"] = bool(atual.get("usar_emoji"))
    atual["nome_assistente"] = str(atual.get("nome_assistente") or "").strip()[:40]
    atual["tom"] = str(atual.get("tom") or "").strip()[:500]
    try:
        atual["pausa_ao_responder_min"] = max(0, min(int(atual.get("pausa_ao_responder_min") or 0), 240))
    except (TypeError, ValueError):
        atual["pausa_ao_responder_min"] = 30
    _save("autonomia_ia", atual)
    return atual


def lembrete() -> dict[str, Any]:
    return _load("autonomia_lembrete", _LEMBRETE)


def _estilo_ok(valor: Any) -> str:
    return "fixo" if str(valor or "").strip().lower() == "fixo" else "ia"


def salvar_lembrete(dados: dict[str, Any]) -> dict[str, Any]:
    atual = lembrete()
    for k in _LEMBRETE:
        if k in dados:
            atual[k] = dados[k]
    if atual.get("modo") not in ("automatico", "manual"):
        atual["modo"] = "manual"
    atual["estilo"] = _estilo_ok(atual.get("estilo"))
    try:
        atual["antecedencia_min"] = max(5, min(int(atual.get("antecedencia_min") or 120), 24 * 60))
    except (TypeError, ValueError):
        atual["antecedencia_min"] = 120
    atual["incluir_endereco"] = bool(atual.get("incluir_endereco"))
    _save("autonomia_lembrete", atual)
    return atual


def fila() -> dict[str, Any]:
    atual = _load("autonomia_fila", _FILA)
    atual["avisar_espera"] = bool(atual.get("avisar_espera"))
    return atual


def salvar_fila(dados: dict[str, Any]) -> dict[str, Any]:
    atual = fila()
    for k in _FILA:
        if k in dados:
            atual[k] = dados[k]
    atual["estilo"] = _estilo_ok(atual.get("estilo"))
    atual["avisar_espera"] = bool(atual.get("avisar_espera"))
    _save("autonomia_fila", atual)
    return atual


def followup() -> dict[str, Any]:
    atual = _load("autonomia_followup", _FOLLOWUP)
    if atual.get("modo") not in ("off", "automatico"):
        atual["modo"] = "off"
    return atual


def salvar_followup(dados: dict[str, Any]) -> dict[str, Any]:
    atual = followup()
    for k in _FOLLOWUP:
        if k in dados:
            atual[k] = dados[k]
    if atual.get("modo") not in ("off", "automatico"):
        atual["modo"] = "off"
    _save("autonomia_followup", atual)
    return atual


def campanhas() -> dict[str, Any]:
    return _load("autonomia_campanhas", _CAMPANHAS)


def salvar_campanhas(ativo: bool) -> dict[str, Any]:
    atual = {"ativo": bool(ativo)}
    _save("autonomia_campanhas", atual)
    return atual


def followup_automatico() -> bool:
    return followup().get("modo") == "automatico"


def avisar_lista_espera_ligado() -> bool:
    return bool(fila().get("avisar_espera"))


def retencao() -> dict[str, Any]:
    return _load("autonomia_retencao", _RETENCAO)


def salvar_retencao(dados: dict[str, Any]) -> dict[str, Any]:
    atual = retencao()
    for k in _RETENCAO:
        if k in dados:
            atual[k] = dados[k]
    if atual.get("modo") not in ("automatico", "manual", "off"):
        atual["modo"] = "manual"
    atual["estilo"] = _estilo_ok(atual.get("estilo"))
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
        atual["modo"] = "off"
    atual["estilo"] = _estilo_ok(atual.get("estilo"))
    try:
        atual["minutos_apos"] = max(5, min(int(atual.get("minutos_apos") or 30), 24 * 60))
    except (TypeError, ValueError):
        atual["minutos_apos"] = 30
    _save("autonomia_pos", atual)
    return atual


def garantir_disparos_seguros() -> bool:
    """Uma vez por salão: desliga disparos frios herdados (lembrete/pós/follow-up/espera).

    Evita o padrão antigo (lembrete+pós+follow-up ON) explodir mensagens assim que
    o WhatsApp reconecta. O dono religa o que quiser em Automações.
    """
    if (db.obter_config("autonomia_disparos_seguros_v1") or "").strip() == "1":
        return False
    salvar_lembrete({**lembrete(), "modo": "manual"})
    salvar_pos({**pos(), "modo": "off"})
    salvar_followup({"modo": "off"})
    salvar_fila({**fila(), "avisar_espera": False})
    # Retenção também é disparo frio — fica off até o dono ligar.
    salvar_retencao({**retencao(), "modo": "off"})
    # Limpa fila acumulada durante connecting (senão drena spam no open).
    with contextlib.suppress(Exception):
        db.descartar_fila_envio_pendente()
    db.salvar_config("autonomia_disparos_seguros_v1", "1")
    return True


def falta() -> dict[str, Any]:
    return _load("autonomia_falta", _FALTA)


def salvar_falta(dados: dict[str, Any]) -> dict[str, Any]:
    atual = falta()
    for k in _FALTA:
        if k in dados:
            atual[k] = dados[k]
    atual["estilo"] = _estilo_ok(atual.get("estilo"))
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
    atual["estilo"] = _estilo_ok(atual.get("estilo"))
    try:
        atual["dias_antes_cobranca"] = max(0, min(int(atual.get("dias_antes_cobranca") or 0), 14))
    except (TypeError, ValueError):
        atual["dias_antes_cobranca"] = 2
    _save("autonomia_clube", atual)
    return atual


def ia_automatica() -> bool:
    return ia().get("modo") == "automatico"


def atendimento() -> dict[str, Any]:
    return _load("atendimento", _ATENDIMENTO)


def salvar_atendimento(dados: dict[str, Any]) -> dict[str, Any]:
    atual = atendimento()
    for k in _ATENDIMENTO:
        if k in dados:
            atual[k] = dados[k]
    _save("atendimento", atual)
    return atual


def _agora_local():
    from barbearia import agenda
    return agenda.agora()


def pausado_ate_dt():
    """datetime até quando o bot está pausado, ou None."""
    bruto = (atendimento().get("pausado_ate") or "").strip()
    if not bruto:
        return None
    from datetime import datetime
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(bruto, fmt)
        except ValueError:
            continue
    return None


def bot_ativo_agora() -> tuple[bool, str]:
    """(ativo?, motivo). Considera pausa programada e horário por dia da semana."""
    cfg = atendimento()
    agora = _agora_local()
    ate = pausado_ate_dt()
    if ate and agora < ate:
        return False, f"pausado até {ate.strftime('%d/%m %H:%M')}"
    if not cfg.get("usar_horario"):
        return True, ""
    faixa = (cfg.get("por_dia") or {}).get(str(agora.weekday()))
    if faixa is None:
        return True, ""  # dia não configurado = ligado o dia todo
    faixa = (faixa or "").strip()
    if not faixa:
        return False, "fora do horário de atendimento (dia desligado)"
    try:
        ini, fim = [x.strip() for x in faixa.split("-", 1)]
        hhmm = agora.strftime("%H:%M")
        if ini <= hhmm <= fim:
            return True, ""
        return False, f"fora do horário de atendimento ({ini}–{fim})"
    except ValueError:
        return True, ""


def confirmacao_automatica() -> bool:
    return ia().get("confirmacao") != "manual"


def _log_envio(chave: str) -> dict[str, str]:
    bruto = db.obter_config(chave) or "{}"
    try:
        data = json.loads(bruto)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _marcar_envio(chave: str, item_id: str, marca: str) -> None:
    data = _log_envio(chave)
    data[str(item_id)] = marca
    # evita crescer sem limite
    if len(data) > 500:
        for velho in list(data.keys())[: len(data) - 400]:
            data.pop(velho, None)
    db.salvar_config(chave, json.dumps(data, ensure_ascii=False))


def convite_resgate_log() -> dict[str, str]:
    """telefone -> data (ISO) do último convite de retenção (automático ou manual)."""
    return _log_envio("autonomia_retencao_log")


def registrar_convite_resgate(telefone: str) -> None:
    from barbearia import agenda
    _marcar_envio("autonomia_retencao_log", telefone, agenda.agora().date().isoformat())


def convites_retencao_pendentes(
    cliente_ia: Any | None = None,
) -> list[tuple[str, str]]:
    """[(telefone, texto)] para retenção automática (no máx. 1x / ciclo de dias)."""
    cfg = retencao()
    if cfg.get("modo") != "automatico":
        return []
    from barbearia import agenda
    dias = int(cfg.get("dias_sem_corte") or 20)
    hoje = agenda.agora().date().isoformat()
    ja = _log_envio("autonomia_retencao_log")
    saida: list[tuple[str, str]] = []
    for c in agenda.clientes_sumidos(dias):
        tel = c.get("telefone") or ""
        if not tel or not db.aceita_mensagens(tel) or db.eh_sem_bot(tel):
            continue
        if ja.get(tel) == hoje:
            continue
        # não reenvia antes de metade do ciclo
        ultimo = ja.get(tel) or ""
        if ultimo:
            try:
                from datetime import date, timedelta
                if date.fromisoformat(ultimo) + timedelta(days=max(3, dias // 2)) > date.fromisoformat(hoje):
                    continue
            except ValueError:
                pass
        nome = ((c.get("nome") or "").split(" ") or [""])[0] or "cliente"
        txt = montar_aviso(
            estilo=cfg.get("estilo") or "ia",
            modelo=cfg.get("modelo") or "",
            tarefa="Convidar cliente sumido a voltar e marcar horário.",
            cliente_ia=cliente_ia,
            nome=nome,
        )
        if not txt:
            continue
        saida.append((tel, txt))
        _marcar_envio("autonomia_retencao_log", tel, hoje)
        if len(saida) >= 8:  # teto por ciclo do loop
            break
    return saida


def cobrancas_clube_pendentes(
    cliente_ia: Any | None = None,
) -> list[tuple[str, str, int]]:
    """[(telefone, texto, membro_id)] cobranças automáticas do clube."""
    cfg = clube()
    if not cfg.get("ativo") or cfg.get("cobranca_modo") != "automatico":
        return []
    from datetime import timedelta

    from barbearia import agenda
    hoje = agenda.agora().date()
    dias_antes = int(cfg.get("dias_antes_cobranca") or 2)
    limite = (hoje + timedelta(days=dias_antes)).isoformat()
    saida: list[tuple[str, str, int]] = []
    for m in db.listar_clube_membros(so_ativos=True):
        venc = (m.get("proximo_vencimento") or "")[:10]
        if not venc or venc > limite:
            continue
        if (m.get("ultima_cobranca_em") or "")[:10] == hoje.isoformat():
            continue
        tel = m.get("telefone") or ""
        if not tel or not db.aceita_mensagens(tel) or db.eh_sem_bot(tel):
            continue
        txt = montar_aviso(
            estilo=cfg.get("estilo") or "ia",
            modelo=cfg.get("modelo_cobranca") or "",
            tarefa="Cobrar mensalidade do clube com Pix, educado e curto.",
            cliente_ia=cliente_ia,
            nome=((m.get("nome") or "").split(" ") or [""])[0] or "cliente",
            plano=m.get("plano_nome") or "",
            valor=f"{float(m.get('valor') or 0):.2f}",
            pix=cfg.get("pix") or "",
        )
        if not txt:
            continue
        saida.append((tel, txt, int(m["id"])))
        if len(saida) >= 8:
            break
    return saida


def reabrir_cobranca(membro_id: int) -> None:
    """Se o envio da cobrança falhar após o claim, libera novo disparo no dia."""
    with db.conexao() as con:
        con.execute(
            "UPDATE clube_membros SET ultima_cobranca_em = NULL WHERE salao_id = ? AND id = ?",
            (db._sid(), int(membro_id)),
        )


def marcar_cobranca_enviada(membro_id: int) -> None:
    from barbearia import agenda
    with db.conexao() as con:
        con.execute(
            "UPDATE clube_membros SET ultima_cobranca_em = ? WHERE salao_id = ? AND id = ?",
            (agenda.agora().date().isoformat(), db._sid(), int(membro_id)),
        )


def _modelos_padrao() -> dict[str, str]:
    """Texto padrão (Parceiro) de cada automação → nome curto."""
    return {
        _LEMBRETE["modelo"]: "lembrete", _FILA["modelo_proximo"]: "fila_proximo",
        _FILA["modelo_atraso"]: "fila_atraso", _RETENCAO["modelo"]: "retencao",
        _POS["modelo"]: "pos", _FALTA["modelo"]: "falta", _CLUBE["modelo_cobranca"]: "clube",
    }


def modelo_efetivo(modelo: str) -> str:
    """Se o dono não mexeu no texto padrão, usa a versão da personalidade escolhida."""
    qual = _modelos_padrao().get((modelo or "").strip())
    if not qual:
        return modelo
    try:
        from barbearia import frases, frases_estilos
        estilo = frases.config_estilo()["estilo"]
        return frases_estilos.MODELOS_AUTOMACOES.get(estilo, {}).get(qual) or modelo
    except Exception:  # noqa: BLE001
        return modelo


def modelo_para_salvar(texto: Any) -> str:
    """Texto que veio do painel igual à versão de alguma personalidade = não foi mexido:
    guarda o padrão, para continuar acompanhando a personalidade se ela mudar."""
    t = str(texto or "").replace("\r\n", "\n").strip()
    try:
        from barbearia import frases_estilos
        inverso = {v: k for k, v in _modelos_padrao().items()}
        for por_estilo in frases_estilos.MODELOS_AUTOMACOES.values():
            for qual, versao in por_estilo.items():
                if t == versao.strip():
                    return inverso[qual]
    except Exception:  # noqa: BLE001
        pass
    return t


def render_modelo(modelo: str, **campos: Any) -> str:
    txt = modelo or ""
    # UI às vezes mostra {{nome}}; format usa {nome}
    if "{{" in txt:
        txt = txt.replace("{{", "{").replace("}}", "}")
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


def _texto_de_ia(cliente_ia: Any, instrucoes: str) -> str:
    """Pede um único balão de WhatsApp ao Gemini (sem ferramentas)."""
    if cliente_ia is None:
        return ""
    try:
        resp = cliente_ia.gerar(
            instrucoes,
            [{"role": "user", "parts": [{"text": "Escreva só a mensagem agora."}]}],
            [],
        )
    except Exception:  # noqa: BLE001
        return ""
    partes = []
    for p in (resp or {}).get("parts") or []:
        t = (p.get("text") or "").strip()
        if t:
            partes.append(t)
    return "\n".join(partes).strip()


def _cliente_gemini() -> Any | None:
    try:
        from barbearia import contas
        from barbearia.ia import Gemini
        key = contas.gemini_api_key()
        if not key:
            return None
        return Gemini(api_key=key)
    except Exception:  # noqa: BLE001
        return None


def montar_aviso(
    *,
    estilo: str,
    modelo: str,
    tarefa: str,
    cliente_ia: Any | None = None,
    **campos: Any,
) -> str:
    """Monta texto de WhatsApp: estilo=fixo usa o modelo; estilo=ia pede à Gemini.

    Se a IA falhar ou não houver chave, cai no texto fixo.
    """
    modelo = modelo_efetivo(modelo)
    fixo = render_modelo(modelo, **campos).strip()
    try:
        from barbearia import humanizar
        fixo = humanizar.respeitar_estilo(fixo)
    except Exception:  # noqa: BLE001
        pass
    if _estilo_ok(estilo) != "ia":
        return fixo
    cfg_ia = ia()
    fatos = []
    for k, v in campos.items():
        if v is None or str(v).strip() == "":
            continue
        fatos.append(f"- {k}: {v}")
    fatos.append(f"- salão: {db.nome_salao()}")
    if db.endereco():
        fatos.append(f"- endereço: {db.endereco()}")
    guia = fixo or "(sem texto-guia)"
    form = str(cfg_ia.get("formalidade") or "leve").strip().lower()
    if form == "respeitoso":
        form_txt = "linguagem cuidada, sem gíria"
    elif form == "equilibrado":
        form_txt = "educado e claro, sem excesso de informalidade"
    else:
        form_txt = "leve e próxima, como papo de barbearia"
    tam = str(cfg_ia.get("tamanho_resposta") or "curta").strip().lower()
    if tam == "completa":
        tam_txt = "até ~4 frases curtas"
    elif tam == "media":
        tam_txt = "1–3 frases"
    else:
        tam_txt = "1–2 frases (bem curto)"
    emoji_txt = (
        "pode 1 emoji no máximo, só se couber natural"
        if cfg_ia.get("usar_emoji") else "não use emoji"
    )
    nome_ass = str(cfg_ia.get("nome_assistente") or "").strip()
    nome_linha = (
        f"Se precisar se apresentar, use o nome \"{nome_ass}\".\n"
        if nome_ass else ""
    )
    instrucoes = (
        "Você escreve UMA mensagem curta de WhatsApp de barbearia, em português do Brasil.\n"
        "Soará como pessoa real: natural, direta, sem enrolação, sem soar robô.\n"
        f"Tom do salão: {cfg_ia.get('tom') or 'simpático e firme'}.\n"
        f"Formalidade: {form_txt}.\n"
        f"Tamanho: {tam_txt}.\n"
        f"Emoji: {emoji_txt}.\n"
        f"{nome_linha}"
        f"Conhecimento: {(cfg_ia.get('conhecimento') or '')[:500] or '(nenhum)'}\n"
        f"Extras: {(cfg_ia.get('instrucoes_extras') or '')[:400] or '(nenhum)'}\n"
        f"Tarefa: {tarefa}\n"
        "Fatos (use só o que couber; não invente horário, preço nem promoção):\n"
        + "\n".join(fatos)
        + "\n"
        f"Texto-guia do dono (pode parafrasear se estilo IA): {guia}\n"
        "Regras: sem aspas envolvendo tudo; sem hashtag; "
        "sem 'como IA'; sem markdown."
    )
    ia_cli = cliente_ia if cliente_ia is not None else _cliente_gemini()
    gerado = _texto_de_ia(ia_cli, instrucoes)
    if gerado:
        # corta balão absurdo; emoji desligado não passa; tira travessão/_ (cara de IA)
        from barbearia import humanizar
        return humanizar.respeitar_estilo(humanizar.humanizar_marcas(gerado[:700].strip()))
    return fixo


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


# Máx. de balões no preview (cliente+bot). 16 = ~8 idas e voltas.
_PREVIEW_MAX_TURNOS = 16
# Sem ferramentas no preview a IA às vezes escreve a chamada como texto.
_RE_TAG_FERRAMENTA = re.compile(
    r"\[\s*(?:"
    r"lembrar_cliente|resolver_data|resolver_hora|ver_horarios_livres|agendar|checar_horario|"
    r"quem_no_horario|agendar_para_cliente|meus_agendamentos|cancelar_agendamento|"
    r"remarcar_agendamento|entrar_lista_espera|ver_tabela_servicos|ver_fidelidade|"
    r"registrar_avaliacao|preferencia_mensagens|apagar_meus_dados|"
    r"chamar_atendente_humano"
    r")\b[^\]]*\]",
    re.I,
)
_RE_TAG_SNAKE = re.compile(r"\[\s*[a-z][a-z0-9_]*(?:\s+[^\]]*)?\]")


def _normalizar_turnos_preview(turnos: list[dict[str, Any]] | None) -> list[dict[str, str]]:
    """Aceita [{'r':'c'|'b','t':...}] e corta no limite."""
    saida: list[dict[str, str]] = []
    for item in turnos or []:
        if not isinstance(item, dict):
            continue
        papel = str(item.get("r") or item.get("papel") or "").strip().lower()
        if papel in ("c", "cliente", "user"):
            papel = "c"
        elif papel in ("b", "bot", "model", "ia"):
            papel = "b"
        else:
            continue
        texto = str(item.get("t") or item.get("texto") or "").strip()[:1200]
        if not texto:
            continue
        saida.append({"r": papel, "t": texto})
    if len(saida) > _PREVIEW_MAX_TURNOS:
        saida = saida[-_PREVIEW_MAX_TURNOS:]
        while saida and saida[0]["r"] != "c":
            saida = saida[1:]
    return saida


def _limpar_texto_preview(texto: str) -> str:
    """Tira vazamento de ferramentas/markdown — o dono só vê o balão de WhatsApp."""
    t = (texto or "").strip()
    if not t:
        return ""
    t = _RE_TAG_FERRAMENTA.sub(" ", t)
    t = _RE_TAG_SNAKE.sub(" ", t)
    try:
        from barbearia import humanizar
        t = humanizar.respeitar_estilo(humanizar.suavizar_tom(humanizar.limpar(t)))
    except Exception:  # noqa: BLE001
        t = re.sub(r"[ \t]{2,}", " ", t).strip()
    t = re.sub(r"[ \t]{2,}", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    return t


def _servico_padrao_preview() -> str:
    nomes = list(db.listar_servicos().keys())
    if not nomes:
        return "Corte"
    for n in nomes:
        low = n.lower()
        if "corte" in low and "+" not in low and "barba" not in low:
            return n
    return nomes[0]


def _periodo_do_horario(hhmm: str) -> str:
    try:
        h = int(str(hhmm).split(":")[0])
    except (TypeError, ValueError):
        return "tarde"
    if h < 12:
        return "manhã"
    if h < 18:
        return "tarde"
    return "noite"


def _formatar_horas_por_periodo(horas: list[str]) -> str:
    """Lista completa em manhã / tarde / noite — sem resumir só a tarde."""
    grupos: dict[str, list[str]] = {"manhã": [], "tarde": [], "noite": []}
    for h in horas or []:
        grupos[_periodo_do_horario(h)].append(str(h))
    partes = []
    for nome in ("manhã", "tarde", "noite"):
        if grupos[nome]:
            partes.append(f"{nome}: {', '.join(grupos[nome])}")
    return "; ".join(partes) if partes else "(nenhum)"


def _linha_livres_dia(data, servico: str) -> str:
    rotulo_dia = agenda.DIAS_SEMANA[data.weekday()]
    data_txt = data.isoformat()
    hoje = agenda.agora().date()
    try:
        r = agenda.horarios_livres(data_txt, servico)
    except Exception as exc:  # noqa: BLE001
        return f"• {rotulo_dia} {data.strftime('%d/%m')}: sem consulta ({exc})"
    if r.get("fechado"):
        return (
            f"• {rotulo_dia} {data.strftime('%d/%m')}: FECHADO"
            f" — {(r.get('mensagem') or '').strip()}"
        ).strip()
    livres = r.get("livres_por_barbeiro") or {}
    if not livres or int(r.get("total_livres") or 0) == 0:
        return (
            f"• {rotulo_dia} {data.strftime('%d/%m')}: sem horário livre "
            f"para {servico}"
        )
    pedacos = []
    for barbeiro, horas in livres.items():
        if not horas:
            continue
        # Já vem sem passado (agenda._cabe). Agrupa só períodos que ainda têm vaga.
        pedacos.append(
            f"{barbeiro} — {_formatar_horas_por_periodo(list(horas))}"
        )
    if not pedacos:
        return f"• {rotulo_dia} {data.strftime('%d/%m')}: sem horário livre para {servico}"
    nota = ""
    if data == hoje:
        agora_hhmm = agenda.agora().strftime("%H:%M")
        faixa = r.get("faixa_livre") or {}
        primeiro = faixa.get("inicio") or next(
            (h for hs in livres.values() for h in hs),
            r.get("nao_oferecer_antes") or agora_hhmm,
        )
        nota = (
            f" [HOJE — relógio {agora_hhmm}; copie SÓ os HH:MM abaixo; "
            f"proibido citar qualquer horário antes de {primeiro} "
            f"(passado ou sem 15 min); ignore horários que você citou "
            f"em turnos anteriores se não estiverem nesta lista]"
        )
    else:
        nota = " [dia futuro — cite manhã/tarde/noite conforme a lista]"
    return (
        f"• {rotulo_dia} {data.strftime('%d/%m')} ({servico}){nota}: "
        + " | ".join(pedacos)
    )


def _fatos_preview_salao() -> str:
    """Preço + horários reais (hoje/amanhã) — preview sem ferramentas."""
    blocos: list[str] = []
    try:
        tabela = db.tabela_servicos_texto() if hasattr(db, "tabela_servicos_texto") else ""
        if not tabela:
            servs = db.listar_servicos() or {}
            tabela = "\n".join(
                f"• {nome}: {db.brl(preco)}"
                for nome, (preco, _min) in servs.items()
            )
        if tabela:
            blocos.append("Preços e tempos cadastrados pelo salão:\n" + tabela.strip())
        # Reforço explícito da duração (base da agenda).
        durs = []
        for nome, (_preco, mins) in (db.listar_servicos() or {}).items():
            durs.append(f"{nome} = {int(mins)} min")
        if durs:
            blocos.append(
                "Duração de cada serviço (cadastrada no painel — base dos horários livres): "
                + "; ".join(durs)
            )
    except Exception:  # noqa: BLE001
        pass
    try:
        endereco = (db.endereco() or "").strip()
        if endereco:
            blocos.append(f"Endereço: {endereco}")
    except Exception:  # noqa: BLE001
        pass
    try:
        mapa = horarios_funcionamento()
        partes_h = []
        for i, nome in enumerate(agenda.DIAS_SEMANA):
            faixa = mapa.get(i)
            if not faixa:
                partes_h.append(f"{nome}: fechado")
            else:
                partes_h.append(f"{nome}: {faixa[0]}–{faixa[1]}")
        if partes_h:
            blocos.append(
                "Horário de funcionamento do salão (só ofereça vagas dentro disso):\n"
                + "; ".join(partes_h)
            )
        alm = db.almoco_salao()
        fixo = alm.get("fixo")
        if fixo:
            blocos.append(
                f"Almoço do salão: {fixo['inicio']}–{fixo['fim']} "
                "(não ofereça horário nessa pausa)."
            )
        else:
            blocos.append(
                "Almoço: sem pausa cadastrada — liste os vagos do abre ao fecha, contínuo."
            )
    except Exception:  # noqa: BLE001
        pass
    try:
        servico = _servico_padrao_preview()
        _, mins_base = (db.listar_servicos() or {}).get(servico, (0, 30))
        hoje = agenda.agora().date()
        linhas = [
            f"Agenda REAL (serviço base: {servico}, {int(mins_base)} min cadastrados) — "
            "slots já calculados com ESSA duração e com o expediente/almoço do salão; "
            "não invente horário.",
            "Se pedir horários / quais / o que tem / disponíveis / de manhã:",
            "- copie HH:MM SÓ da lista do dia abaixo (fonte única);",
            "- agrupe só nos períodos que tiverem horário (manhã/tarde/noite);",
            "- HOJE: NÃO cite horário que já passou ou que não está na lista "
            f"(relógio agora {agenda.agora().strftime('%H:%M')});",
            "- se a manhã de hoje só tiver um horário na lista, cite só esse — nunca invente outro;",
            "- ignore HH:MM que você citou em turnos anteriores se sumiram da lista;",
            "- AMANHÃ ou outro dia futuro: cite manhã, tarde e noite conforme a lista;",
            "- sem almoço cadastrado: cite do início ao fim do expediente;",
            "- sempre liste TODOS os HH:MM da lista (nunca resuma em 2–3 nem diga 'por exemplo');",
            "- se o cliente mudar o serviço, os vagos mudam (duração diferente).",
            _linha_livres_dia(hoje, servico),
            _linha_livres_dia(hoje + timedelta(days=1), servico),
        ]
        # Se o cliente perguntar de outro serviço, ainda assim listamos Corte + Barba
        # quando existir, pra não mentir duração.
        outros = [
            n for n in db.listar_servicos()
            if n != servico and "corte" in n.lower()
        ][:1]
        for outro in outros:
            linhas.append(_linha_livres_dia(hoje, outro))
            linhas.append(_linha_livres_dia(hoje + timedelta(days=1), outro))
        blocos.append("\n".join(linhas))
    except Exception:  # noqa: BLE001
        pass
    if not blocos:
        return ""
    return (
        "[Dados reais do salão — preços e horários abaixo são da agenda de verdade; "
        "não invente horário/preço; não escreva nomes de ferramentas nem colchetes]\n"
        + "\n".join(blocos)
        + "\n"
    )


def preview_resposta_cliente(
    pergunta: str,
    historico: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Simula no painel como a IA responderia a um cliente (tom + guardrail).

    Usa a config **salva** de Automações + persona real, sem ferramentas e
    sem gravar conversa — só para o dono comparar tons. Injeta preços e
    horários reais da agenda e limpa vazamento de tags de ferramenta.
    """
    texto = (pergunta or "").strip()[:500]
    if not texto:
        return {"ok": False, "erro": "Escreva uma pergunta como se fosse o cliente."}
    gem = _cliente_gemini()
    if gem is None:
        return {
            "ok": False,
            "erro": "Cadastre a chave Gemini no Perfil para testar o tom.",
        }
    prev = _normalizar_turnos_preview(historico)
    conversa_nova = not prev
    try:
        from barbearia import persona
        instrucoes = persona.montar(
            None, None, conversa_nova, pendentes=[], modo_dono=False,
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "erro": f"Não montei as instruções: {exc}"}
    cfg_prev = ia()
    pers_prev = str(cfg_prev.get("personalidade") or "parceiro")
    meta_prev = PERSONALIDADES.get(pers_prev) or {}
    rotulo_prev = str(meta_prev.get("rotulo") or pers_prev)
    instrucoes += (
        "\n\n[PAINEL DO DONO — TESTE DE TOM]\n"
        f"Personalidade ATIVA: {rotulo_prev}. "
        "A resposta DEVE mudar de jeito conforme essa personalidade "
        "(Parceiro ≠ Descontraído ≠ Profissional ≠ VIP). "
        "Responda exatamente como no WhatsApp a um cliente real. "
        "Não diga que é teste, demonstração ou simulação. "
        "Neste preview NÃO há ferramentas: NUNCA escreva nomes como "
        "lembrar_cliente, resolver_data, ver_horarios_livres, agendar, "
        "nem qualquer texto entre colchetes []. "
        "Só texto natural de WhatsApp. "
        "Horário e preço: use APENAS os dados reais injetados na mensagem "
        "(agenda do salão). Se não tiver o horário na lista, diga que precisa "
        "confirmar na agenda — não invente. "
        "Se perguntar horários / quais / o que tem / disponíveis / de manhã: "
        "copie só HH:MM 24h que estão na lista do dia (já filtrada pelo relógio). "
        "Padrão ao falar: 13:00, 14:00 — nunca '1h', 'das 1 às 2' nem faixa "
        "'das 12:00 às 17:30'. Cliente pode dizer 1h/2h; você responde 13:00/14:00. "
        "Hoje: proibido citar horário passado ou fora da lista "
        "(se a manhã só tiver um HH:MM na lista, cite só esse). "
        "Ignore horários que você citou antes na conversa se não estiverem "
        "na lista atual. "
        "Hoje às 14h → tarde e noite (sem manhã). "
        "Amanhã → manhã, tarde e noite conforme a lista. "
        "Não invente período vazio; sempre liste TODOS os HH:MM da lista "
        "(nunca resuma em 2–3 nem diga 'por exemplo'). "
        "Depois pergunte qual ele prefere. "
        "Se o assunto não for da barbearia, redirecione em uma frase."
    )
    fatos = _fatos_preview_salao()
    hist: list[dict[str, Any]] = []
    for turno in prev:
        if turno["r"] == "c":
            hist.append({
                "role": "user",
                "parts": [{"text": f"Cliente no WhatsApp: {turno['t']}"}],
            })
        else:
            # Histórico já limpo; reforça se cookie antigo trouxe tag.
            hist.append({
                "role": "model",
                "parts": [{"text": _limpar_texto_preview(turno["t"]) or turno["t"]}],
            })
    # Fatos sempre no turno atual — agenda muda e o preview não chama ferramentas.
    hist.append({
        "role": "user",
        "parts": [{"text": f"{fatos}Cliente no WhatsApp: {texto}"}],
    })
    try:
        resp = gem.gerar(instrucoes, hist, [])
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "erro": f"A IA não respondeu: {exc}"}
    partes = []
    for p in (resp or {}).get("parts") or []:
        if "functionCall" in p:
            continue
        t = (p.get("text") or "").strip()
        if t:
            partes.append(t)
    saida = _limpar_texto_preview("\n".join(partes))
    if not saida:
        return {"ok": False, "erro": "A IA devolveu resposta vazia. Tente de novo."}
    cfg = ia()
    turnos = prev + [{"r": "c", "t": texto}, {"r": "b", "t": saida[:1200]}]
    turnos = _normalizar_turnos_preview(turnos)
    return {
        "ok": True,
        "pergunta": texto,
        "resposta": saida[:1200],
        "turnos": turnos,
        "tom": (cfg.get("tom") or "")[:200],
        "personalidade": cfg.get("personalidade") or "parceiro",
    }
