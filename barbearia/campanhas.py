"""Campanhas de data especial (Natal, Ano Novo, feriado…): link público + envio espaçado.

Tudo começa DESLIGADO: o dono liga em /campanhas, cria a campanha e recebe o link. O link mostra os
horários livres reais de cada profissional (mesma regra do bot) e cada horário abre o WhatsApp do
salão já com a mensagem pronta — quem confirma e grava na agenda continua sendo o bot.
"""
from __future__ import annotations

import random
import time
from datetime import date, timedelta

from barbearia import agenda, autonomia, db

MAX_POR_ENVIO = 150       # teto de mensagens por clique (WhatsApp penaliza disparo em massa)
ESPACO_SEG = 12.0         # intervalo base entre uma mensagem e outra
MAX_DIAS_PAGINA = 31        # a página mostra até ~1 mês da campanha
CAMPANHA_MAX_DIAS = 60      # campanha pode marcar além dos 14 dias normais (ex.: Natal)

PRESETS: dict[str, dict[str, str]] = {
    "natal": {
        "rotulo": "Natal",
        "titulo": "Natal",
        "mensagem": ("Oi {nome}! Vem aí o Natal e a agenda da {salao} já está aberta. "
                     "Escolha o profissional e o horário por aqui: {link}"),
    },
    "ano_novo": {
        "rotulo": "Ano Novo",
        "titulo": "Ano Novo",
        "mensagem": ("Oi {nome}! Pra virar o ano no estilo, garanta seu horário na {salao} "
                     "antes que acabe: {link}"),
    },
    "feriado": {
        "rotulo": "Feriado",
        "titulo": "Feriado",
        "mensagem": ("Oi {nome}! Tem feriado chegando e a {salao} abriu a agenda. "
                     "Veja os horários e os profissionais: {link}"),
    },
    "outro": {
        "rotulo": "Outra data / aviso",
        "titulo": "Agenda aberta",
        "mensagem": "Oi {nome}! Estes são os horários livres da {salao}: {link}",
    },
}

PUBLICOS = {
    "todos": "Todos os clientes",
    "fieis": "Clientes fiéis (3 ou mais atendimentos)",
    "sumidos": "Clientes sumidos",
}


def ligado() -> bool:
    return bool(autonomia.campanhas().get("ativo"))


def texto_padrao(tipo: str) -> str:
    return PRESETS.get(tipo, PRESETS["outro"])["mensagem"]


def montar_texto(mensagem: str, *, nome: str, salao: str, link: str) -> str:
    """Troca {nome}, {salao} e {link} sem usar format (o dono pode ter escrito chaves soltas)."""
    base = (mensagem or "").strip() or texto_padrao("outro")
    if "{link}" not in base:
        base = f"{base}\n{{link}}"
    primeiro = (nome or "").strip().split(" ")[0]
    if not primeiro:
        base = base.replace("Oi {nome}!", "Oi!").replace("{nome}, ", "").replace(" {nome}", "")
    return base.replace("{nome}", primeiro).replace("{salao}", salao).replace("{link}", link)


def _base_elegiveis() -> list[dict]:
    """Clientes que podem receber qualquer campanha (independe de campanha/público).

    Carrega de uma vez a lista 'sem bot' e o dono — antes isso era consultado por cliente,
    o que pesava na tela do dono (3 públicos x N campanhas x N clientes de consultas).
    """
    dono = db.normalizar_telefone(db.telefone_dono_cadastrado() or "")
    sem_bot = db.listar_sem_bot()

    def _eh_sem_bot(tel: str) -> bool:
        n = db.normalizar_telefone(tel)
        return bool(n) and any(db._telefones_equivalentes(n, i["telefone"]) for i in sem_bot)

    with db.conexao() as con:
        rows = con.execute(
            "SELECT c.telefone, c.nome, "
            "(SELECT COUNT(*) FROM agendamentos a WHERE a.salao_id = c.salao_id AND a.telefone = c.telefone "
            " AND a.status = 'confirmado') AS atendimentos "
            "FROM clientes c WHERE c.salao_id = ? AND c.aceita_mensagens = 1 ORDER BY c.nome",
            (db._sid(),),
        ).fetchall()
    base = []
    for r in rows:
        tel = r["telefone"]
        if db.telefone_ficticio(tel) or _eh_sem_bot(tel):
            continue
        if dono and db.normalizar_telefone(tel) == dono:
            continue
        base.append({"telefone": tel, "nome": r["nome"] or "", "atendimentos": int(r["atendimentos"] or 0)})
    return base


def _sumidos_set() -> set[str]:
    dias = int(autonomia.retencao().get("dias_sem_corte") or 20)
    return {c["telefone"] for c in agenda.clientes_sumidos(dias)}


def _passa_publico(cli: dict, publico: str, sumidos: set[str]) -> bool:
    if publico == "fieis":
        return cli["atendimentos"] >= 3
    if publico == "sumidos":
        return cli["telefone"] in sumidos
    return True  # todos


