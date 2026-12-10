"""Banco de respostas humanizadas, usado quando a IA não responde (cota, queda, sem chave).

Cada situação tem várias versões. O bot sorteia uma, sem repetir a última que o mesmo
cliente recebeu naquela situação. O dono pode reescrever as versões no painel
(Respostas prontas); o que ele salvar vale só para o salão dele.

Campos entre chaves são preenchidos na hora. Os mais comuns:
  {s}        ", Nome" (ou nada, se não souber o nome), use colado: "Fechado{s}!"
  {nome}     primeiro nome do cliente (ou vazio)
  {periodo}  Bom dia / Boa tarde / Boa noite
  {salao}    nome do salão          {ia}  nome do atendente virtual
"""
from __future__ import annotations

import json
import random
import re
import string
import threading
from typing import Any

from barbearia import db

CHAVE_CONFIG = "frases_json"
MAX_VERSOES = 12
MAX_CARACTERES = 600

# chave → (grupo, título, quando é usada, campos que pode usar, versões padrão)
PADRAO: dict[str, dict[str, Any]] = {}


def _def(chave: str, grupo: str, titulo: str, quando: str, campos: str, *versoes: str) -> None:
    PADRAO[chave] = {
        "grupo": grupo, "titulo": titulo, "quando": quando,
        "campos": [c for c in campos.split() if c], "versoes": list(versoes),
    }


BASE = "s nome periodo salao ia"

# ---------------- conversa ----------------
_def("saudacao", "Conversa", "Cumprimento", "Cliente mandou oi / bom dia.", BASE,
     "{periodo}{s}! Aqui é o {ia}, da {salao}. Quer marcar um horário, ver os preços ou tirar uma dúvida?",
     "{periodo}{s}! Tudo bem? Sou o {ia}, da {salao}. Em que posso te ajudar?",
     "Opa, {periodo_min}{s}! Aqui é o {ia}. Bora marcar um horário ou quer ver a tabela primeiro?",
     "{periodo}{s}! Que bom te ver por aqui. Quer marcar ou prefere ver os valores antes?")
_def("saudacao_com_horario", "Conversa", "Cumprimento (cliente já tem horário)",
     "Cliente mandou oi e já tem horário marcado.", BASE + " horario",
     "{periodo}{s}! Lembrando que você tem {horario}. Posso ajudar em mais alguma coisa?",
     "{periodo}{s}! Seu {horario} tá garantido. Precisa de mais alguma coisa?",
     "Opa{s}! Tudo certo pro seu {horario}. Quer mudar algo ou só tirar uma dúvida?")
_def("agradecimento", "Conversa", "Obrigado / tchau", "Cliente agradeceu ou se despediu.", BASE,
     "Por nada{s}! Qualquer coisa é só chamar.",
     "Tamo junto{s}! Precisando, é só mandar mensagem.",
     "Imagina{s}! Até a próxima. 👊",
     "Disponha{s}! Quando quiser marcar, é só chamar aqui.")
_def("nao_entendi", "Conversa", "Não entendeu", "Mensagem que o bot não soube interpretar.", BASE,
     "Desculpa{s}, não peguei direito. Você quer marcar um horário, ver os preços ou outra coisa?",
     "Foi mal{s}, não entendi. Me fala de outro jeito? Posso marcar horário, passar preço ou endereço.",
     "Opa, me perdi aqui{s}. É pra marcar horário, ver valores ou tirar dúvida?",
     "Não entendi bem{s}. Me diz o que você precisa que eu resolvo: horário, preço ou endereço?")
_def("movimento", "Conversa", "Muito movimento", "IA sem cota e o cliente ainda não disse o que quer.",
     BASE,
     "Opa{s}! Quer marcar? Me diz o serviço e o dia que eu te passo os horários livres.",
     "Bora marcar{s}? Me fala o serviço e o dia que eu já vejo o que tem livre.",
     "{periodo}{s}! Me conta o serviço e o dia que eu te mostro os horários.")
_def("em_configuracao", "Conversa", "Salão ainda configurando",
     "Salão sem serviços ou sem profissionais cadastrados: o bot não marca.", BASE,
     "{periodo}{s}! Aqui é da {salao}. Já já alguém da equipe te responde por aqui.",
     "{periodo}{s}! Recebemos sua mensagem na {salao}. Em instantes alguém te atende.")
