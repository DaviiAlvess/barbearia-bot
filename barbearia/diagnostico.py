"""Por que o bot não respondeu? Junta, num lugar só, tudo que deixa o bot em silêncio."""

from __future__ import annotations

import time
from datetime import datetime

from barbearia import agenda, autonomia, contas, db, tenancy


def _quando(ts: float) -> str:
    return datetime.fromtimestamp(float(ts), agenda.TZ).strftime("%d/%m %H:%M")


def status_geral() -> list[tuple[str, str]]:
    """[(nivel, texto)] — nivel: 'erro' (cala o bot pra todos), 'aviso' ou 'ok'."""
    itens: list[tuple[str, str]] = []
    fora = db.wa_fora_desde()
    if fora:
        itens.append(("erro", f"WhatsApp desconectado desde {_quando(fora)}. Sem conexão o bot não recebe nem "
                              "responde. Abra a tela WhatsApp e reconecte."))
    else:
        itens.append(("ok", "WhatsApp: última situação registrada foi conectado."))
    if not autonomia.ia_automatica():
        itens.append(("erro", "IA em modo MANUAL: o bot não responde ninguém. Mude em Automações > IA no "
                              "WhatsApp > Responder sozinho."))
    ativo, motivo = autonomia.bot_ativo_agora()
    if not ativo:
        itens.append(("erro", f"Bot em silêncio agora: {motivo}. Mude em Automações > Quando o bot atende."))
    try:
        sem_chave = not contas.gemini_api_key(int(tenancy.salao_id()))
    except Exception:  # noqa: BLE001
        sem_chave = False
    if sem_chave:
        itens.append(("aviso", "Sem chave Gemini: o bot responde no modo simples (respostas prontas)."))
    fila = db.contar_fila_envio()
    if fila:
        itens.append(("aviso", f"{fila} mensagem(ns) na fila esperando o WhatsApp para sair."))
    if agenda.modo_horarios() == "manual":
        itens.append(("ok", f"Horários manuais: {agenda.lista_por_periodo(agenda.horarios_manuais())}"))
    else:
        itens.append(("ok", f"Horários de {agenda.intervalo_min()} em {agenda.intervalo_min()} min."))
    if not any(n == "erro" for n, _ in itens):
        itens.insert(0, ("ok", "Nada está calando o bot para todos os clientes."))
    return itens


def motivos_numero(telefone: str) -> list[tuple[str, str]]:
    """Motivos específicos deste número (além do status geral)."""
    tel = db.normalizar_telefone(telefone) or telefone
    itens: list[tuple[str, str]] = []
    if db.eh_sem_bot(tel):
        itens.append(("erro", "Este número está em Sem chat: o bot nunca responde ele."))
    try:
        _hist, _at, humano_ate = db.carregar_conversa(tel)
    except Exception:  # noqa: BLE001
        humano_ate = 0
    if humano_ate and humano_ate > time.time():
        itens.append(("erro", f"Conversa pausada até {_quando(humano_ate)} (você respondeu à mão, conversa "
                              "pessoal ou comando #pausar). Use 'Liberar o bot para este número'."))
    if db.obter_config(f"recado:{tel}"):
        itens.append(("aviso", "O bot perguntou se a pessoa quer deixar recado e está esperando a resposta."))
    if db.obter_config(f"escolha:{tel}"):
        itens.append(("aviso", "O bot perguntou se é assunto da barbearia ou pessoal e está esperando."))
    msgs = db.ultimas_recebidas(5, tel)
    if not msgs:
        itens.append(("erro", "Nenhuma mensagem deste número chegou ao bot. Se a pessoa mandou, o problema é a "
                              "conexão do WhatsApp (o bot nem recebeu)."))
    if not itens:
        itens.append(("ok", "Nada específico deste número está calando o bot."))
    return itens


def liberar_numero(telefone: str) -> None:
    tel = db.normalizar_telefone(telefone) or telefone
    db.pausar_bot(tel, 0)
    db.apagar_config(f"recado:{tel}")
    db.apagar_config(f"escolha:{tel}")
