---
name: davi-antipadroes-ia
description: Revisar textos, código e interfaces para remover padrões genéricos, artificialidade, excesso de complexidade e repetição sem função. Usar quando o usuário pedir algo natural, humano, direto, específico, sem cara de IA ou contra padrões de IA. Preservar fatos, comportamento, acessibilidade e identidade do projeto; não prometer evasão de detectores.
---

# Contra padrões genéricos de IA

## Critérios de decisão e execução sênior
- Começar pelo resultado desejado, pelas restrições e pelos critérios observáveis de aceitação. Distinguir requisito confirmado de suposição; esclarecer somente lacunas que mudem uma decisão material.
- Ajustar profundidade ao risco. Em edição simples, agir diretamente; em mudança transversal, delimitar interfaces, dados, consumidores e operação antes de implementar. Senioridade não significa mais camadas, ferramentas ou cerimônia.
- Para decisões difíceis de reverter, comparar alternativas viáveis incluindo manter a solução atual. Explicar a escolha por custo de manutenção, risco, compatibilidade e benefício, sem inventar métricas.
- Identificar o que deve continuar verdadeiro: contratos, permissões, integridade de dados e comportamentos essenciais. Procurar falhas parciais, estados limites e efeitos sobre outros componentes pertinentes.
- Trabalhar em mudanças coesas e revisáveis. Separar correção necessária de refatoração opcional; não ampliar o escopo sem necessidade ou autorização. Preservar trabalho existente.
- Usar documentação oficial compatível com a versão para comportamento desconhecido ou informação instável. Não copiar padrões por moda nem apresentar lembrança incerta como fato.
- Validar proporcionalmente ao risco, cobrindo pelo menos o cenário central e a falha material quando aplicável. Usar comandos e evidências reais; marcar verificações bloqueadas e não executar testes com efeitos externos não autorizados.
- Para mudanças operacionais, definir sinais de sucesso, interrupção e recuperação antes da aplicação. Distinguir ação reversível de restauração de dados e comunicar risco residual.
- Entregar decisão, justificativa curta, alteração/achado, evidência e pendências materiais. Não produzir documentos extensos ou listas de verificação em tarefas triviais.
- Parar quando os critérios relevantes forem atendidos. Não garantir ausência de bugs, vulnerabilidades ou risco jurídico; dizer o alcance real da análise. Ensinar o motivo das decisões com um exemplo do contexto.


## Delimitar o trabalho
1. Identificar o artefato, público, finalidade, escopo e referências reais. Ler contexto suficiente antes de chamar uma escolha de genérica.
2. Se o pedido for revisão, apresentar achados; se for edição, modificar dentro do escopo. Preservar alterações existentes e requisitos do usuário.
3. Interpretar naturalidade como clareza, precisão e adequação ao contexto. Não alegar que é possível identificar autoria por estilo nem prometer aprovação em detectores.
4. Aplicar somente as partes relevantes abaixo. Não reescrever um produto inteiro quando o problema estiver em um componente ou parágrafo.

## Em textos
- Trocar slogans vagos, superlativos sem prova e frases de abertura vazias por informação concreta e útil.
- Remover repetições, conclusões que apenas repetem o texto e seções que não acrescentam informação. Usar listas quando facilitarem leitura, sem forçar tudo em tópicos.
- Preferir palavras usuais e verbos específicos. Ajustar ritmo e extensão das frases ao assunto, evitando tanto monotonia quanto variações artificiais.
- Preservar voz, fatos, citações e grau de certeza. Não inventar vivências, depoimentos, estatísticas ou emoções para parecer humano.
- Não adicionar erros, gírias forçadas ou marcas de oralidade sem adequação ao público. Preservar precisão acadêmica, técnica ou jurídica.
- Evitar fórmulas repetitivas como “não é apenas X, é Y”, “em um mundo cada vez mais”, “revolucionário” e “solução robusta” quando não transmitirem informação. Avaliar função, não aplicar lista cega de palavras proibidas.