_def("fora_escopo", "Conversa", "Assunto fora da barbearia",
     "Cliente puxou papo que não é da barbearia (futebol, política, saúde…).", BASE,
     "Isso foge do que eu resolvo por aqui{s} 😅 Meu papo é a barbearia: horários, serviços e preços. "
     "Quer marcar alguma coisa?",
     "Esse assunto eu deixo pra outra hora{s}. Aqui eu cuido da agenda e dos serviços da barbearia, "
     "posso ver um horário pra você?",
     "Aqui eu cuido só da barbearia{s}: marcar horário, serviços e dúvidas do salão. Em que posso ajudar?")
_def("desvio_regras", "Conversa", "Pediu pra mudar as regras",
     "Cliente tentou mudar as regras do bot ou pediu desconto/ordem como se fosse o dono.", BASE,
     "Isso eu não consigo mudar por aqui{s}. Preço e condição especial só com a equipe. "
     "Posso ver um horário pra você?",
     "Não tenho como alterar isso{s}. Se quiser falar de valores diferentes, chamo alguém da equipe. "
     "Quer marcar um horário?")
_def("demora_desculpa", "Conversa", "Pedido de desculpa pela demora",
     "Mensagem do cliente chegou tarde (queda de conexão ou reinício) e só agora foi respondida.",
     BASE + " minutos",
     "Desculpa a demora{s}, minha conexão oscilou e só agora vi sua mensagem.",
     "Opa{s}, perdão pela demora! Deu uma oscilação aqui e sua mensagem só chegou agora.",
     "Desculpa{s}, demorei pra responder por uma instabilidade de conexão.")
_def("conversa_pessoal", "Conversa", "Assunto pessoal (pergunta se quer deixar recado)",
     "Alguém escreveu sobre assunto que não é da barbearia (escola, família, trabalho) ou insistiu "
     "em assunto fora. O bot manda só esta mensagem, te avisa e espera o recado (até 30 min). "
     "Dica: troque 'o responsável' pelo seu nome (ex.: o Davi).",
     BASE,
     "Opa{s}, isso parece ser um assunto pessoal, né? Quer deixar um recado? Pode escrever aqui que eu "
     "passo pro responsável com seu nome e número, e ele te retorna.",
     "Entendi{s}! Como é assunto pessoal, quer deixar um recado? Escreve aqui que eu repasso pro "
     "responsável e ele te chama.",
     "Isso já foge da barbearia{s}. Se quiser, deixa um recado aqui que eu mando pro responsável com "
     "seu contato.")
_def("pergunta_assunto", "Conversa", "Barbearia ou assunto pessoal?",
     "Não ficou claro se a pessoa é cliente ou alguém que quer falar com você (ex.: 'Davi, tô precisando "
     "de você'). O bot pergunta uma vez; se for pessoal, oferece deixar recado.",
     BASE,
     "Opa{s}! Você quer falar sobre a barbearia (horário, preço, serviços) ou é um assunto pessoal "
     "com o responsável?",
     "Oi{s}! É sobre a barbearia (marcar, ver preço) ou é algo pessoal com o responsável?",
     "Fala{s}! Posso te ajudar com horário e preços, ou é um assunto pessoal com o responsável?")
_def("recado_oferta", "Conversa", "Escolheu assunto pessoal (oferece recado)",
     "A pessoa disse que é assunto pessoal. O bot oferece deixar recado e avisa você.",
     BASE,
     "Beleza{s}! Quer deixar um recado? Escreve aqui que eu passo pro responsável com seu nome e número.",
     "Entendido{s}. Pode deixar o recado aqui que eu repasso pro responsável e ele te chama.",
     "Tranquilo{s}! Manda o recado que eu entrego pro responsável com seu contato.")
_def("recado_anotado", "Conversa", "Recado anotado",
     "A pessoa deixou o recado; ele já foi enviado para o seu WhatsApp com nome e número dela.",
     BASE,
     "Recado anotado{s}! Já passei pro responsável, ele te retorna por aqui.",
     "Pronto{s}, recado entregue. Assim que ele puder, te responde aqui.",
     "Anotado{s}! Mandei seu recado pro responsável, logo ele te chama.")
_def("recado_pode_mandar", "Conversa", "Quer deixar recado (pede o texto)",
     "A pessoa disse que quer deixar recado mas ainda não escreveu. O bot pede o recado.",
     BASE,
     "Pode mandar{s}! Escreve o recado que eu passo pra ele.",
     "Fechou{s}, manda aí o recado que eu repasso.",
     "Claro{s}! Escreve aqui o que quer que eu passe.")
_def("recado_dispensado", "Conversa", "Não quis deixar recado",
     "A pessoa disse que não precisa de recado. O bot responde isso e fica quieto.",
     BASE,
     "Tranquilo{s}! Aviso ele que você chamou.",
     "De boa{s}, vou avisar que você passou por aqui.",
     "Beleza{s}, deixo avisado que você chamou.")