def publico_alvo(publico: str, campanha_id: int | None = None, *,
                 base: list[dict] | None = None, sumidos: set[str] | None = None) -> list[dict]:
    """Clientes que podem receber: aceitam mensagem, têm WhatsApp, não são 'sem bot' nem o dono."""
    base = _base_elegiveis() if base is None else base
    if sumidos is None:
        sumidos = _sumidos_set() if publico == "sumidos" else set()
    ja = db.telefones_ja_enviados(campanha_id) if campanha_id else set()
    return [
        {"telefone": c["telefone"], "nome": c["nome"]}
        for c in base
        if c["telefone"] not in ja and _passa_publico(c, publico, sumidos)
    ]


def contagens_publico(campanhas: list[dict]) -> dict[int, dict[str, int]]:
    """{campanha_id: {publico: quantos ainda faltam enviar}} — carrega a base UMA vez."""
    base = _base_elegiveis()
    sumidos = _sumidos_set()
    resultado: dict[int, dict[str, int]] = {}
    for c in campanhas:
        cid = int(c.get("id") or 0)
        ja = db.telefones_ja_enviados(cid) if cid else set()
        disp = [x for x in base if x["telefone"] not in ja]
        resultado[cid] = {
            pub: sum(1 for x in disp if _passa_publico(x, pub, sumidos)) for pub in PUBLICOS
        }
    return resultado


def enviar(campanha: dict, publico: str, link: str, *, instance: str, salao_id: int,
           limite: int = MAX_POR_ENVIO) -> dict[str, int]:
    """Enfileira as mensagens espaçadas (a outbox manda uma a uma, e segura se o WhatsApp cair)."""
    alvo = publico_alvo(publico, campanha["id"])
    restantes = max(0, len(alvo) - limite)
    salao = db.nome_salao()
    wa = db.wa_conectado_salvo() or ""
    enfileirados = 0
    for i, cli in enumerate(alvo[:limite]):
        if not db.registrar_envio_campanha(campanha["id"], cli["telefone"]):
            continue
        texto = montar_texto(campanha["mensagem"], nome=cli["nome"], salao=salao, link=link)
        db.enfileirar_envio(
            cli["telefone"], texto, instance=instance, wa_numero=wa, erro="",
            salao_id=salao_id, delay_seg=5.0 + i * ESPACO_SEG + random.uniform(0, 6),
        )
        enfileirados += 1
    return {"enfileirados": enfileirados, "restantes": restantes}


def janela_campanha(campanha: dict):
    """(hora_ini, hora_fim) se a campanha tem horário especial e válido; senão None (horário normal)."""
    hi = (campanha.get("hora_ini") or "").strip()
    hf = (campanha.get("hora_fim") or "").strip()
    if hi and hf and hi < hf:
        return (hi, hf)
    return None


def dias_da_pagina(campanha: dict) -> list[date]:
    hoje = agenda.agora().date()
    try:
        ini = date.fromisoformat(campanha["data_ini"])
        fim = date.fromisoformat(campanha["data_fim"])
    except (TypeError, ValueError):
        return []
    ini = max(ini, hoje)
    fim = min(fim, hoje + timedelta(days=CAMPANHA_MAX_DIAS), ini + timedelta(days=MAX_DIAS_PAGINA - 1))
    dias = []
    d = ini
    while d <= fim:
        dias.append(d)
        d += timedelta(days=1)
    return dias


_GRADE_CACHE: dict[tuple, tuple[float, list[dict]]] = {}
_GRADE_TTL = 15.0  # link compartilhado em massa (feriado): evita refazer a grade a cada acesso


def grade(campanha: dict, servico: str) -> list[dict]:
    """Por dia: {data, dia_semana, fechado, barbeiros: {nome: [HH:MM…]}} só com horários reais."""
    chave = (campanha.get("token") or "", servico)  # token é único e nunca reutilizado
    agora_ = time.time()
    em_cache = _GRADE_CACHE.get(chave)
    if em_cache and agora_ - em_cache[0] < _GRADE_TTL:
        return em_cache[1]
    saida = []
    janela = janela_campanha(campanha)
    for d in dias_da_pagina(campanha):
        try:
            r = agenda.horarios_livres(d.isoformat(), servico, janela=janela,
                                       limite_dias=CAMPANHA_MAX_DIAS)
        except agenda.ErroAgenda:
            continue
        item = {"data": d, "dia_semana": agenda.DIAS_SEMANA[d.weekday()],
                "fechado": bool(r.get("fechado")), "mensagem": r.get("mensagem", ""), "barbeiros": {}}
        for nome, livres in (r.get("livres_por_barbeiro") or {}).items():
            if livres:
                item["barbeiros"][nome] = livres
        saida.append(item)
    _GRADE_CACHE[chave] = (agora_, saida)
    if len(_GRADE_CACHE) > 1000:
        _GRADE_CACHE.clear()
    return saida
