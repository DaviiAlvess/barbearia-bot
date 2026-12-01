"""Banco de dados SQLite multi-salão: clientes, agenda, catálogo, contas."""
from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from barbearia import tenancy

CAMINHO_BANCO = os.getenv("BANCO", "barbearia.db")

ESQUEMA = """
CREATE TABLE IF NOT EXISTS saloes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,
    nome TEXT NOT NULL,
    endereco TEXT NOT NULL DEFAULT '',
    telefone_dono TEXT NOT NULL DEFAULT '',
    ativo INTEGER NOT NULL DEFAULT 1,
    criado_em TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS usuarios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    senha_hash TEXT NOT NULL,
    papel TEXT NOT NULL,              -- admin | dono
    salao_id INTEGER,                -- NULL = admin global
    ativo INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (salao_id) REFERENCES saloes(id)
);

CREATE TABLE IF NOT EXISTS clientes (
    salao_id INTEGER NOT NULL,
    telefone TEXT NOT NULL,
    nome TEXT,
    barbeiro_preferido TEXT,
    observacoes TEXT,
    aceita_mensagens INTEGER NOT NULL DEFAULT 1,
    criado_em TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (salao_id, telefone)
);

CREATE TABLE IF NOT EXISTS agendamentos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    salao_id INTEGER NOT NULL,
    telefone TEXT NOT NULL,
    nome_cliente TEXT,
    barbeiro TEXT NOT NULL,
    servico TEXT NOT NULL,
    preco REAL,
    inicio TEXT NOT NULL,
    fim TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'confirmado',
    lembrete_vespera INTEGER NOT NULL DEFAULT 0,
    lembrete_proximo INTEGER NOT NULL DEFAULT 0,
    pedido_avaliacao INTEGER NOT NULL DEFAULT 0,
    nota INTEGER,
    comentario TEXT,
    criado_em TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_ag_salao_inicio ON agendamentos (salao_id, barbeiro, inicio);
CREATE INDEX IF NOT EXISTS idx_ag_salao_telefone ON agendamentos (salao_id, telefone);

CREATE TABLE IF NOT EXISTS conversas (
    salao_id INTEGER NOT NULL,
    telefone TEXT NOT NULL,
    historico TEXT NOT NULL DEFAULT '[]',
    atualizado_em REAL NOT NULL,
    humano_ate REAL NOT NULL DEFAULT 0,
    avisos TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (salao_id, telefone)
);

CREATE TABLE IF NOT EXISTS lista_espera (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    salao_id INTEGER NOT NULL,
    telefone TEXT NOT NULL,
    data TEXT NOT NULL,
    servico TEXT NOT NULL,
    barbeiro TEXT,
    avisado INTEGER NOT NULL DEFAULT 0,
    criado_em TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS bloqueios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    salao_id INTEGER NOT NULL,
    data TEXT NOT NULL,
    barbeiro TEXT,
    motivo TEXT
);

CREATE TABLE IF NOT EXISTS barbeiros (
    salao_id INTEGER NOT NULL,
    nome TEXT NOT NULL,
    especialidade TEXT NOT NULL DEFAULT '',
    folgas TEXT NOT NULL DEFAULT '[]',
    ativo INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (salao_id, nome)
);

CREATE TABLE IF NOT EXISTS servicos (
    salao_id INTEGER NOT NULL,
    nome TEXT NOT NULL,
    preco REAL NOT NULL,
    duracao_min INTEGER NOT NULL,
    ativo INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (salao_id, nome)
);

CREATE TABLE IF NOT EXISTS despesas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    salao_id INTEGER NOT NULL,
    data TEXT NOT NULL,
    descricao TEXT NOT NULL,
    valor REAL NOT NULL,
    categoria TEXT NOT NULL DEFAULT '',
    criado_em TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_despesas_salao_data ON despesas (salao_id, data);
"""

# migrações de colunas em bancos antigos (antes do multi-salão)
MIGRACOES = {
    "conversas": {"avisos": "TEXT NOT NULL DEFAULT '[]'"},
    "clientes": {"aceita_mensagens": "INTEGER NOT NULL DEFAULT 1"},
    "agendamentos": {
        "lembrete_vespera": "INTEGER NOT NULL DEFAULT 0",
        "lembrete_proximo": "INTEGER NOT NULL DEFAULT 0",
        "pedido_avaliacao": "INTEGER NOT NULL DEFAULT 0",
        "nota": "INTEGER",
        "comentario": "TEXT",
    },
}


def _colunas(con: sqlite3.Connection, tabela: str) -> set[str]:
    return {r["name"] for r in con.execute(f"PRAGMA table_info({tabela})")}


def _tabelas(con: sqlite3.Connection) -> set[str]:
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _sid() -> int:
    return int(tenancy.salao_id())