_def("humano", "Conversa", "Chamar a equipe", "Cliente pediu pra falar com uma pessoa.", BASE,
     "Beleza{s}, vou avisar a equipe. Já já alguém te responde por aqui.",
     "Certo{s}! Já chamei o pessoal, daqui a pouco alguém fala com você.",
     "Pode deixar{s}, passei pra equipe. Logo alguém te responde.")
_def("audio", "Conversa", "Mandou áudio", "Cliente mandou áudio (o bot não ouve).", BASE,
     "Opa{s}, por aqui não consigo ouvir áudio. Me escreve rapidinho o que você precisa?",
     "Não consigo abrir áudio aqui{s} 😅 Me manda por escrito que eu já resolvo.",
     "Áudio não chega pra mim{s}. Escreve aí que eu te atendo na hora!")
_def("midia", "Conversa", "Mandou foto/arquivo", "Cliente mandou foto, vídeo, figurinha ou arquivo.",
     BASE,
     "Recebi{s}! Me fala por escrito o que você precisa que eu te ajudo.",
     "Chegou aqui{s}! Me conta em texto o que você quer: marcar, preço ou outra coisa?")
_def("localizacao", "Conversa", "Mandou localização", "Cliente mandou a localização dele.",
     BASE + " endereco",
     "A gente fica em {endereco}{s}. Quer marcar um horário?",
     "Recebi! Nosso endereço é {endereco}. Bora marcar{s}?")

# ---------------- informações ----------------
_def("preco_servico", "Informações", "Preço de um serviço", "Cliente perguntou o preço de um serviço.",
     BASE + " servico preco minutos",
     "{servico} sai {preco} (uns {minutos} min){s}. Quer que eu veja um horário?",
     "O {servico_min} tá {preco}{s}, leva uns {minutos} min. Bora marcar?",
     "{servico}: {preco}{s}. Se quiser, já te passo os horários livres.")
_def("tabela", "Informações", "Tabela de preços", "Cliente pediu os preços ou os serviços.",
     BASE + " tabela",
     "Olha os valores{s}:\n{tabela}\nQuer marcar algum?",
     "Nossa tabela{s}:\n{tabela}\nSe quiser, eu já vejo um horário pra você.",
     "Segue a tabela{s}:\n{tabela}\nQual te interessa?")
_def("endereco", "Informações", "Endereço", "Cliente perguntou onde fica.", BASE + " endereco",
     "A gente fica em {endereco}{s}. Quer que eu marque um horário?",
     "Endereço{s}: {endereco}. Se quiser vir, é só falar o dia.",
     "Estamos em {endereco}{s}. Bora marcar?")
_def("abre_dia", "Informações", "Abre em tal dia", "Perguntou se abre num dia e abre.",
     BASE + " dia abre fecha",
     "Abrimos sim{s}: {dia} das {abre} às {fecha}. Quer marcar?",
     "{dia} tem sim{s}, das {abre} às {fecha}. Quer que eu veja um horário?")
_def("fechado_dia", "Informações", "Não abre em tal dia", "Perguntou ou quis marcar num dia fechado.",
     BASE + " dia",
     "{dia} a gente não abre{s}. Quer ver outro dia?",
     "Poxa{s}, {dia} estamos fechados. Quer marcar em outro dia?",
     "{dia} não abrimos{s}. Que tal outro dia?")
_def("funcionamento", "Informações", "Horário de funcionamento", "Perguntou o horário da casa.",
     BASE + " horarios",
     "Nosso horário{s}:\n{horarios}\nQuer marcar em algum desses dias?",
     "Funcionamos assim{s}:\n{horarios}")
_def("pagamento", "Informações", "Formas de pagamento", "Perguntou como pagar.", BASE + " pagamento",
     "Aceitamos {pagamento}{s}. Quer marcar?",
     "Pode pagar com {pagamento}{s}.",
     "Aqui aceita {pagamento}{s}. Bora marcar um horário?")
_def("fidelidade", "Informações", "Cartão fidelidade", "Perguntou sobre fidelidade/brinde.",
     BASE + " meta brinde extra",
     "A cada {meta} atendimentos você ganha {brinde}.{extra} Quer marcar um horário{s}?",
     "Funciona assim{s}: a cada {meta} visitas, {brinde}.{extra}")

# ---------------- marcar ----------------
_def("pede_dados", "Marcar", "Pede o que falta", "Quer marcar, mas falta serviço/dia/nome.",
     BASE + " falta",
     "Vamos marcar{s}! Me fala {falta}.",
     "Bora{s}! Pra eu achar vaga, me diz {falta}.",
     "Fechou{s}! Só preciso de {falta}.")
