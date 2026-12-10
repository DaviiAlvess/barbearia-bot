"""Respostas prontas por personalidade (Automações → Personalidade).

"parceiro" é o padrão de frases.PADRAO. Aqui ficam as versões das outras:
  profissional, educado, claro, sem gíria
  vip         , acolhedor e refinado (o que não tiver aqui usa o profissional)
  descontraido, amigo, humor leve, emoji (o que não tiver aqui usa o parceiro)
"""

PROFISSIONAL: dict[str, list[str]] = {
    "saudacao": [
        "{periodo}{s}! Aqui é o {ia}, da {salao}. Posso agendar um horário, informar valores ou tirar dúvidas.",
        "{periodo}{s}! Sou o {ia}, da {salao}. Como posso ajudar?",
        "{periodo}{s}! Você fala com o {ia}, da {salao}. Deseja agendar ou consultar os valores?",
    ],
    "saudacao_com_horario": [
        "{periodo}{s}! Seu horário está confirmado: {horario}. Posso ajudar em algo mais?",
        "{periodo}{s}! Lembrando do seu agendamento: {horario}. Precisa de mais alguma coisa?",
    ],
    "agradecimento": [
        "Por nada{s}. Estamos à disposição.",
        "Disponha{s}. Quando precisar, é só chamar.",
        "Obrigado pelo contato{s}. Até breve.",
    ],
    "nao_entendi": [
        "Desculpe{s}, não compreendi. Você deseja agendar, consultar valores ou outra informação?",
        "Não consegui entender{s}. Poderia reformular? Posso agendar horários, informar preços e endereço.",
    ],
    "movimento": [
        "{periodo}{s}! Para agendar, informe o serviço e o dia que eu verifico os horários disponíveis.",
        "Certo{s}. Qual serviço e qual dia você prefere? Assim verifico a disponibilidade.",
    ],
    "humano": [
        "Certo{s}, já avisei a equipe. Em instantes alguém responde por aqui.",
        "Entendido{s}. Encaminhei para a equipe; logo retornamos.",
    ],
    "conversa_pessoal": [
        "Entendo{s}. Por se tratar de um assunto pessoal, gostaria de deixar um recado? Escreva aqui que "
        "eu repasso ao responsável com seu nome e telefone.",
        "Certo{s}. Esse assunto não é da barbearia. Se desejar, deixe um recado e eu encaminho ao responsável.",
    ],
    "pergunta_assunto": [
        "Olá{s}! Gostaria de tratar de algo da barbearia (horários, valores, serviços) ou é um assunto "
        "pessoal com o responsável?",
    ],
    "recado_oferta": [
        "Entendido{s}. Se desejar, deixe seu recado aqui e eu encaminho ao responsável com seu nome e telefone.",
    ],
    "recado_anotado": [
        "Recado registrado{s}. Já encaminhei ao responsável, que retornará por aqui.",
        "Pronto{s}, seu recado foi encaminhado. Em breve o responsável entrará em contato.",
    ],
    "recado_dispensado": [
        "Sem problemas{s}. Vou informar que você entrou em contato.",
    ],
    "demora_desculpa": [
        "Peço desculpas pela demora{s}. Houve uma oscilação de conexão e só agora recebi sua mensagem.",
        "Desculpe a demora{s}, tivemos uma instabilidade de conexão. Já estou à disposição.",
    ],
    "fora_escopo": [
        "Esse assunto foge ao que posso tratar por aqui{s}. Posso ajudar com horários, serviços e valores da barbearia.",
        "Desculpe{s}, por aqui atendo apenas assuntos da barbearia. Gostaria de verificar um horário?",
    ],
    "desvio_regras": [
        "Não é possível alterar isso por aqui{s}. Condições especiais são tratadas diretamente com a equipe. "
        "Gostaria de verificar um horário?",
        "Desculpe{s}, não posso modificar valores ou regras. Posso chamar alguém da equipe, se preferir.",
    ],
    "audio": [
        "{periodo}{s}. Por aqui não consigo ouvir áudios. Poderia escrever sua mensagem, por favor?",
        "Desculpe{s}, não consigo abrir áudios. Pode enviar por escrito, por favor?",
    ],
    "midia": [
        "Recebido{s}. Poderia descrever por escrito o que precisa, por favor?",
    ],
    "localizacao": [
        "Obrigado{s}. Nosso endereço é {endereco}. Deseja agendar um horário?",
    ],
    "preco_servico": [
        "O serviço {servico} custa {preco} e dura cerca de {minutos} minutos{s}. Deseja agendar?",
        "{servico}: {preco} (aproximadamente {minutos} min){s}. Posso verificar um horário para você?",
    ],
    "tabela": [
        "Segue nossa tabela{s}:\n{tabela}\nDeseja agendar algum serviço?",
        "Estes são nossos serviços e valores{s}:\n{tabela}\nPosso verificar um horário?",
    ],
    "endereco": [
        "Nosso endereço é {endereco}{s}. Deseja agendar um horário?",
        "Estamos em {endereco}{s}. Posso verificar um horário para você?",
    ],
    "abre_dia": [
        "Sim{s}, {dia} funcionamos das {abre} às {fecha}. Deseja agendar?",
        "{dia} atendemos das {abre} às {fecha}{s}. Posso verificar um horário?",
    ],
    "fechado_dia": [
        "{dia} não abrimos{s}. Deseja verificar outro dia?",
        "Infelizmente {dia} estamos fechados{s}. Posso ver outra data para você?",
    ],
    "funcionamento": [
        "Nosso horário de funcionamento{s}:\n{horarios}\nDeseja agendar?",
    ],
    "pagamento": [
        "Aceitamos {pagamento}{s}. Deseja agendar um horário?",
        "As formas de pagamento são: {pagamento}{s}.",
    ],
    "fidelidade": [
        "A cada {meta} atendimentos você ganha {brinde}.{extra} Deseja agendar{s}?",
    ],
    "pede_dados": [
        "Certo{s}. Para agendar, preciso de {falta}.",
        "Vamos agendar{s}. Por favor, informe {falta}.",
    ],
    "anotei_pede": [
        "Anotado{s}: {resumo}. Agora preciso de {falta}.",
        "Certo{s}, {resumo}. Falta apenas {falta}.",
    ],
    "oferta_horarios": [
        "Para {servico_min} {dia}, temos {opcoes}. Qual horário prefere{s}?",
        "{dia} há disponibilidade às {opcoes} para {servico_min}. Qual fica melhor{s}?",
    ],
    "oferta_um": [
        "Para {servico_min} {dia}, temos apenas {opcoes}{s}. Esse horário atende?",
    ],
    "ocupado_alternativas": [
        "O horário das {hora} já está ocupado{s}. Temos {opcoes}. Qual prefere?",
        "Às {hora} não há disponibilidade{s}. Os mais próximos são {opcoes}.",
    ],
    "proposta": [
        "Temos {servico_min} {dia} às {hora} com o {barbeiro}. Posso confirmar{s}?",
        "{servico} {dia} às {hora} com o {barbeiro} está disponível{s}. Confirma o agendamento?",
    ],
    "proposta_sem_nome": [
        "Temos {servico_min} {dia} às {hora} com o {barbeiro}. Qual é o seu nome para o agendamento?",
        "Há disponibilidade {dia} às {hora} com o {barbeiro}. Em nome de quem faço o agendamento?",
    ],
    "pede_nome": [
        "Certo. Qual é o seu nome para o agendamento?",
        "Perfeito. Em nome de quem devo agendar?",
    ],
    "proposta_recusada": [
        "Sem problema{s}. Prefere outro horário ou outro dia?",
        "Entendido{s}. Qual horário seria melhor?",
    ],
    "marcado": [
        "Agendamento confirmado{s}: {servico} {dia} às {hora} com o {barbeiro}.",
        "Pronto{s}. {servico} agendado para {dia} às {hora} com o {barbeiro}.",
    ],
    "marcado_pendente": [
        "Solicitação registrada{s}: {servico} {dia} às {hora} com o {barbeiro}. "
        "Assim que o salão confirmar, avisaremos por aqui.",
    ],
    "horario_tomado": [
        "Desculpe{s}, esse horário acabou de ser preenchido. Posso verificar outro?",
    ],
    "ja_tem_horario": [
        "Você já possui um agendamento nesse período{s}. Deseja remarcá-lo?",
    ],
    "dia_lotado": [
        "Para {dia} não há mais vagas de {servico_min}{extra}{s}. Posso verificar outro dia?",
    ],
    "barbeiro_folga": [
        "O {barbeiro} não atende {dia}{s}. Prefere outro profissional ou outra data?",
    ],
    "fork_ambiguo": [
        "Para eu ajudar melhor{s}: deseja consultar os valores ou agendar um horário?",
    ],
    "horario_ambiguo": [
        "Qual dos horários você prefere{s}?",
    ],
    "consultar_um": [
        "Seu agendamento{s}: {horario}. Deseja remarcar ou cancelar?",
    ],
    "consultar_varios": [
        "Seus agendamentos{s}:\n{lista}",
    ],
    "consultar_nenhum": [
        "Não encontrei agendamentos no seu nome{s}. Deseja marcar um horário?",
    ],
    "cancelar_confirma": [
        "Seu agendamento é {horario}. Confirma o cancelamento{s}? Responda sim, por favor.",
    ],
    "imprevisto": [
        "Entendo{s}. Seu agendamento é {horario}. Prefere remarcar ou cancelar?",
    ],
    "cancelar_qual": [
        "Você possui estes agendamentos{s}:\n{lista}\nQual deseja cancelar?",
    ],
    "cancelar_escolhido": [
        "Confirma o cancelamento de {horario}{s}? Responda sim, por favor.",
    ],
    "cancelado": [
        "Agendamento cancelado{s}. Quando quiser, é só chamar para marcar novamente.",
        "Cancelamento realizado{s}. Estamos à disposição.",
    ],
    "cancelar_desistiu": [
        "Certo{s}, seu agendamento foi mantido.",
    ],
    "cancelar_nenhum": [
        "Não encontrei agendamentos para cancelar{s}. Deseja marcar um horário?",
    ],
    "cancelar_falhou": [
        "Não foi possível cancelar agora{s}. Pode tentar novamente em instantes?",
    ],
    "remarcar_dia": [
        "Seu agendamento atual é {horario}. Para qual dia deseja remarcar{s}?",
    ],
    "remarcar_qual": [
        "Qual agendamento deseja remarcar{s}?\n{lista}",
    ],
    "remarcar_escolhido": [
        "Certo. Para qual dia deseja passar o {servico_min}{s}?",
    ],
    "remarcado": [
        "Remarcação concluída{s}: {servico} {dia} às {hora} com o {barbeiro}.",
    ],
    "remarcar_nenhum": [
        "Não encontrei agendamentos para remarcar{s}. Deseja marcar um novo horário?",
    ],
    "retomada_sem_resposta": [
        "Olá{s}, desculpe a demora. Em que posso ajudar: agendamento, valores ou outra informação?",
    ],
    "retomada_marcacao": [
        "Olá{s}, ficamos no meio do agendamento. {pergunta}",
    ],
    "retomada_aberta": [
        "Olá{s}! Ainda deseja agendar um horário? Fico à disposição.",
    ],
}

