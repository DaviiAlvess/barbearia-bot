"""Cliente do Google Gemini com chamada de ferramentas (function calling)."""
import logging
import os
import random
import re
import time

import requests

log = logging.getLogger(__name__)

MODELO = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
# Ordem: modelos com cota livre separada / rápidos primeiro.
FALLBACKS = [
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
    "gemini-flash-latest",
]
# Teto de espera por chamada (todas as tentativas e modelos somados). Passou disso,
# o atendente responde no modo reserva em vez de deixar o cliente no vácuo.
PRAZO_TOTAL_SEG = float(os.getenv("GEMINI_PRAZO_SEG", "40"))
URL = "https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent"


class ErroIA(Exception):
    pass


def _modelo_sugerido(erro: str) -> str | None:
    """Extrai models/xxx da mensagem de 404 do Google, se houver."""
    m = re.search(r"models/([a-z0-9.\-]+)", erro or "", re.I)
    return m.group(1) if m else None


# thoughtSignature: Gemini 3.x exige de volta em functionCall (senão HTTP 400).
_CAMPOS_PART = (
    "text", "functionCall", "functionResponse", "inlineData", "fileData",
    "thoughtSignature", "thought_signature",
)


def _limpar_part(p: dict) -> dict | None:
    """Mantém campos que a API aceita de volta, inclusive thoughtSignature."""
    if not isinstance(p, dict):
        return None
    out = {k: p[k] for k in _CAMPOS_PART if k in p and p[k] not in (None, "", [], {})}
    return out or None


def _part_ferramenta_ok(p: dict) -> bool:
    """functionCall sem assinatura quebra o próximo turno no Gemini 3.x."""
    if "functionCall" not in p:
        return True
    return bool(p.get("thoughtSignature") or p.get("thought_signature"))


def _sanitizar_historico(historico: list) -> list:
    """Remove turnos inválidos que geram HTTP 400 (parts vazias, roles quebradas)."""
    limpo = []
    for h in historico or []:
        if not isinstance(h, dict):
            continue
        parts = []
        for p in h.get("parts") or []:
            lp = _limpar_part(p)
            if not lp:
                continue
            # Histórico antigo sem assinatura: descarta o functionCall (mantém texto).
            if "functionCall" in lp and not _part_ferramenta_ok(lp):
                if "text" in lp:
                    parts.append({"text": lp["text"]})
                continue
            parts.append(lp)
        if not parts:
            continue
        role = h.get("role") or "user"
        limpo.append({"role": role, "parts": parts})
    # functionResponse órfã (sem functionCall anterior) também gera 400
    out = []
    esperando_resp = False
    for h in limpo:
        tem_fc = any("functionCall" in p for p in h["parts"])
        tem_fr = any("functionResponse" in p for p in h["parts"])
        if tem_fr and not esperando_resp:
            # só texto, se houver
            so_texto = [p for p in h["parts"] if "text" in p]
            if so_texto:
                out.append({"role": h["role"], "parts": so_texto})
            continue
        out.append(h)
        esperando_resp = tem_fc
        if tem_fr:
            esperando_resp = False
    while out and out[0]["role"] == "user" and any("functionResponse" in p for p in out[0]["parts"]):
        out = out[1:]
    return out