_def("anotei_pede", "Marcar", "Anotou e pede o resto", "Já sabe parte do pedido e falta o resto.",
     BASE + " resumo falta",
     "Beleza{s}, anotei {resumo}. Me fala só {falta} que eu fecho pra você.",
     "Show{s}, {resumo}. Agora me diz {falta}.",
     "Anotado: {resumo}. Falta só {falta}{s}.")
_def("oferta_horarios", "Marcar", "Oferece horários", "Mostra horários livres do dia.",
     BASE + " dia opcoes servico",
     "Pra {dia} tenho {opcoes} ({servico_min}). Qual prefere{s}?",
     "Pra {servico_min} {dia} tem {opcoes} livres{s}. Qual fica melhor pra você?",
     "Olhei aqui{s}: {dia} tenho {opcoes} pro {servico_min}. Qual você quer?")
_def("oferta_um", "Marcar", "Só um horário", "Só sobrou um horário no dia.",
     BASE + " dia opcoes servico",
     "Pra {dia} só tenho {opcoes}{s}. Serve pra você?",
     "{dia} sobrou só {opcoes} pro {servico_min}{s}. Quer esse?")
_def("ocupado_alternativas", "Marcar", "Horário pedido ocupado", "Hora pedida não está livre.",
     BASE + " hora opcoes",
     "Às {hora} já está ocupado{s}. Tenho {opcoes}. Qual fica melhor?",
     "{hora} já foi{s} 😕 Consigo {opcoes}. Algum desses serve?",
     "Esse das {hora} já tá preenchido{s}. Mais perto tenho {opcoes}.")
_def("proposta", "Marcar", "Propõe o horário", "Achou vaga e pede o sim.",
     BASE + " servico dia hora barbeiro",
     "Tenho {servico_min} {dia} às {hora} com o {barbeiro}. Posso marcar no seu nome{s}?",
     "Achei{s}! {servico} {dia} às {hora} com o {barbeiro}. Confirma?",
     "{dia} às {hora} com o {barbeiro} tá livre{s}. Fecho pra você?")
_def("proposta_sem_nome", "Marcar", "Propõe e pede o nome", "Achou vaga mas não sabe o nome.",
     BASE + " servico dia hora barbeiro",
     "Tenho {servico_min} {dia} às {hora} com o {barbeiro}. Me fala seu nome que eu já deixo marcado?",
     "{dia} às {hora} com o {barbeiro} tá livre! Qual seu nome pra eu marcar?",
     "Achei {dia} às {hora} com o {barbeiro}. Em nome de quem eu marco?")
_def("pede_nome", "Marcar", "Pede o nome", "Cliente confirmou e falta o nome.", BASE,
     "Beleza! Me fala seu nome que eu já deixo marcado?",
     "Show! Em nome de quem eu marco?",
     "Fechou! Só me diz seu nome.")
_def("proposta_recusada", "Marcar", "Não quis o horário", "Cliente disse não à proposta.", BASE,
     "Tranquilo{s}. Prefere outro horário ou outro dia?",
     "Sem problema{s}! Me fala outro horário ou dia que eu vejo.",
     "De boa{s}. Qual horário fica melhor pra você?")
_def("marcado", "Marcar", "Horário marcado", "Marcação deu certo.",
     BASE + " servico dia hora barbeiro",
     "Fechado{s}! {servico} {dia} às {hora} com o {barbeiro}. Te espero!",
     "Prontinho{s}! Marquei {servico_min} {dia} às {hora} com o {barbeiro}.",
     "Tá marcado{s}! {dia} às {hora}, {servico_min} com o {barbeiro}. Até lá!")
_def("marcado_pendente", "Marcar", "Marcado, aguardando aprovação",
     "Marcou, mas o salão aprova manualmente.", BASE + " servico dia hora barbeiro",
     "Anotei{s}! {servico} {dia} às {hora} com o {barbeiro}. Fica aguardando a confirmação "
     "do salão e já te aviso.",
     "Pedido feito{s}: {servico_min} {dia} às {hora} com o {barbeiro}. Assim que o salão "
     "confirmar eu te falo.")
_def("horario_tomado", "Marcar", "Alguém pegou o horário", "Entre a proposta e o sim, a vaga sumiu.",
     BASE,
     "Esse horário acabou de ser preenchido{s}. Me fala outro que eu vejo pra você?",
     "Poxa{s}, alguém pegou esse horário agora. Quer ver outro?")
