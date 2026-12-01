"""Barbeiros e serviços persistidos no SQLite (com semente a partir de config.py)."""
from __future__ import annotations

import json
from typing import Any

import config
from barbearia import db


def garantir_semente() -> None:
    """Copia barbeiros/serviços de config.py para o banco na primeira execução."""
    with db.conexao() as con:
        if con.execute("SELECT COUNT(*) AS n FROM barbeiros").fetchone()["n"] == 0:
            for nome, info in config.BARBEIROS.items():
                con.execute(
                    """INSERT INTO barbeiros (nome, especialidade, folgas, ativo)
                       VALUES (?, ?, ?, 1)""",
                    (nome, info.get("especialidade") or "",
                     json.dumps(list(info.get("folgas") or []), ensure_ascii=False)),
                )
        if con.execute("SELECT COUNT(*) AS n FROM servicos").fetchone()["n"] == 0:
            for nome, (preco, minutos) in config.SERVICOS.items():
                con.execute(
                    """INSERT INTO servicos (nome, preco, duracao_min, ativo)
                       VALUES (?, ?, ?, 1)""",
                    (nome, float(preco), int(minutos)),
                )


def barbeiros(apenas_ativos: bool = True) -> dict[str, dict[str, Any]]:
    garantir_semente()
    sql = "SELECT nome, especialidade, folgas, ativo FROM barbeiros"
    if apenas_ativos:
        sql += " WHERE ativo = 1"
    sql += " ORDER BY nome COLLATE NOCASE"
    with db.conexao() as con:
        rows = con.execute(sql).fetchall()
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
    sql = "SELECT nome, preco, duracao_min, ativo FROM servicos"
    if apenas_ativos:
        sql += " WHERE ativo = 1"
    sql += " ORDER BY nome COLLATE NOCASE"
    with db.conexao() as con:
        rows = con.execute(sql).fetchall()
    return {r["nome"]: (float(r["preco"]), int(r["duracao_min"])) for r in rows}


def salvar_barbeiro(nome: str, especialidade: str = "", folgas: list[int] | None = None,
                    ativo: bool = True) -> None:
    nome = nome.strip()
    if not nome:
        raise ValueError("Informe o nome do barbeiro.")
    folgas = [int(d) for d in (folgas or []) if 0 <= int(d) <= 6]
    with db.conexao() as con:
        con.execute(
            """INSERT INTO barbeiros (nome, especialidade, folgas, ativo)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(nome) DO UPDATE SET
                 especialidade = excluded.especialidade,
                 folgas = excluded.folgas,
                 ativo = excluded.ativo""",
            (nome, especialidade.strip(), json.dumps(folgas, ensure_ascii=False),
             1 if ativo else 0),
        )


def remover_barbeiro(nome: str) -> None:
    with db.conexao() as con:
        con.execute("UPDATE barbeiros SET ativo = 0 WHERE nome = ?", (nome,))


def salvar_servico(nome: str, preco: float, duracao_min: int, ativo: bool = True) -> None:
    nome = nome.strip()
    if not nome:
        raise ValueError("Informe o nome do item/serviço.")
    if preco < 0:
        raise ValueError("Preço não pode ser negativo.")
    if duracao_min < 5:
        raise ValueError("Duração mínima: 5 minutos.")
    with db.conexao() as con:
        con.execute(
            """INSERT INTO servicos (nome, preco, duracao_min, ativo)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(nome) DO UPDATE SET
                 preco = excluded.preco,
                 duracao_min = excluded.duracao_min,
                 ativo = excluded.ativo""",
            (nome, float(preco), int(duracao_min), 1 if ativo else 0),
        )


def remover_servico(nome: str) -> None:
    with db.conexao() as con:
        con.execute("UPDATE servicos SET ativo = 0 WHERE nome = ?", (nome,))


def listar_despesas(limite: int = 100) -> list[dict[str, Any]]:
    with db.conexao() as con:
        rows = con.execute(
            """SELECT id, data, descricao, valor, categoria, criado_em FROM despesas
               ORDER BY data DESC, id DESC LIMIT ?""",
            (limite,),
        ).fetchall()
    return [dict(r) for r in rows]


def adicionar_despesa(data: str, descricao: str, valor: float, categoria: str = "") -> None:
    descricao = descricao.strip()
    if not descricao:
        raise ValueError("Informe a descrição da despesa.")
    if valor <= 0:
        raise ValueError("Valor da despesa deve ser maior que zero.")
    with db.conexao() as con:
        con.execute(
            """INSERT INTO despesas (data, descricao, valor, categoria)
               VALUES (?, ?, ?, ?)""",
            (data, descricao, float(valor), categoria.strip()),
        )


def apagar_despesa(despesa_id: int) -> None:
    with db.conexao() as con:
        con.execute("DELETE FROM despesas WHERE id = ?", (despesa_id,))


def total_despesas_mes(ano_mes: str) -> float:
    with db.conexao() as con:
        row = con.execute(
            "SELECT COALESCE(SUM(valor), 0) AS total FROM despesas WHERE data LIKE ?",
            (f"{ano_mes}%",),
        ).fetchone()
    return float(row["total"])
