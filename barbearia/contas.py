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
_USER_OK = re.compile(r"^[a-z0-9._-]{3,40}$")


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
    """Cria salão padrão + admin/dono iniciais se ainda não existirem.

    Idempotente: bot e painel podem chamar juntos no boot.
    """
    with db.conexao() as con:
        con.execute(
            """INSERT INTO saloes (id, slug, nome, endereco, telefone_dono, ativo)
               SELECT 1, 'principal', ?, ?, ?, 1
               WHERE NOT EXISTS (SELECT 1 FROM saloes WHERE id = 1)""",
            (config.NOME_BARBEARIA, config.ENDERECO, os.getenv("TELEFONE_DONO") or ""),
        )
        admin_user = (os.getenv("ADMIN_USER") or "admin").strip() or "admin"
        admin_pass = (os.getenv("ADMIN_SENHA") or os.getenv("PAINEL_SENHA") or "").strip()
        if admin_pass:
            con.execute(
                """INSERT INTO usuarios (username, senha_hash, papel, salao_id, ativo)
                   SELECT ?, ?, 'admin', NULL, 1
                   WHERE NOT EXISTS (SELECT 1 FROM usuarios WHERE username = ?)""",
                (admin_user, hash_senha(admin_pass), admin_user),
            )
        # dono do salão 1: username "dono" (compatível com painel antigo)
        dono_pass = (os.getenv("PAINEL_SENHA") or admin_pass or "").strip()
        if dono_pass:
            con.execute(
                """INSERT INTO usuarios (username, senha_hash, papel, salao_id, ativo)
                   SELECT 'dono', ?, 'dono', 1, 1
                   WHERE NOT EXISTS (SELECT 1 FROM usuarios WHERE username = 'dono')""",
                (hash_senha(dono_pass),),
            )
        # salão principal: grava a instância Evolution do .env se ainda estiver vazia
        inst = (os.getenv("EVOLUTION_INSTANCE") or "barbearia").strip() or "barbearia"
        con.execute(
            """UPDATE saloes SET evolution_instance = ?
               WHERE id = 1 AND (evolution_instance IS NULL OR evolution_instance = '')""",
            (inst,),
        )


def autenticar(username: str, senha: str) -> dict[str, Any] | None:
    # Usuário: maiúscula/minúscula dá no mesmo. Senha continua sensível a maiúsculas.
    username = (username or "").strip().lower()
    if not username:
        return None
    with db.conexao() as con:
        row = con.execute(
            """SELECT id, username, senha_hash, papel, salao_id, barbeiro_nome, ativo
               FROM usuarios WHERE lower(username) = ?""",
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
        "barbeiro_nome": row["barbeiro_nome"],
        "senha_hash": row["senha_hash"],
    }


def _cols_salao() -> str:
    return ("id, slug, nome, endereco, telefone_dono, ativo, criado_em, "
            "gemini_api_key, evolution_instance")


def listar_saloes(apenas_ativos: bool = True) -> list[dict[str, Any]]:
    sql = f"SELECT {_cols_salao()} FROM saloes"
    if apenas_ativos:
        sql += " WHERE ativo = 1"
    sql += " ORDER BY id"
    with db.conexao() as con:
        return [dict(r) for r in con.execute(sql).fetchall()]


def obter_salao(salao_id: int) -> dict[str, Any] | None:
    with db.conexao() as con:
        row = con.execute(
            f"SELECT {_cols_salao()} FROM saloes WHERE id = ?",
            (salao_id,),
        ).fetchone()
    return dict(row) if row else None


def _nome_instance(slug: str, salao_id: int) -> str:
    base = re.sub(r"[^a-z0-9-]", "", (slug or "").lower())[:24] or f"s{salao_id}"
    return f"salao-{salao_id}-{base}"[:60]


def limite_saloes() -> int:
    """Quantos salões ATIVOS esta VPS aguenta (cada um é uma sessão de WhatsApp na
    Evolution). Padrão 10 para o limite de 768 MB do container; aumente LIMITE_SALOES
    junto com o mem_limit da Evolution no docker-compose."""
    try:
        return max(1, int(os.getenv("LIMITE_SALOES", "10")))
    except ValueError:
        return 10