VIP: dict[str, list[str]] = {
    "saudacao": [
        "{periodo}{s}! Que bom receber sua mensagem. Aqui é o {ia}, da {salao}. "
        "Como posso cuidar de você hoje?",
        "{periodo}{s}, seja bem-vindo à {salao}. Sou o {ia} e vou cuidar do seu atendimento. "
        "Deseja agendar ou conhecer nossos serviços?",
    ],
    "saudacao_com_horario": [
        "{periodo}{s}! Seu horário já está reservado: {horario}. Posso ajudar com mais alguma coisa?",
    ],
    "agradecimento": [
        "Eu que agradeço{s}. Será um prazer receber você.",
        "Imagina{s}, foi um prazer. Estamos sempre à sua disposição.",
    ],
    "preco_servico": [
        "O {servico_min} fica em {preco}, com cerca de {minutos} minutos de cuidado{s}. "
        "Gostaria que eu reservasse um horário?",
    ],
    "tabela": [
        "Com prazer{s}. Estes são nossos serviços:\n{tabela}\nQual deles posso reservar para você?",
    ],
    "oferta_horarios": [
        "Para {dia}, tenho {opcoes} disponíveis para o seu {servico_min}. Qual horário fica melhor{s}?",
        "Separei estas opções {dia}: {opcoes}. Qual delas prefere{s}?",
    ],
    "proposta": [
        "Tenho {dia} às {hora} com o {barbeiro} para o seu {servico_min}. Posso reservar{s}?",
    ],
    "proposta_sem_nome": [
        "Tenho {dia} às {hora} com o {barbeiro}. Como posso registrar o seu nome na reserva?",
    ],
    "pede_nome": [
        "Ótimo. Como posso registrar o seu nome na reserva?",
    ],
    "marcado": [
        "Reserva confirmada{s}: {servico} {dia} às {hora} com o {barbeiro}. Será um prazer receber você.",
        "Tudo certo{s}. Seu {servico_min} está reservado para {dia} às {hora} com o {barbeiro}. "
        "Esperamos por você.",
    ],
    "cancelado": [
        "Cancelamento feito{s}. Quando desejar, teremos prazer em reservar um novo horário.",
    ],
    "remarcado": [
        "Pronto{s}, seu horário foi ajustado: {servico} {dia} às {hora} com o {barbeiro}.",
    ],
    "imprevisto": [
        "Imprevistos acontecem{s}, sem problema. Seu horário é {horario}. Prefere remarcar ou cancelar?",
    ],
    "retomada_aberta": [
        "Olá{s}! Ainda posso reservar um horário para você? Fico à disposição.",
    ],
}

