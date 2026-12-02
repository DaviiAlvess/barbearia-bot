"""Operação: mantém WhatsApp no ar e drena a fila de envio (outbox).

Evita o padrão “IA respondeu / histórico gravou / cliente não recebeu”
quando a Evolution oscila (Connection Closed / connecting).
"""
from __future__ import annotations

import logging
import time
from typing import Any

from barbearia import db
from barbearia import evolution as evo
from barbearia.evolution import ErroEnvio

log = logging.getLogger("operacao")


def garantir_conexao(instance: str) -> str:
    """Garante estado open quando possível. Retorna o estado atual.

    Em ``connecting`` NÃO chama connect de novo: o QR já está pedindo
    leitura; religar a cada ciclo invalida o código antes do dono escanear.
    """
    st = evo.estado_conexao(instance)
    if st == "open":
        return st
    if st == "connecting":
        return st
    if st == "missing":
        try:
            evo.garantir_instancia(instance)
        except Exception:  # noqa: BLE001
            log.exception("garantir_instancia %s", instance)
            return evo.estado_conexao(instance)
    log.warning("WhatsApp %s em %s — tentando connect", instance, st)
    try:
        evo.conectar(instance)
        time.sleep(1.5)
    except Exception:  # noqa: BLE001
        log.exception("connect %s", instance)
    return evo.estado_conexao(instance)


def enviar_ou_enfileirar(
    telefone: str,
    texto: str,
    *,
    instance: str,
    salao_id: int,
) -> bool:
    """Tenta enviar agora; se falhar, coloca na fila e retorna False."""
    try:
        evo.enviar_texto(telefone, texto, instance=instance)
        return True
    except ErroEnvio as exc:
        db.enfileirar_envio(
            telefone, texto, instance=instance, erro=str(exc), salao_id=salao_id,
        )
        log.warning("Mensagem para %s enfileirada (salao %s): %s", telefone, salao_id, str(exc)[:120])
        return False


def drenar_fila(salao_id: int, instance: str) -> int:
    """Reenvia pendências do salão. Retorna quantas saíram."""
    st = garantir_conexao(instance)
    if st != "open":
        log.warning("Fila salão %s: WhatsApp ainda %s — adia", salao_id, st)
        return 0
    enviados = 0
    for item in db.pendentes_envio(salao_id=salao_id):
        inst = (item.get("instance") or instance or "").strip() or instance
        try:
            evo.enviar_texto(item["telefone"], item["texto"], instance=inst)
            db.marcar_envio_ok(int(item["id"]))
            # contexto para a próxima fala do cliente
            try:
                from barbearia import tenancy
                tok = tenancy.definir_salao(salao_id)
                try:
                    db.guardar_aviso(item["telefone"], item["texto"])
                finally:
                    tenancy.limpar_salao(tok)
            except Exception:  # noqa: BLE001
                log.debug("aviso pós-fila falhou", exc_info=True)
            enviados += 1
            time.sleep(0.35)
        except ErroEnvio as exc:
            db.marcar_envio_falha(int(item["id"]), str(exc))
            # se caiu de novo, para este ciclo e deixa o watchdog religar
            if "connection" in str(exc).lower() or "1006" in str(exc):
                garantir_conexao(inst)
                break
        except Exception as exc:  # noqa: BLE001
            db.marcar_envio_falha(int(item["id"]), str(exc))
            log.exception("Falha inesperada na fila id=%s", item.get("id"))
    return enviados


def ciclo_salao(salao: dict[str, Any]) -> dict[str, int | str]:
    """Um tic operacional por salão: conexão + fila."""
    sid = int(salao["id"])
    from barbearia import contas
    instance = contas.instance_evolution(sid)
    st = garantir_conexao(instance)
    n = drenar_fila(sid, instance) if st == "open" else 0
    pend = db.contar_fila_envio(sid)
    return {"salao_id": sid, "estado": st, "enviados": n, "pendentes": pend}
