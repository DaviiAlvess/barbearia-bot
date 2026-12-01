"""Saloes e usuários (admin global + dono por salão)."""
from __future__ import annotations

import hashlib
import os
import re
import secrets
from typing import Any

import config
from barbearia import db, tenancy

_SLUG_OK = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def hash_senha(senha: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"), salt, 200_000)
    return f"{salt.hex()}:{dk.hex()}"


def verificar_senha(senha: str, armazenado: str) -> bool:
    try:
        salt_hex, dk_hex = armazenado.split(":", 1)
        salt = bytes.fromhex(salt_hex)
        esperado = bytes.fromhex(dk_hex)
    except (ValueError, AttributeError):
        return False
    dk = hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"), salt, 200_000)
    return secrets.compare_digest(dk, esperado)


def garantir_plataforma() -> None:
    """Cria salão padrão + admin/dono iniciais se ainda não existirem."""
    with db.conexao() as con:
        n = con.execute("SELECT COUNT(*) AS n FROM saloes").fetchone()["n"]
        if n == 0:
            con.execute(
                """INSERT INTO saloes (id, slug, nome, endereco, telefone_dono, ativo)
                   VALUES (1, 'principal', ?, ?, ?, 1)""",
                (config.NOME_BARBEARIA, config.ENDERECO, os.getenv("TELEFONE_DONO") or ""),
            )
        admin_user = (os.getenv("ADMIN_USER") or "admin").strip() or "admin"
        admin_pass = (os.getenv("ADMIN_SENHA") or os.getenv("PAINEL_SENHA") or "").strip()
        if admin_pass and not con.execute(
            "SELECT 1 FROM usuarios WHERE username = ?", (admin_user,)
        ).fetchone():
            con.execute(
                """INSERT INTO usuarios (username, senha_hash, papel, salao_id, ativo)
                   VALUES (?, ?, 'admin', NULL, 1)""",
                (admin_user, hash_senha(admin_pass)),
            )
        # dono do salão 1: username "dono" (compatível com painel antigo)
        dono_pass = (os.getenv("PAINEL_SENHA") or admin_pass or "").strip()
        if dono_pass and not con.execute(
            "SELECT 1 FROM usuarios WHERE username = ?", ("dono",)
        ).fetchone():
            con.execute(
                """INSERT INTO usuarios (username, senha_hash, papel, salao_id, ativo)
                   VALUES ('dono', ?, 'dono', 1, 1)""",
                (hash_senha(dono_pass),),
            )


def autenticar(username: str, senha: str) -> dict[str, Any] | None:
    username = (username or "").strip()
    with db.conexao() as con:
        row = con.execute(
            """SELECT id, username, senha_hash, papel, salao_id, ativo FROM usuarios
               WHERE username = ?""",
            (username,),
        ).fetchone()
    if not row or not row["ativo"]:
        return None
    if not verificar_senha(senha, row["senha_hash"]):
        return None
    return {
        "id": row["id"],
        "username": row["username"],
        "papel": row["papel"],
        "salao_id": row["salao_id"],
    }


def listar_saloes(apenas_ativos: bool = True) -> list[dict[str, Any]]:
    sql = "SELECT id, slug, nome, endereco, telefone_dono, ativo, criado_em FROM saloes"
    if apenas_ativos:
        sql += " WHERE ativo = 1"
    sql += " ORDER BY id"
    with db.conexao() as con:
        return [dict(r) for r in con.execute(sql).fetchall()]


def obter_salao(salao_id: int) -> dict[str, Any] | None:
    with db.conexao() as con:
        row = con.execute(
            "SELECT id, slug, nome, endereco, telefone_dono, ativo FROM saloes WHERE id = ?",
            (salao_id,),
        ).fetchone()
    return dict(row) if row else None


def criar_salao(slug: str, nome: str, endereco: str = "", telefone_dono: str = "") -> int:
    slug = slug.strip().lower()
    nome = nome.strip()
    if not _SLUG_OK.match(slug):
        raise ValueError("Slug inválido. Use letras minúsculas, números e hífen.")
    if not nome:
        raise ValueError("Informe o nome do salão.")
    with db.conexao() as con:
        cur = con.execute(
            """INSERT INTO saloes (slug, nome, endereco, telefone_dono, ativo)
               VALUES (?, ?, ?, ?, 1)""",
            (slug, nome, endereco.strip(), telefone_dono.strip()),
        )
        sid = int(cur.lastrowid)
    # cadastro do salão nas configurações dele (serviços/equipe caem no padrão do config.py)
    token = tenancy.definir_salao(sid)
    try:
        db.salvar_config("nome_salao", nome[:80])
        if endereco.strip():
            db.salvar_endereco(endereco)
        if telefone_dono.strip():
            db.salvar_telefone_dono(telefone_dono)
    finally:
        tenancy.limpar_salao(token)
    return sid


def desativar_salao(salao_id: int) -> None:
    if int(salao_id) == 1:
        raise ValueError("O salão principal não pode ser desativado por aqui.")
    with db.conexao() as con:
        con.execute("UPDATE saloes SET ativo = 0 WHERE id = ?", (salao_id,))
        con.execute(
            "UPDATE usuarios SET ativo = 0 WHERE salao_id = ? AND papel = 'dono'",
            (salao_id,),
        )


def criar_dono(username: str, senha: str, salao_id: int) -> None:
    username = username.strip().lower()
    if not re.match(r"^[a-z0-9._-]{3,40}$", username):
        raise ValueError("Usuário: 3–40 caracteres (letras, números, . _ -).")
    if len(senha) < 6:
        raise ValueError("Senha com pelo menos 6 caracteres.")
    salao = obter_salao(salao_id)
    if not salao or not salao["ativo"]:
        raise ValueError("Salão não encontrado ou desativado.")
    with db.conexao() as con:
        if con.execute("SELECT 1 FROM usuarios WHERE username = ?", (username,)).fetchone():
            raise ValueError("Esse usuário já existe.")
        con.execute(
            """INSERT INTO usuarios (username, senha_hash, papel, salao_id, ativo)
               VALUES (?, ?, 'dono', ?, 1)""",
            (username, hash_senha(senha), salao_id),
        )


def listar_usuarios() -> list[dict[str, Any]]:
    with db.conexao() as con:
        rows = con.execute(
            """SELECT u.id, u.username, u.papel, u.salao_id, u.ativo, s.nome AS salao_nome
               FROM usuarios u
               LEFT JOIN saloes s ON s.id = u.salao_id
               ORDER BY u.papel, u.username""",
        ).fetchall()
    return [dict(r) for r in rows]


def obter_usuario(username: str) -> dict[str, Any] | None:
    with db.conexao() as con:
        row = con.execute(
            "SELECT id, username, papel, salao_id, ativo FROM usuarios WHERE username = ?",
            ((username or "").strip(),),
        ).fetchone()
    return dict(row) if row else None


def desativar_usuario(username: str) -> None:
    usuario = obter_usuario(username)
    if not usuario:
        raise ValueError("Usuário não encontrado.")
    if usuario["papel"] == "admin":
        raise ValueError("O admin não pode ser desativado por aqui.")
    with db.conexao() as con:
        con.execute("UPDATE usuarios SET ativo = 0 WHERE username = ?", (usuario["username"],))


def resumo_salao(salao_id: int) -> dict[str, Any]:
    with db.conexao() as con:
        ag = con.execute(
            """SELECT COUNT(*) AS n FROM agendamentos
               WHERE salao_id = ? AND status = 'confirmado' AND inicio >= date('now')""",
            (salao_id,),
        ).fetchone()["n"]
    token = tenancy.definir_salao(salao_id)
    try:
        nome = db.nome_salao()
        barbeiros = len(db.listar_barbeiros())
        servicos = len(db.listar_servicos())
    finally:
        tenancy.limpar_salao(token)
    return {"agendamentos_futuros": ag, "barbeiros": barbeiros, "servicos": servicos, "nome": nome}