def _garantir_salao_id(con: sqlite3.Connection) -> None:
    """Adiciona salao_id=1 em tabelas legadas ou recria PKs compostas."""
    # clientes
    if "clientes" in _tabelas(con) and "salao_id" not in _colunas(con, "clientes"):
        con.execute("ALTER TABLE clientes RENAME TO clientes__old")
        con.execute(
            """CREATE TABLE clientes (
                salao_id INTEGER NOT NULL,
                telefone TEXT NOT NULL,
                nome TEXT,
                barbeiro_preferido TEXT,
                observacoes TEXT,
                aceita_mensagens INTEGER NOT NULL DEFAULT 1,
                criado_em TEXT DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (salao_id, telefone)
            )"""
        )
        cols = _colunas(con, "clientes__old")
        aceita = "aceita_mensagens" if "aceita_mensagens" in cols else "1"
        con.execute(
            f"""INSERT INTO clientes
                (salao_id, telefone, nome, barbeiro_preferido, observacoes, aceita_mensagens, criado_em)
                SELECT 1, telefone, nome, barbeiro_preferido, observacoes, {aceita},
                       COALESCE(criado_em, CURRENT_TIMESTAMP) FROM clientes__old"""
        )
        con.execute("DROP TABLE clientes__old")

    # conversas
    if "conversas" in _tabelas(con) and "salao_id" not in _colunas(con, "conversas"):
        con.execute("ALTER TABLE conversas RENAME TO conversas__old")
        con.execute(
            """CREATE TABLE conversas (
                salao_id INTEGER NOT NULL,
                telefone TEXT NOT NULL,
                historico TEXT NOT NULL DEFAULT '[]',
                atualizado_em REAL NOT NULL,
                humano_ate REAL NOT NULL DEFAULT 0,
                avisos TEXT NOT NULL DEFAULT '[]',
                PRIMARY KEY (salao_id, telefone)
            )"""
        )
        cols = _colunas(con, "conversas__old")
        avisos = "avisos" if "avisos" in cols else "'[]'"
        con.execute(
            f"""INSERT INTO conversas
                (salao_id, telefone, historico, atualizado_em, humano_ate, avisos)
                SELECT 1, telefone, historico, atualizado_em, humano_ate, {avisos}
                FROM conversas__old"""
        )
        con.execute("DROP TABLE conversas__old")

    # barbeiros
    if "barbeiros" in _tabelas(con) and "salao_id" not in _colunas(con, "barbeiros"):
        con.execute("ALTER TABLE barbeiros RENAME TO barbeiros__old")
        con.execute(
            """CREATE TABLE barbeiros (
                salao_id INTEGER NOT NULL,
                nome TEXT NOT NULL,
                especialidade TEXT NOT NULL DEFAULT '',
                folgas TEXT NOT NULL DEFAULT '[]',
                ativo INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY (salao_id, nome)
            )"""
        )
        con.execute(
            """INSERT INTO barbeiros (salao_id, nome, especialidade, folgas, ativo)
               SELECT 1, nome, especialidade, folgas, ativo FROM barbeiros__old"""
        )
        con.execute("DROP TABLE barbeiros__old")

    # servicos
    if "servicos" in _tabelas(con) and "salao_id" not in _colunas(con, "servicos"):
        con.execute("ALTER TABLE servicos RENAME TO servicos__old")
        con.execute(
            """CREATE TABLE servicos (
                salao_id INTEGER NOT NULL,
                nome TEXT NOT NULL,
                preco REAL NOT NULL,
                duracao_min INTEGER NOT NULL,
                ativo INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY (salao_id, nome)
            )"""
        )
        con.execute(
            """INSERT INTO servicos (salao_id, nome, preco, duracao_min, ativo)
               SELECT 1, nome, preco, duracao_min, ativo FROM servicos__old"""
        )
        con.execute("DROP TABLE servicos__old")

    for tabela in ("agendamentos", "lista_espera", "bloqueios", "despesas"):
        if tabela in _tabelas(con) and "salao_id" not in _colunas(con, tabela):
            con.execute(f"ALTER TABLE {tabela} ADD COLUMN salao_id INTEGER NOT NULL DEFAULT 1")