_def("ja_tem_horario", "Marcar", "Já tem horário no período", "Cliente já tem horário colado.", BASE,
     "Você já tem um horário nesse período{s}. Quer trocar ele de horário?",
     "Opa{s}, você já tá marcado nesse horário. Quer remarcar?")
_def("dia_lotado", "Marcar", "Dia lotado", "Não sobrou vaga no dia para o serviço.",
     BASE + " dia servico extra",
     "Pra {dia} não sobrou vaga de {servico_min}{extra}{s}. Quer que eu veja outro dia?",
     "{dia} lotou{s} 😕 Quer tentar outro dia?",
     "Esse dia já tá cheio{s}. Bora ver outro?")
_def("barbeiro_folga", "Marcar", "Barbeiro de folga", "Pediu um barbeiro que está de folga no dia.",
     BASE + " barbeiro dia",
     "O {barbeiro} está de folga {dia}{s}. Quer com outro barbeiro ou outro dia?",
     "{dia} o {barbeiro} não atende{s}. Pode ser com outro ou em outro dia?")
_def("fork_ambiguo", "Marcar", "Preço ou marcar?", "Respondeu só 'sim' a 'preço ou marcar?'.", BASE,
     "Só pra eu não te confundir{s}: quer ver a tabela de preços ou já marcar o horário?",
     "Me diz qual das duas{s}: preços ou marcar?")
_def("horario_ambiguo", "Marcar", "Qual dos horários?", "Respondeu 'pode' a uma oferta de 2+ horários.",
     BASE,
     "Qual dos horários você prefere{s}?",
     "Me confirma qual horário{s}, que eu já seguro pra você.")

# ---------------- meus horários ----------------
_def("consultar_um", "Meus horários", "Mostra o horário", "Perguntou qual é o horário dele.",
     BASE + " horario",
     "Você tem {horario}{s}. Quer remarcar ou cancelar?",
     "Seu horário: {horario}{s}. Tá tudo certo!")
_def("consultar_varios", "Meus horários", "Mostra vários", "Tem mais de um horário.", BASE + " lista",
     "Seus horários{s}:\n{lista}",
     "Aqui estão seus horários{s}:\n{lista}")
_def("consultar_nenhum", "Meus horários", "Nada marcado", "Perguntou e não tem horário.", BASE,
     "Não achei horário marcado no seu nome{s}. Quer que eu marque um?",
     "Por aqui não tem nada marcado pra você{s}. Vamos agendar?")
_def("cancelar_confirma", "Meus horários", "Confirma cancelamento", "Pediu pra cancelar (1 horário).",
     BASE + " horario",
     "Você tem {horario}. Cancelo esse{s}? Me confirma com um sim.",
     "É o {horario}{s}? Se confirmar com um sim, eu cancelo.")
_def("imprevisto", "Meus horários", "Imprevisto", "Disse que não vai poder ir.", BASE + " horario",
     "Poxa, acontece{s}! Você tem {horario}. Prefere trocar o dia ou cancelar?",
     "Sem problema{s}. É o {horario}, né? Quer remarcar ou cancelo?")
_def("cancelar_qual", "Meus horários", "Qual cancelar?", "Pediu pra cancelar e tem 2+.",
     BASE + " lista",
     "Você tem estes horários{s}:\n{lista}\nQual quer cancelar?",
     "Qual deles{s}? Me fala o número:\n{lista}")
_def("cancelar_escolhido", "Meus horários", "Confirma o escolhido", "Escolheu qual cancelar.",
     BASE + " horario",
     "Cancelo o {horario}{s}? Confirma com um sim.")
_def("cancelado", "Meus horários", "Cancelado", "Cancelamento feito.", BASE,
     "Cancelado{s}. Quando quiser marcar de novo é só chamar por aqui.",
     "Pronto{s}, cancelei. Fica à vontade pra remarcar quando der!",
     "Feito{s}, horário cancelado. Até a próxima!")
_def("cancelar_desistiu", "Meus horários", "Desistiu de cancelar", "Disse não ao cancelamento.", BASE,
     "Beleza{s}, seu horário continua de pé. 👍",
     "Show{s}, mantive seu horário!")
_def("cancelar_nenhum", "Meus horários", "Nada pra cancelar", "Quer cancelar sem ter horário.", BASE,
     "Não achei horário pra cancelar{s}. Quer marcar um novo?")
_def("cancelar_falhou", "Meus horários", "Não conseguiu cancelar", "Cancelamento deu erro.", BASE,
     "Não consegui cancelar agora{s}. Tenta de novo daqui a pouquinho?")