DESCONTRAIDO: dict[str, list[str]] = {
    "saudacao": [
        "{periodo}{s}! 😄 Aqui é o {ia}, da {salao}. Bora dar um trato no visual?",
        "Eaí{s}, {periodo_min}! Sou o {ia} da {salao}. Vai de marcar horário ou quer ver os preços primeiro?",
        "Opa, {periodo_min}{s}! O {ia} na área ✂️ Bora marcar?",
    ],
    "agradecimento": [
        "Tamo junto{s}! 🤙",
        "Nada{s}! Qualquer coisa chama aqui 😉",
        "Valeu você{s}! Até a próxima ✂️",
    ],
    "nao_entendi": [
        "Eita{s}, me perdi aqui 😅 É pra marcar, ver preço ou outra coisa?",
        "Não peguei essa{s} 😅 Me explica de novo? Marco horário, passo preço e endereço.",
    ],
    "preco_servico": [
        "{servico} sai {preco}{s}, coisa de {minutos} min 😉 Bora marcar?",
    ],
    "oferta_horarios": [
        "{dia} tá com {opcoes} livres pro {servico_min}{s}. Qual cê prefere? 😎",
        "Pra {dia} rola {opcoes}{s}. Escolhe aí!",
    ],
    "proposta": [
        "Achei{s}! {servico} {dia} às {hora} com o {barbeiro}. Fecho? 🤙",
    ],
    "marcado": [
        "Fechou{s}! 🎉 {servico} {dia} às {hora} com o {barbeiro}. Te espero!",
        "Tá marcado{s}! {dia} às {hora} com o {barbeiro} ✂️ Até lá!",
    ],
    "cancelado": [
        "Cancelado{s}! Quando quiser voltar é só chamar 😉",
    ],
    "remarcado": [
        "Trocado{s}! 🔁 Agora é {servico_min} {dia} às {hora} com o {barbeiro}.",
    ],
    "conversa_pessoal": [
        "Opa{s}, isso aí é assunto pessoal, né? Quer deixar um recado? Manda aqui que eu passo pro "
        "responsável com teu nome e número 👊",
        "Ah, isso foge da barbearia{s}! Se quiser, deixa um recado aqui que eu repasso e ele te chama.",
    ],
    "pergunta_assunto": [
        "E aí{s}! É pra marcar um corte, ver preço, ou é papo pessoal com o responsável?",
    ],
    "recado_oferta": [
        "Fechou{s}! Manda o recado aqui que eu passo pro responsável com teu nome e número 👊",
    ],
    "recado_anotado": [
        "Fechou{s}, recado anotado! Já mandei pro responsável, ele te dá um toque aqui 👊",
        "Show{s}! Recado entregue, logo ele te chama.",
    ],
    "recado_dispensado": [
        "De boa{s}! Aviso que você chamou 👍",
    ],
    "demora_desculpa": [
        "Eita{s}, desculpa a demora! A conexão deu uma bambeada e só agora vi tua mensagem 😅",
        "Foi mal a demora{s}! Deu uma oscilação aqui, mas já tô na área.",
    ],
    "fora_escopo": [
        "Haha{s}, nisso eu não entro não 😅 Aqui é papo de barbearia: horário, serviço e preço. Bora marcar?",
        "Esse papo eu passo{s} 😄 Meu negócio é a barbearia: agenda e corte. Quer ver um horário?",
    ],
    "desvio_regras": [
        "Isso eu não consigo mexer{s} 😅 Desconto e exceção só com a equipe. Quer que eu chame alguém?",
        "Aí não dá{s}, regra é regra por aqui 😄 Mas posso ver um horário bom pra você!",
    ],
    "audio": [
        "Opa{s}, áudio não abre aqui 😅 Manda escrito que eu resolvo rapidinho!",
    ],
    "dia_lotado": [
        "Eita{s}, {dia} lotou 😬 Bora ver outro dia?",
    ],
    "retomada_aberta": [
        "E aí{s}, bora fechar aquele horário? 😄",
    ],
}