@contextmanager
def conexao(imediata: bool = False) -> Iterator[sqlite3.Connection]:
    con = sqlite3.connect(CAMINHO_BANCO, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        if imediata:
            con.execute("BEGIN IMMEDIATE")
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def criar_tabelas() -> None:
    with conexao() as con:
        # banco legado: migrar PKs antes do CREATE IF NOT EXISTS (já com salao_id)
        _garantir_salao_id(con)
        con.executescript(ESQUEMA)
        for tabela, colunas in MIGRACOES.items():
            if tabela not in _tabelas(con):
                continue
            existentes = _colunas(con, tabela)
            for nome, tipo in colunas.items():
                if nome not in existentes:
                    con.execute(f"ALTER TABLE {tabela} ADD COLUMN {nome} {tipo}")
        _garantir_salao_id(con)
    from barbearia import catalogo, contas
    contas.garantir_plataforma()
    # semente do salão atual (bot) ou salão 1
    token = tenancy.definir_salao(tenancy.salao_id(obrigatorio=False) or 1)
    try:
        catalogo.garantir_semente()
    finally:
        tenancy.limpar_salao(token)


# ---------- clientes ----------
def obter_cliente(telefone: str) -> dict[str, Any] | None:
    sid = _sid()
    with conexao() as con:
        row = con.execute(
            "SELECT * FROM clientes WHERE salao_id = ? AND telefone = ?",
            (sid, telefone),
        ).fetchone()
        return dict(row) if row else None


def salvar_cliente(telefone: str, nome: str | None = None, barbeiro_preferido: str | None = None,
                   observacoes: str | None = None) -> None:
    sid = _sid()
    with conexao() as con:
        con.execute(
            "INSERT OR IGNORE INTO clientes (salao_id, telefone) VALUES (?, ?)",
            (sid, telefone),
        )
        for campo, valor in (("nome", nome), ("barbeiro_preferido", barbeiro_preferido),
                             ("observacoes", observacoes)):
            if valor:
                con.execute(
                    f"UPDATE clientes SET {campo} = ? WHERE salao_id = ? AND telefone = ?",
                    (valor, sid, telefone),
                )


def definir_aceita_mensagens(telefone: str, aceita: bool) -> None:
    sid = _sid()
    with conexao() as con:
        con.execute(
            "INSERT OR IGNORE INTO clientes (salao_id, telefone) VALUES (?, ?)",
            (sid, telefone),
        )
        con.execute(
            "UPDATE clientes SET aceita_mensagens = ? WHERE salao_id = ? AND telefone = ?",
            (1 if aceita else 0, sid, telefone),
        )


def aceita_mensagens(telefone: str) -> bool:
    cliente = obter_cliente(telefone)
    return cliente is None or bool(cliente.get("aceita_mensagens", 1))


def ultimo_atendimento(telefone: str) -> dict[str, Any] | None:
    sid = _sid()
    with conexao() as con:
        row = con.execute(
            """SELECT servico, barbeiro, inicio FROM agendamentos
               WHERE salao_id = ? AND telefone = ? AND status = 'confirmado'
               ORDER BY inicio DESC LIMIT 1""",
            (sid, telefone),
        ).fetchone()
        return dict(row) if row else None


# ---------- conversas ----------
def carregar_conversa(telefone: str) -> tuple[list[dict], float, float]:
    sid = _sid()
    with conexao() as con:
        row = con.execute(
            "SELECT * FROM conversas WHERE salao_id = ? AND telefone = ?",
            (sid, telefone),
        ).fetchone()
        if not row:
            return [], 0.0, 0.0
        return json.loads(row["historico"]), row["atualizado_em"], row["humano_ate"]


def salvar_conversa(telefone: str, historico: list[dict], agora: float) -> None:
    sid = _sid()
    with conexao() as con:
        con.execute(
            """INSERT INTO conversas (salao_id, telefone, historico, atualizado_em)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(salao_id, telefone) DO UPDATE SET
                 historico = excluded.historico,
                 atualizado_em = excluded.atualizado_em""",
            (sid, telefone, json.dumps(historico, ensure_ascii=False), agora),
        )


def guardar_aviso(telefone: str, texto: str) -> None:
    sid = _sid()
    with conexao() as con:
        con.execute(
            """INSERT OR IGNORE INTO conversas (salao_id, telefone, atualizado_em)
               VALUES (?, ?, 0)""",
            (sid, telefone),
        )
        row = con.execute(
            "SELECT avisos FROM conversas WHERE salao_id = ? AND telefone = ?",
            (sid, telefone),
        ).fetchone()
        avisos = (json.loads(row["avisos"]) + [texto])[-3:]
        con.execute(
            "UPDATE conversas SET avisos = ? WHERE salao_id = ? AND telefone = ?",
            (json.dumps(avisos, ensure_ascii=False), sid, telefone),
        )


def pegar_avisos(telefone: str) -> list[str]:
    sid = _sid()
    with conexao() as con:
        row = con.execute(
            "SELECT avisos FROM conversas WHERE salao_id = ? AND telefone = ?",
            (sid, telefone),
        ).fetchone()
        if not row:
            return []
        con.execute(
            "UPDATE conversas SET avisos = '[]' WHERE salao_id = ? AND telefone = ?",
            (sid, telefone),
        )
        return json.loads(row["avisos"])


def pausar_bot(telefone: str, ate: float) -> None:
    sid = _sid()
    with conexao() as con:
        con.execute(
            """INSERT INTO conversas (salao_id, telefone, historico, atualizado_em, humano_ate)
               VALUES (?, ?, '[]', 0, ?)
               ON CONFLICT(salao_id, telefone) DO UPDATE SET humano_ate = excluded.humano_ate""",
            (sid, telefone, ate),
        )


def apagar_dados_cliente(telefone: str) -> None:
    sid = _sid()
    with conexao() as con:
        con.execute("DELETE FROM clientes WHERE salao_id = ? AND telefone = ?", (sid, telefone))
        con.execute("DELETE FROM conversas WHERE salao_id = ? AND telefone = ?", (sid, telefone))
        con.execute("DELETE FROM lista_espera WHERE salao_id = ? AND telefone = ?", (sid, telefone))
        con.execute(
            """UPDATE agendamentos SET nome_cliente = 'anônimo', telefone = 'removido',
               comentario = NULL WHERE salao_id = ? AND telefone = ?""",
            (sid, telefone),
        )