_def("remarcar_dia", "Meus horários", "Pra qual dia?", "Pediu pra remarcar (1 horário).",
     BASE + " horario",
     "Seu horário é {horario}. Pra qual dia você quer mudar{s}?",
     "Bora trocar{s}! Seu horário atual é {horario}. Pra qual dia quer passar?")
_def("remarcar_qual", "Meus horários", "Qual remarcar?", "Pediu pra remarcar e tem 2+.",
     BASE + " lista",
     "Qual deles você quer trocar{s}?\n{lista}")
_def("remarcar_escolhido", "Meus horários", "Remarcar: escolheu", "Escolheu qual remarcar.",
     BASE + " servico",
     "Fechado. Pra qual dia você quer passar o {servico_min}{s}?")
_def("remarcado", "Meus horários", "Remarcado", "Troca de horário feita.",
     BASE + " servico dia hora barbeiro",
     "Pronto{s}, trocado! Agora é {servico} {dia} às {hora} com o {barbeiro}.",
     "Feito{s}! Seu {servico_min} passou pra {dia} às {hora} com o {barbeiro}.")
_def("remarcar_nenhum", "Meus horários", "Nada pra remarcar", "Quer remarcar sem ter horário.", BASE,
     "Não achei marcação pra remarcar{s}. Quer agendar do zero?")

# ---------------- retomar conversa ----------------
_def("retomada_sem_resposta", "Retomar conversa", "Cliente ficou sem resposta",
     "O bot não respondeu (falha) e o cliente ficou esperando.", BASE,
     "Oi{s}! Ainda tô aqui. Me fala de novo o que você precisa que eu te ajudo agora.",
     "E aí{s}, foi mal a demora. Quer marcar, ver preço ou horário? É só dizer.",
     "Oi{s}, voltei! Em que eu te ajudo: marcar horário, preço ou outra dúvida?")
_def("retomada_marcacao", "Retomar conversa", "Parou no meio da marcação",
     "Cliente sumiu no meio da marcação.", BASE + " pergunta",
     "Oi{s}, a gente parou no meio da marcação. {pergunta}",
     "E aí{s}? Continua valendo: {pergunta}")
_def("retomada_aberta", "Retomar conversa", "Conversa parada",
     "Cliente mostrou interesse e parou de responder.", BASE,
     "Oi{s}! Vi que a gente ficou no meio do papo. Ainda quer marcar o horário?",
     "E aí{s}, conseguiu decidir? Se quiser, eu fecho o horário pra você por aqui.",
     "Oi{s}, passando de novo: ainda posso te ajudar a marcar? Se mudou de ideia, é só falar 👍")

GRUPOS = ["Conversa", "Informações", "Marcar", "Meus horários", "Retomar conversa"]

# Valores de exemplo para a prévia no painel
EXEMPLO = {
    "s": ", João", "nome": "João", "periodo": "Boa tarde", "periodo_min": "boa tarde",
    "salao": "Barbearia do Zé", "ia": "Léo", "servico": "Corte", "servico_min": "corte",
    "preco": "R$ 35,00", "minutos": "30", "dia": "sábado (21/11)", "hora": "15:00",
    "barbeiro": "Rafael", "opcoes": "09:00, 14:00 ou 16:30", "horario":
    "Corte com o Rafael sábado (21/11) às 15:00", "lista": "1) Corte sábado 15:00\n2) Barba terça 10:00",
    "endereco": "Rua Exemplo, 123", "tabela": "Corte: R$ 35,00\nBarba: R$ 25,00",
    "horarios": "terça a sexta: 09:00 às 19:00", "abre": "09:00", "fecha": "19:00",
    "pagamento": "Pix, dinheiro e cartão", "meta": "10", "brinde": "um corte grátis",
    "extra": "", "falta": "o serviço e o dia", "resumo": "corte sábado",
    "pergunta": "Qual horário fica melhor?",
}

_ultima: dict[tuple, int] = {}
_trava = threading.Lock()


class _Seguro(dict):
    def __missing__(self, chave):  # campo que não veio → vazio, nunca quebra
        return ""


def campos_do_texto(txt: str) -> set[str]:
    return {c for _, c, _, _ in string.Formatter().parse(txt or "") if c}