def pendencias(salao_id: int | None = None) -> list[dict[str, Any]]:
    """O que falta o salão preencher. bloqueia=True: o bot não marca até resolver."""
    sid = int(salao_id if salao_id is not None else tenancy.salao_id())
    token = tenancy.definir_salao(sid)
    try:
        out: list[dict[str, Any]] = []
        if not db.listar_servicos():
            out.append({"item": "servicos", "texto": "Cadastre os serviços e preços",
                        "link": "/servicos", "bloqueia": True})
        if not db.listar_barbeiros():
            out.append({"item": "profissionais", "texto": "Cadastre quem atende",
                        "link": "/profissionais", "bloqueia": True})
        if not db.endereco():
            out.append({"item": "endereco", "texto": "Coloque o endereço do salão",
                        "link": "/salao", "bloqueia": False})
        if not db.telefone_dono_cadastrado():
            out.append({"item": "telefone_dono", "texto": "Informe o WhatsApp do dono (recebe alertas)",
                        "link": "/salao", "bloqueia": False})
        if not gemini_api_key(sid):
            out.append({"item": "gemini", "texto": "Cole a chave Gemini (sem ela o bot "
                        "atende no modo simples, com respostas prontas)",
                        "link": "/salao", "bloqueia": False})
        return out
    finally:
        tenancy.limpar_salao(token)


def bot_pronto(salao_id: int | None = None) -> bool:
    return not any(p["bloqueia"] for p in pendencias(salao_id))


def criar_salao(slug: str, nome: str, endereco: str = "", telefone_dono: str = "") -> int:
    ativos = len(listar_saloes(apenas_ativos=True))
    if ativos >= limite_saloes():
        raise ValueError(
            f"Limite de {limite_saloes()} salões ativos nesta VPS. Desative um ou aumente "
            "LIMITE_SALOES (e a memória da Evolution no docker-compose)."
        )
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
        con.execute(
            "UPDATE saloes SET evolution_instance = ? WHERE id = ?",
            (_nome_instance(slug, sid), sid),
        )
    token = tenancy.definir_salao(sid)
    try:
        db.salvar_config("nome_salao", nome[:80])
        if endereco.strip():
            db.salvar_endereco(endereco)
        if telefone_dono.strip():
            db.salvar_telefone_dono(telefone_dono)
        # Disparos frios OFF até o dono ligar em Automações
        from barbearia import autonomia
        autonomia.salvar_followup({"modo": "off"})
        autonomia.salvar_pos({**autonomia.pos(), "modo": "off"})
        autonomia.salvar_lembrete({**autonomia.lembrete(), "modo": "manual"})
        autonomia.salvar_fila({**autonomia.fila(), "avisar_espera": False})
        autonomia.salvar_retencao({**autonomia.retencao(), "modo": "off"})
        db.salvar_config("autonomia_disparos_seguros_v1", "1")
    finally:
        tenancy.limpar_salao(token)
    return sid


def _assert_instance_livre(nome: str, salao_id: int) -> None:
    """Bloqueia colisão mesmo com salão inativo (índice único no banco)."""
    nome_l = (nome or "").strip().lower()
    if not nome_l:
        return
    with db.conexao() as con:
        row = con.execute(
            """SELECT id, ativo FROM saloes
               WHERE lower(evolution_instance) = ? AND id != ?
                 AND evolution_instance IS NOT NULL
                 AND trim(evolution_instance) != ''""",
            (nome_l, int(salao_id)),
        ).fetchone()
        if row:
            estado = "ativo" if row["ativo"] else "inativo"
            raise ValueError(
                f"Instância WhatsApp '{nome}' já está ligada ao salão "
                f"{int(row['id'])} ({estado})."
            )


