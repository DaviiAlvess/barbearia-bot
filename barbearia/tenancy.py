"""Contexto do salão atual (multi-tenant).

Cada bot WhatsApp roda com SALAO_ID no ambiente.
O painel define o salão a partir do usuário autenticado.
"""
from __future__ import annotations

import contextvars
import os

# Distingue "nunca definido" (cai no env) de "admin limpou" (None explícito).
_UNSET = object()
_salao_atual: contextvars.ContextVar[object] = contextvars.ContextVar(
    "salao_id", default=_UNSET,
)


class SemSalao(RuntimeError):
    """Operação de negócio sem salão selecionado."""


def definir_salao(salao_id: int | None) -> contextvars.Token:
    return _salao_atual.set(int(salao_id) if salao_id is not None else None)


def limpar_salao(token: contextvars.Token | None = None) -> None:
    if token is not None:
        _salao_atual.reset(token)
    else:
        # Volta a "não definido" (env SALAO_ID volta a valer). Admin usa definir_salao(None).
        _salao_atual.set(_UNSET)


def salao_id(obrigatorio: bool = True) -> int | None:
    atual = _salao_atual.get()
    if atual is not _UNSET:
        if atual is None:
            if obrigatorio:
                raise SemSalao(
                    "Nenhum salão selecionado. Defina SALAO_ID ou autentique um dono.",
                )
            return None
        return int(atual)
    env = (os.getenv("SALAO_ID") or "").strip()
    if env:
        return int(env)
    if obrigatorio:
        raise SemSalao("Nenhum salão selecionado. Defina SALAO_ID ou autentique um dono.")
    return None


def usar_salao_do_ambiente() -> int:
    """Usado pelo bot WhatsApp: SALAO_ID do .env (instalação antiga sem a variável vira salão 1)."""
    sid = salao_id(obrigatorio=False)
    if sid is None:
        sid = 1
    # threads do bot (pool do webhook, loop de lembretes) não herdam o ContextVar
    os.environ["SALAO_ID"] = str(sid)
    definir_salao(sid)
    return sid