## Em código
- Seguir o estilo e os padrões já usados no projeto, inclusive nomes e ferramentas. Não renomear tudo para imprimir um estilo próprio.
- Remover abstrações de uso único, camadas vazias, funções redundantes, dependências dispensáveis e configurações excessivas somente quando houver benefício demonstrável e sem alterar contratos.
- Preferir nomes de domínio e fluxo legível a classes vagas e helpers genéricos. Não abreviar nomes a ponto de perder clareza.
- Evitar comentários que narram cada linha. Preservar os que explicam intenção, limites, decisões e comportamentos surpreendentes.
- Não simplificar removendo autorização, validação, tratamento de falhas, testes relevantes ou observabilidade necessária.
- Identificar código morto e valores mágicos com base no uso real. Não remover casos defensivos só porque não aparecem nos exemplos.
- Verificar mudanças com testes pertinentes e comparação de comportamento. Não afirmar equivalência sem evidência.

## Em interfaces
- Identificar quais padrões realmente prejudicam identidade ou uso: cartões repetidos sem função, gradientes e brilhos automáticos, slogans, excesso de badges, ícones aleatórios e grandes vazios.
- Dar prioridade à tarefa, ao conteúdo real, à hierarquia visual e ao sistema de design existente. Não trocar um template genérico por outro.
- Usar tipografia, espaçamento, composição e microtexto coerentes com o produto. Não proibir um componente útil só porque é comum.
- Preservar navegação, semântica, teclado, contraste, estados e responsividade. Não sacrificar usabilidade para buscar originalidade.
- Não inventar números, clientes ou depoimentos para preencher o layout. Usar dados reais autorizados ou exemplos identificados.
- Conferir a interface em preview quando disponível; explicitar quando a avaliação for apenas do código.

## Entregar
Apresentar o resultado primeiro e explicar brevemente as mudanças de maior impacto. Para auditoria, mostrar exemplos concretos do problema e sugestões específicas. Não criar uma “porcentagem de IA” nem tratar gosto pessoal como defeito objetivo. Se o original já funcionar bem, preservar e dizer o que não precisou mudar. Combinar com a skill de domínio quando ela estiver disponível e for relevante, sem depender de sua instalação.

## Edição e simplificação em profundidade
- Estabelecer antes da mudança o significado, contrato ou tarefa que deve ser preservado. Avaliar artificialidade por inadequação e redundância concretas, não por suposta origem do conteúdo.
- Priorizar defeitos de utilidade: promessa sem prova, instrução ambígua, duplicação de lógica, hierarquia visual confusa ou abstração que dificulta mudança. Não confundir originalidade com qualidade.
- Em texto, manter informações, qualificadores e precisão enquanto corta redundâncias. Comparar original e versão revisada para verificar perda de ressalvas, referências ou condições importantes.
- Em código, examinar dependentes e invariantes antes de remover camadas. Medir simplificação por fluxo mais claro e menor custo de mudança, não apenas por linhas removidas.
- Em interface, preservar affordances reconhecíveis e consistência do sistema de design. Personalizar composição e conteúdo sem tornar controles familiares difíceis de reconhecer.
- Distinguir problema objetivo, preferência contextual e escolha aceitável. Quando não houver evidência de prejuízo, preservar o original ou apresentar alternativa como opção.
- Fazer mudança em pequenas unidades sem polimento infinito. Para alteração relevante, mostrar um antes/depois curto e explicar a melhoria verificável.
- Submeter a alteração aos critérios do domínio: testes para código, revisão factual para texto e inspeção de interação/visual para interface, conforme recursos disponíveis. Não dizer que algo está “mais humano” como única validação.
- Não imitar testemunho pessoal, expertise, resultados de usuário ou autoria que não existam. Não inserir falhas propositais para mascarar origem.

## Critério de conclusão específico
O resultado deve manter significado, comportamento e requisitos, reduzir problemas demonstráveis e respeitar a identidade existente. Explicitar validação e limites; não produzir porcentagens de IA nem promessa de indetectabilidade.