def instance_evolution(salao_id: int | None = None) -> str:
    """Nome da instância WhatsApp do salão (fallback: EVOLUTION_INSTANCE no salão 1)."""
    sid = int(salao_id if salao_id is not None else tenancy.salao_id())
    salao = obter_salao(sid)
    nome = ((salao or {}).get("evolution_instance") or "").strip()
    if nome:
        return nome
    if sid == 1:
        # instalação antiga: salão principal usa a instância do .env
        return (os.getenv("EVOLUTION_INSTANCE") or "barbearia").strip() or "barbearia"
    # garante um nome estável e grava
    slug = (salao or {}).get("slug") or f"s{sid}"
    nome = _nome_instance(str(slug), sid)
    _assert_instance_livre(nome, sid)
    with db.conexao() as con:
        con.execute(
            "UPDATE saloes SET evolution_instance = ? WHERE id = ? AND "
            "(evolution_instance IS NULL OR evolution_instance = '')",
            (nome, sid),
        )
    return nome


def salao_da_instance(instance: str) -> int | None:
    nome = (instance or "").strip().lower()
    if not nome:
        return None
    with db.conexao() as con:
        rows = con.execute(
            "SELECT id FROM saloes WHERE lower(evolution_instance) = ? AND ativo = 1 "
            "ORDER BY id",
            (nome,),
        ).fetchall()
        if len(rows) > 1:
            # não deveria ocorrer com índice único; evita misturar salões
            return None
        if rows:
            return int(rows[0]["id"])
    # fallback salão 1 → instância do .env
    env_inst = (os.getenv("EVOLUTION_INSTANCE") or "barbearia").strip().lower()
    if nome == env_inst:
        return 1
    return None


def gemini_api_key(salao_id: int | None = None) -> str:
    """Chave Gemini do salão. Salão 1 cai no GEMINI_API_KEY do .env se ainda estiver vazio."""
    sid = int(salao_id if salao_id is not None else tenancy.salao_id())
    salao = obter_salao(sid) or {}
    key = (salao.get("gemini_api_key") or "").strip()
    if key:
        return key
    if sid == 1:
        return (os.getenv("GEMINI_API_KEY") or "").strip()
    return ""


def salvar_gemini_api_key(salao_id: int, api_key: str) -> None:
    key = (api_key or "").strip()
    if key and len(key) < 10:
        raise ValueError("Chave Gemini parece inválida.")
    with db.conexao() as con:
        con.execute(
            "UPDATE saloes SET gemini_api_key = ? WHERE id = ?",
            (key, int(salao_id)),
        )


def mascarar_chave(key: str) -> str:
    key = (key or "").strip()
    if not key:
        return ""
    if len(key) <= 8:
        return "••••••••"
    return f"{key[:4]}…{key[-4:]}"


def desativar_salao(salao_id: int) -> None:
    if int(salao_id) == 1:
        raise ValueError("O salão principal não pode ser desativado por aqui.")
    with db.conexao() as con:
        con.execute("UPDATE saloes SET ativo = 0 WHERE id = ?", (salao_id,))
        con.execute(
            "UPDATE usuarios SET ativo = 0 WHERE salao_id = ? AND papel = 'dono'",
            (salao_id,),
        )


def _validar_username(username: str) -> str:
    novo = (username or "").strip().lower()
    if not _USER_OK.match(novo):
        raise ValueError("Usuário: 3 a 40 caracteres (letras, números, ponto, _ ou -).")
    return novo


def _validar_senha(senha: str) -> str:
    if len(senha or "") < 4:
        raise ValueError("Senha com pelo menos 4 caracteres.")
    return senha


def criar_dono(username: str, senha: str, salao_id: int) -> None:
    username = _validar_username(username)
    _validar_senha(senha)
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


def alterar_senha(username: str, nova_senha: str) -> None:
    usuario = obter_usuario(username)
    if not usuario:
        raise ValueError("Usuário não encontrado.")
    _validar_senha(nova_senha)
    with db.conexao() as con:
        con.execute(
            "UPDATE usuarios SET senha_hash = ? WHERE username = ?",
            (hash_senha(nova_senha), usuario["username"]),
        )


def renomear_usuario(username: str, novo_username: str) -> str:
    usuario = obter_usuario(username)
    if not usuario:
        raise ValueError("Usuário não encontrado.")
    novo = _validar_username(novo_username)
    if novo == usuario["username"]:
        return novo
    with db.conexao() as con:
        if con.execute("SELECT 1 FROM usuarios WHERE username = ?", (novo,)).fetchone():
            raise ValueError("Esse usuário já existe.")
        con.execute(
            "UPDATE usuarios SET username = ? WHERE username = ?",
            (novo, usuario["username"]),
        )
    return novo