class Gemini:
    def __init__(self, api_key=None, modelo=None, temperatura=0.4):
        # Temperatura baixa: menos alucinação de serviço/data/horário
        self.api_key = api_key or os.getenv("GEMINI_API_KEY")
        if not self.api_key:
            raise ErroIA("Configure GEMINI_API_KEY no arquivo .env")
        self.modelo = modelo or MODELO
        self.temperatura = temperatura

    def _modelos_candidatos(self) -> list[str]:
        vistos: set[str] = set()
        out: list[str] = []
        for m in [self.modelo, *FALLBACKS]:
            if m and m not in vistos:
                vistos.add(m)
                out.append(m)
        return out

    def _montar_corpo(self, instrucoes, historico, ferramentas, com_thinking: bool):
        cfg = {
            "temperature": self.temperatura,
            "maxOutputTokens": 1024,
        }
        if com_thinking:
            # Só em modelos 2.5 que aceitam; 3.5-flash-lite rejeita (400)
            cfg["thinkingConfig"] = {"thinkingBudget": 0}
        return {
            "systemInstruction": {"parts": [{"text": instrucoes}]},
            "contents": _sanitizar_historico(historico),
            "tools": [{"functionDeclarations": ferramentas}] if ferramentas else [],
            "generationConfig": cfg,
        }

    def gerar(self, instrucoes, historico, ferramentas):
        """Retorna o 'content' do modelo: {"role": "model", "parts": [...]}"""
        ultimo_erro = None
        limite = time.monotonic() + PRAZO_TOTAL_SEG
        candidatos = self._modelos_candidatos()
        i = 0
        while i < len(candidatos):
            modelo = candidatos[i]
            # 3.5-lite rejeita thinkingConfig; 2.5 gosta de thinkingBudget=0.
            # Ordem: sem thinking primeiro (mais compatível), depois com.
            for com_thinking in (False, True):
                corpo = self._montar_corpo(instrucoes, historico, ferramentas, com_thinking)
                for tentativa in range(3):
                    resta = limite - time.monotonic()
                    if resta < 3:
                        raise ErroIA(f"Prazo esgotado ({PRAZO_TOTAL_SEG:.0f}s): {ultimo_erro}")
                    try:
                        r = requests.post(
                            URL.format(modelo=modelo),
                            headers={"x-goog-api-key": self.api_key, "Content-Type": "application/json"},
                            json=corpo, timeout=min(35, resta),
                        )
                        if r.status_code == 200:
                            if modelo != self.modelo:
                                log.warning("Modelo %s indisponível; usando %s", self.modelo, modelo)
                                self.modelo = modelo
                            dados = r.json()
                            cands = dados.get("candidates") or []
                            if not cands or "content" not in cands[0]:
                                raise ErroIA(f"Resposta vazia: {dados.get('promptFeedback')}")
                            conteudo = cands[0]["content"]
                            conteudo.setdefault("role", "model")
                            conteudo.setdefault("parts", [])
                            if not conteudo["parts"]:
                                # MAX_TOKENS / thinking comeu a resposta — tenta sem thinking ou próximo
                                ultimo_erro = "Resposta sem parts"
                                break
                            return conteudo
                        ultimo_erro = f"HTTP {r.status_code}: {r.text[:400]}"
                        if r.status_code == 404:
                            sugerido = _modelo_sugerido(r.text)
                            if sugerido and sugerido not in candidatos:
                                candidatos.append(sugerido)
                            break  # próximo modelo
                        if r.status_code == 400:
                            # argumento inválido: troca rápido (thinking/modelo) — sem esperar
                            log.warning("Gemini 400 em %s (thinking=%s): %s",
                                        modelo, com_thinking, r.text[:200])
                            break
                        if r.status_code == 429:
                            # cota: espera curto e, se persistir, troca de modelo
                            log.warning("Gemini 429 (cota) em %s: tentativa %s", modelo, tentativa + 1)
                            time.sleep(min(3, 1.2 ** tentativa) + random.random() * 0.4)
                            continue
                        if r.status_code not in (500, 502, 503, 504):
                            raise ErroIA(ultimo_erro)
                    except ErroIA:
                        raise
                    except requests.RequestException as e:
                        ultimo_erro = str(e)
                        time.sleep(min(2.5, 1.3 ** tentativa) + random.random() * 0.3)
                        continue
                    time.sleep(min(2.5, 1.3 ** tentativa) + random.random() * 0.3)
                else:
                    continue
                # saiu do for tentativa com break → próximo com_thinking ou modelo
            i += 1
        raise ErroIA(ultimo_erro or "Falha ao chamar o Gemini")