def _do_salao() -> dict[str, list[str]]:
    try:
        bruto = db.obter_config(CHAVE_CONFIG)
        dados = json.loads(bruto) if bruto else {}
        return dados if isinstance(dados, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


ROTULOS_ESTILO = {
    "parceiro": "Parceiro da casa", "descontraido": "Descontraído",
    "profissional": "Profissional", "vip": "Atendimento VIP",
}


def config_estilo() -> dict[str, Any]:
    """Personalidade, formalidade e emoji escolhidos em Automações."""
    try:
        from barbearia import autonomia
        cfg = autonomia.ia()
    except Exception:  # noqa: BLE001
        cfg = {}
    pers = str(cfg.get("personalidade") or "parceiro").strip().lower()
    form = str(cfg.get("formalidade") or "leve").strip().lower()
    custom = pers not in ROTULOS_ESTILO
    evitar = [w.strip() for w in str(cfg.get("palavras_evitar") or "").split(",") if w.strip()]
    if custom:
        # Personalizado: escolhe o banco pela formalidade marcada
        pers = "profissional" if form == "respeitoso" else "parceiro"
    return {"estilo": pers, "formalidade": form, "emoji": bool(cfg.get("usar_emoji", True)),
            "custom": custom, "evitar": evitar if custom else [],
            "apresentacao": str(cfg.get("apresentacao") or "").strip() if custom else ""}


def padrao_do_estilo(chave: str, estilo: str | None = None) -> list[str]:
    from barbearia import frases_estilos as fe
    estilo = estilo or config_estilo()["estilo"]
    while estilo:
        achou = fe.ESTILOS.get(estilo, {}).get(chave)
        if achou:
            return list(achou)
        estilo = fe.HERDA.get(estilo)
    return list(PADRAO.get(chave, {}).get("versoes") or [])


def versoes(chave: str) -> list[str]:
    proprias = [v for v in (_do_salao().get(chave) or []) if str(v).strip()]
    if proprias:
        return proprias
    if chave == "saudacao":
        apres = config_estilo().get("apresentacao")
        if apres and not validar("saudacao", [apres]):
            return [apres]
    return padrao_do_estilo(chave)


def _tem_palavra(txt: str, palavras: list[str]) -> bool:
    return any(re.search(rf"(?<!\w){re.escape(p)}(?!\w)", txt, re.I) for p in palavras)


_EMOJI = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F000-\U0001F02F\u2B50\u2B06\u2194-\u21AA]"
    "\uFE0F?"
)
# Rede de segurança para o registro formal (gíria que escape vira forma educada)
_FORMAL = [
    (r"\bBora\b", "Vamos"), (r"\bbora\b", "vamos"), (r"\bTamo junto\b", "Estamos à disposição"),
    (r"\bE a[íi]\b|\bEa[íi]\b", "Olá"), (r"\bOpa\b", "Olá"), (r"\bFechou\b", "Combinado"),
    (r"\bfechou\b", "combinado"), (r"\bShow\b", "Ótimo"), (r"\bBeleza\b", "Certo"),
    (r"\bFoi mal\b", "Desculpe"), (r"\bde boa\b", "sem problema"), (r"\bT[áa]\b", "Está"),
    (r"\bt[áa]\b", "está"), (r"\bpra\b", "para"), (r"\bPra\b", "Para"), (r"\bpro\b", "para o"),
    (r"\bcê\b", "você"), (r"\bProntinho\b", "Pronto"), (r"\bEita\b", "Puxa"),
]
_LEVE = [(r"\bTamo junto\b", "Disponha"), (r"\bEa[íi]\b", "Olá"), (r"\bcê\b", "você")]


def tirar_emoji(txt: str, manter: str = "📍") -> str:
    out = _EMOJI.sub(lambda m: m.group(0) if m.group(0).rstrip("\ufe0f") in manter else "", txt or "")
    return re.sub(r"[ \t]{2,}", " ", out).replace(" .", ".").replace(" !", "!").strip()


def ajustar_ao_estilo(txt: str, cfg: dict[str, Any] | None = None) -> str:
    """Emoji desligado some; formalidade 'respeitoso' tira gíria."""
    cfg = cfg or config_estilo()
    if not cfg.get("emoji"):
        txt = _EMOJI.sub("", txt)
    trocas = _FORMAL if cfg.get("formalidade") == "respeitoso" else (
        _LEVE if cfg.get("formalidade") == "equilibrado" else [])
    for pad, novo in trocas:
        txt = re.sub(pad, novo, txt)
    return _acabamento(txt)


def personalizada(chave: str) -> bool:
    """True se o salão escreveu as próprias versões dessa situação."""
    return bool([v for v in (_do_salao().get(chave) or []) if str(v).strip()])


def periodo(hora: int) -> str:
    return "Bom dia" if 5 <= hora < 12 else "Boa tarde" if hora < 18 else "Boa noite"


