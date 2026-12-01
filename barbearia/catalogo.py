"""Barbeiros e serviços por salão (semente a partir de config.py no salão 1 / vazio)."""
from __future__ import annotations

import json
from typing import Any

import config
from barbearia import db, tenancy


def _sid() -> int:
    return int(tenancy.salao_id())


def garantir_semente() -> None:
    """No primeiro uso do salão, copia catálogo de config.py (salão padrão)."""
    sid = _sid()
    with db.conexao() as con:
        n_b = con.execute(
            "SELECT COUNT(*) AS n FROM barbeiros WHERE salao_id = ?", (sid,)
        ).fetchone()["n"]
        if n_b == 0:
            for nome, info in config.BARBEIROS.items():
                con.execute(
                    """INSERT INTO barbeiros (salao_id, nome, especialidade, folgas, ativo)
                       VALUES (?, ?, ?, ?, 1)""",
                    (sid, nome, info.get("especialidade") or "",
                     json.dumps(list(info.get("folgas") or []), ensure_ascii=False)),
                )
        n_s = con.execute(
            "SELECT COUNT(*) AS n FROM servicos WHERE salao_id = ?", (sid,)
        ).fetchone()["n"]
        if n_s == 0:
            for nome, (preco, minutos) in config.SERVICOS.items():
                con.execute(
                    """INSERT INTO servicos (salao_id, nome, preco, duracao_min, ativo)
                       VALUES (?, ?, ?, ?, 1)""",
                    (sid, nome, float(preco), int(minutos)),
                )


def barbeiros(apenas_ativos: bool = True) -> dict[str, dict[str, Any]]:
    garantir_semente()
    sid = _sid()
    sql = "SELECT nome, especialidade, folgas, ativo FROM barbeiros WHERE salao_id = ?"
    params: list[Any] = [sid]
    if apenas_ativos:
        sql += " AND ativo = 1"
    sql += " ORDER BY nome COLLATE NOCASE"
    with db.conexao() as con:
        rows = con.execute(sql, params).fetchall()
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        out[r["nome"]] = {
            "especialidade": r["especialidade"] or "",
            "folgas": json.loads(r["folgas"] or "[]"),
            "ativo": bool(r["ativo"]),
        }
    return out


def servicos(apenas_ativos: bool = True) -> dict[str, tuple[float, int]]:
    garantir_semente()
    sid = _sid()
    sql = "SELECT nome, preco, duracao_min FROM servicos WHERE salao_id = ?"
    params: list[Any] = [sid]
    if apenas_ativos:
        sql += " AND ativo = 1"
    sql += " ORDER BY nome COLLATE NOCASE"
    with db.conexao() as con:
        rows = con.execute(sql, params).fetchall()
    return {r["nome"]: (float(r["preco"]), int(r["duracao_min"])) for r in rows}


def salvar_barbeiro(nome: str, especialidade: str = "", folgas: list[int] | None = None,
                    ativo: bool = True) -> None:
    nome = nome.strip()
    if not nome:
        raise ValueError("Informe o nome do barbeiro.")
    folgas = [int(d) for d in (folgas or []) if 0 <= int(d) <= 6]
    sid = _sid()
    with db.conexao() as con:
        con.execute(
            """INSERT INTO barbeiros (salao_id, nome, especialidade, folgas, ativo)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(salao_id, nome) DO UPDATE SET
                 especialidade = excluded.especialidade,
                 folgas = excluded.folgas,
                 ativo = excluded.ativo""",
            (sid, nome, especialidade.strip(), json.dumps(folgas, ensure_ascii=False),
             1 if ativo else 0),
        )


def remover_barbeiro(nome: str) -> None:
    sid = _sid()
    with db.conexao() as con:
        con.execute(
            "UPDATE barbeiros SET ativo = 0 WHERE salao_id = ? AND nome = ?",
            (sid, nome),
        )


def salvar_servico(nome: str, preco: float, duracao_min: int, ativo: bool = True) -> None:
    nome = nome.strip()
    if not nome:
        raise ValueError("Informe o nome do item/serviço.")
    if preco < 0:
        raise ValueError("Preço não pode ser negativo.")
    if duracao_min < 5:
        raise ValueError("Duração mínima: 5 minutos.")
    sid = _sid()
    with db.conexao() as con:
        con.execute(
            """INSERT INTO servicos (salao_id, nome, preco, duracao_min, ativo)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(salao_id, nome) DO UPDATE SET
                 preco = excluded.preco,
                 duracao_min = excluded.duracao_min,
                 ativo = excluded.ativo""",
            (sid, nome, float(preco), int(duracao_min), 1 if ativo else 0),
        )


def remover_servico(nome: str) -> None:
    sid = _sid()
    with db.conexao() as con:
        con.execute(
            "UPDATE servicos SET ativo = 0 WHERE salao_id = ? AND nome = ?",
            (sid, nome),
        )


def listar_despesas(limite: int = 100) -> list[dict[str, Any]]:
    sid = _sid()
    with db.conexao() as con:
        rows = con.execute(
            """SELECT id, data, descricao, valor, categoria, criado_em FROM despesas
               WHERE salao_id = ?
               ORDER BY data DESC, id DESC LIMIT ?""",
            (sid, limite),
        ).fetchall()
    return [dict(r) for r in rows]


def adicionar_despesa(data: str, descricao: str, valor: float, categoria: str = "") -> None:
    descricao = descricao.strip()
    if not descricao:
        raise ValueError("Informe a descrição da despesa.")
    if valor <= 0:
        raise ValueError("Valor da despesa deve ser maior que zero.")
    sid = _sid()
    with db.conexao() as con:
        con.execute(
            """INSERT INTO despesas (salao_id, data, descricao, valor, categoria)
               VALUES (?, ?, ?, ?, ?)""",
            (sid, data, descricao, float(valor), categoria.strip()),
        )


def apagar_despesa(despesa_id: int) -> None:
    sid = _sid()
    with db.conexao() as con:
        con.execute(
            "DELETE FROM despesas WHERE salao_id = ? AND id = ?",
            (sid, despesa_id),
        )


def total_despesas_mes(ano_mes: str) -> float:
    sid = _sid()
    with db.conexao() as con:
        row = con.execute(
            """SELECT COALESCE(SUM(valor), 0) AS total FROM despesas
               WHERE salao_id = ? AND data LIKE ?""",
            (sid, f"{ano_mes}%"),
        ).fetchone()
    return float(row["total"])