def atualizar_acesso(username: str, novo_username: str, nova_senha: str = "") -> str:
    """Troca usuário e, se informada, a senha — num passo só."""
    novo = renomear_usuario(username, novo_username)
    if (nova_senha or "").strip():
        alterar_senha(novo, nova_senha)
    return novo


def listar_donos_do_salao(salao_id: int) -> list[dict[str, Any]]:
    with db.conexao() as con:
        rows = con.execute(
            """SELECT id, username, papel, salao_id, ativo FROM usuarios
               WHERE salao_id = ? AND papel = 'dono'
               ORDER BY ativo DESC, username""",
            (int(salao_id),),
        ).fetchall()
    return [dict(r) for r in rows]


def criar_barbeiro(username: str, senha: str, salao_id: int, barbeiro_nome: str) -> None:
    """Conta de barbeiro: entra no painel e marca horários do próprio nome."""
    username = _validar_username(username)
    _validar_senha(senha)
    nome = (barbeiro_nome or "").strip()
    if not nome:
        raise ValueError("Informe o nome do profissional.")
    salao = obter_salao(salao_id)
    if not salao or not salao["ativo"]:
        raise ValueError("Salão não encontrado ou desativado.")
    token = tenancy.definir_salao(int(salao_id))
    try:
        if nome not in db.listar_barbeiros():
            raise ValueError("Esse profissional não está na equipe. Cadastre em Barbeiros.")
    finally:
        tenancy.limpar_salao(token)
    with db.conexao() as con:
        if con.execute("SELECT 1 FROM usuarios WHERE username = ?", (username,)).fetchone():
            raise ValueError("Esse usuário já existe.")
        # um login por profissional no salão
        row = con.execute(
            """SELECT username FROM usuarios
               WHERE salao_id = ? AND papel = 'barbeiro' AND barbeiro_nome = ? AND ativo = 1""",
            (int(salao_id), nome),
        ).fetchone()
        if row:
            raise ValueError(f"Já existe acesso para {nome}: usuário {row['username']}.")
        con.execute(
            """INSERT INTO usuarios
               (username, senha_hash, papel, salao_id, barbeiro_nome, ativo)
               VALUES (?, ?, 'barbeiro', ?, ?, 1)""",
            (username, hash_senha(senha), int(salao_id), nome),
        )


def listar_usuarios(salao_id: int | None = None) -> list[dict[str, Any]]:
    sql = """SELECT u.id, u.username, u.papel, u.salao_id, u.barbeiro_nome, u.ativo,
                    s.nome AS salao_nome
             FROM usuarios u
             LEFT JOIN saloes s ON s.id = u.salao_id"""
    args: tuple = ()
    if salao_id is not None:
        sql += " WHERE u.salao_id = ?"
        args = (int(salao_id),)
    sql += " ORDER BY u.papel, u.username"
    with db.conexao() as con:
        rows = con.execute(sql, args).fetchall()
    return [dict(r) for r in rows]


def obter_usuario(username: str) -> dict[str, Any] | None:
    with db.conexao() as con:
        row = con.execute(
            """SELECT id, username, papel, salao_id, barbeiro_nome, ativo
               FROM usuarios WHERE lower(username) = ?""",
            ((username or "").strip().lower(),),
        ).fetchone()
    return dict(row) if row else None


def senha_hash_de(username: str) -> str | None:
    """Hash armazenado — só para invalidar sessão após troca de senha."""
    with db.conexao() as con:
        row = con.execute(
            "SELECT senha_hash FROM usuarios WHERE lower(username) = ?",
            ((username or "").strip().lower(),),
        ).fetchone()
    return row["senha_hash"] if row else None


def acesso_barbeiro(salao_id: int, barbeiro_nome: str) -> dict[str, Any] | None:
    with db.conexao() as con:
        row = con.execute(
            """SELECT id, username, papel, salao_id, barbeiro_nome, ativo FROM usuarios
               WHERE salao_id = ? AND papel = 'barbeiro' AND barbeiro_nome = ? AND ativo = 1""",
            (int(salao_id), (barbeiro_nome or "").strip()),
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