ESTILOS = {"profissional": PROFISSIONAL, "vip": VIP, "descontraido": DESCONTRAIDO}
# o que a personalidade não tiver, usa esta outra
HERDA = {"vip": "profissional", "descontraido": None, "profissional": None}


# Textos-guia das mensagens automáticas (Automações). Valem quando o dono não mudou o
# texto padrão; se ele escreveu o dele, fica o dele.
MODELOS_AUTOMACOES: dict[str, dict[str, str]] = {
    "profissional": {
        "lembrete": "Olá, {nome}. Lembrete do seu agendamento: {servico} com {barbeiro} "
                    "{dia_semana} {data} às {hora}. Até lá.",
        "fila_proximo": "Olá, {nome}. Liberamos um horário mais cedo. Se desejar, já pode vir "
                        "para o seu {servico} com {barbeiro}.",
        "fila_atraso": "Olá, {nome}. Seu horário com {barbeiro} deve atrasar cerca de "
                       "{atraso_min} min. Pedimos desculpas e avisaremos qualquer mudança.",
        "retencao": "Olá, {nome}. Faz algum tempo desde sua última visita à {salao}. "
                    "Deseja agendar um horário?",
        "pos": "Obrigado pela visita, {nome}. De 1 a 5, como avalia o atendimento? "
               "Se puder, avalie também no Google: {link_google}",
        "falta": "Olá, {nome}. Notamos que você não compareceu ao horário de hoje. "
                 "Deseja remarcar?",
        "clube": "Olá, {nome}. A mensalidade do {plano} ({valor}) está próxima. "
                 "Pix: {pix}. Qualquer dúvida, estamos à disposição.",
    },
    "vip": {
        "lembrete": "Olá, {nome}! Passando para lembrar com carinho do seu {servico} com "
                    "{barbeiro} {dia_semana} {data} às {hora}. Será um prazer receber você.",
        "fila_proximo": "Olá, {nome}! Abrimos um horário mais cedo para você. Se for "
                        "conveniente, o {barbeiro} já pode recebê-lo para o {servico}.",
        "fila_atraso": "Olá, {nome}. Pedimos desculpas: seu horário com {barbeiro} deve "
                       "atrasar cerca de {atraso_min} min. Agradecemos a compreensão.",
        "retencao": "Olá, {nome}! Sentimos sua falta na {salao}. Posso reservar um horário "
                    "especial para você?",
        "pos": "Foi um prazer receber você, {nome}. De 1 a 5, como foi sua experiência? "
               "Sua opinião no Google também nos ajuda muito: {link_google}",
        "falta": "Olá, {nome}. Sentimos sua falta hoje. Está tudo bem? Posso reservar "
                 "um novo horário quando preferir.",
        "clube": "Olá, {nome}! A mensalidade do seu {plano} ({valor}) está chegando. "
                 "Pix: {pix}. Estamos à disposição.",
    },
    "descontraido": {
        "lembrete": "Fala, {nome}! 😎 Amanhã tem {servico} com o {barbeiro}, "
                    "{dia_semana} {data} às {hora}. Não vai furar, hein!",
        "fila_proximo": "E aí, {nome}! Abriu vaga mais cedo 🙌 Se quiser já pode colar "
                        "pro {servico} com o {barbeiro}.",
        "fila_atraso": "Fala, {nome}! Deu uma enrolada aqui 😅 Seu horário com o {barbeiro} "
                       "vai atrasar uns {atraso_min} min. Já te aviso!",
        "retencao": "E aí, {nome}! Saudade de você aqui na {salao} ✂️ Bora marcar um trato?",
        "pos": "Valeu demais, {nome}! 🙏 De 1 a 5, que nota cê dá? Se puder, deixa uma "
               "estrelinha no Google: {link_google}",
        "falta": "Ô {nome}, cadê você hoje? 😅 Rolou algo? Bora remarcar!",
        "clube": "Fala, {nome}! Mensalidade do {plano} ({valor}) chegando 💈 Pix: {pix}.",
    },
}