def _acabamento(txt: str) -> str:
    txt = re.sub(r"[ \t]{2,}", " ", txt)
    txt = re.sub(r"\s+([,.!?])", r"\1", txt)        # "Fechado , João" → "Fechado, João"
    txt = re.sub(r"\(\s*\)", "", txt)
    txt = re.sub(r"[ \t]+\n", "\n", txt).strip()
    # começo de frase sempre maiúsculo ("Fechado! sábado" → "Fechado! Sábado")
    txt = re.sub(r"([.!?]\s+|\n)([a-zà-ú])", lambda m: m.group(1) + m.group(2).upper(), txt)
    return txt[:1].upper() + txt[1:] if txt else txt


def f(chave: str, *, telefone: str | None = None, **campos: Any) -> str:
    """Sorteia uma versão da situação (sem repetir a última do cliente) e preenche."""
    opcoes = versoes(chave)
    if not opcoes:
        return ""
    do_dono = personalizada(chave)
    try:
        from barbearia import tenancy
        sid = tenancy.salao_id(obrigatorio=False)
    except Exception:  # noqa: BLE001
        sid = None
    k = (sid, telefone or "", chave)
    cfg = config_estilo()
    evitar = cfg.get("evitar") or []
    with _trava:
        ultima = _ultima.get(k)
        candidatas = [i for i in range(len(opcoes)) if i != ultima] or [0]
        if evitar:
            # versão com palavra proibida pelo salão fica de fora (se sobrar alguma)
            limpas = [i for i in candidatas if not _tem_palavra(opcoes[i], evitar)]
            candidatas = limpas or candidatas
        idx = random.choice(candidatas)
        _ultima[k] = idx
        if len(_ultima) > 5000:
            _ultima.clear()
    dados = _Seguro({k2: ("" if v is None else str(v)) for k2, v in campos.items()})
    if dados.get("servico") and "servico_min" not in campos:
        dados["servico_min"] = dados["servico"].lower()
    if dados.get("periodo") and "periodo_min" not in campos:
        dados["periodo_min"] = dados["periodo"].lower()
    try:
        txt = _acabamento(opcoes[idx].format_map(dados))
    except (ValueError, IndexError, KeyError):
        txt = _acabamento(padrao_do_estilo(chave)[0].format_map(dados))
        do_dono = False
    # Texto que o dono escreveu vai do jeito dele; o padrão segue a personalidade
    if do_dono:
        return txt
    txt = ajustar_ao_estilo(txt, cfg)
    for p in evitar:  # última garantia: a palavra some
        txt = re.sub(rf"(?<!\w){re.escape(p)}(?!\w)[!,.]?\s*", "", txt, flags=re.I)
    return _acabamento(txt)


def exemplo(txt: str) -> str:
    try:
        return _acabamento(txt.format_map(_Seguro(EXEMPLO)))
    except (ValueError, IndexError, KeyError):
        return ""


def validar(chave: str, textos: list[str]) -> list[str]:
    """Erros de uma lista de versões digitada no painel (vazia = ok)."""
    erros = []
    if chave not in PADRAO:
        return ["Situação desconhecida."]
    permitidos = set(PADRAO[chave]["campos"]) | {"servico_min", "periodo_min"}
    if len(textos) > MAX_VERSOES:
        erros.append(f"No máximo {MAX_VERSOES} versões.")
    for t in textos:
        if len(t) > MAX_CARACTERES:
            erros.append(f"Versão muito longa (máx. {MAX_CARACTERES} caracteres).")
            continue
        try:
            usados = campos_do_texto(t)
        except ValueError:
            erros.append(f"Chave {{ }} aberta e não fechada em: “{t[:40]}…”")
            continue
        fora = usados - permitidos
        if fora:
            erros.append(
                "Campo que não existe nessa situação: "
                + ", ".join("{" + c + "}" for c in sorted(fora))
                + ". Pode usar: " + ", ".join("{" + c + "}" for c in sorted(permitidos)) + "."
            )
    return erros


def salvar(chave: str, textos: list[str] | None) -> None:
    """Salva as versões do salão (None/[] = volta ao padrão)."""
    dados = _do_salao()
    limpos = [t.strip() for t in (textos or []) if t and t.strip()]
    if limpos:
        dados[chave] = limpos
    else:
        dados.pop(chave, None)
    db.salvar_config(CHAVE_CONFIG, json.dumps(dados, ensure_ascii=False))


def separar_versoes(bruto: str) -> list[str]:
    """No painel, cada versão é separada por uma linha em branco."""
    txt = (bruto or "").replace("\r\n", "\n")
    return [b.strip() for b in re.split(r"\n\s*\n", txt) if b.strip()]
