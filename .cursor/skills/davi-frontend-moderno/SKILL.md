---
name: davi-frontend-moderno
description: Criar ou refinar interfaces web modernas, responsivas e acessíveis com direção visual própria e linguagem natural. Usar para páginas, dashboards, formulários e componentes, especialmente quando o usuário pede visual profissional, menos genérico ou sem aparência de template de IA.
---

# Front-end com identidade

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


## Entender o produto
1. Ler a stack, componentes, estilos, tokens, rotas e instruções existentes. Trabalhar com React, Vue, Thymeleaf, Bootstrap ou outra tecnologia já adotada; não migrar o projeto para seguir uma preferência.
2. Identificar público, tarefa principal, conteúdo real, marca e referências disponíveis. Se houver identidade estabelecida, preservá-la. Na ausência de referências, escolher uma direção coerente com o produto e explicar brevemente.
3. Interpretar “sem parecer IA” como pedido de especificidade, consistência e qualidade visual. Não prometer autoria humana nem resultado em detectores.

## Projetar e implementar
- Definir hierarquia tipográfica, escala de espaçamento, grid, paleta, contraste, formas e iconografia antes de espalhar estilos por componentes. Preferir tokens e componentes reutilizados.
- Compor cada tela a partir da tarefa real. Variar densidade e estrutura conforme o conteúdo, evitando repetir indiscriminadamente cartões, grandes áreas vazias ou seções decorativas.
- Evitar por padrão gradientes roxos, brilhos, glassmorphism, emojis como ícones, slogans vagos e grandes títulos sem função. Usar um desses recursos apenas quando a direção visual o justificar; não transformá-los em proibição universal.
- Criar acabamento concreto: alinhamentos consistentes, proporções equilibradas, rótulos claros, controles reconhecíveis e detalhes de interação úteis. Preferir simplicidade a efeitos gratuitos.
- Escrever em português natural conforme o produto, com verbos específicos e instruções curtas. Não inventar depoimentos, clientes, métricas ou prova social. Identificar dados de demonstração.
- Usar imagens e ícones existentes ou de origem apropriada; não inventar URLs. Evitar novas fontes remotas ou bibliotecas quando os recursos locais forem suficientes.
- Implementar comportamento real no escopo pedido: navegação, validação e feedback. Quando a API estiver ausente, isolar o mock e indicar a limitação; não exibir sucesso fictício em operações reais.
- Incluir estados relevantes de carregamento, vazio, erro, sucesso, foco, hover e desabilitado. Não depender apenas de cor para transmitir informação.
- Usar HTML semântico, labels associados, ordem de foco, teclado, contraste e mensagens de erro compreensíveis. Preferir elementos nativos e reduzir movimento quando solicitado pelo sistema.
- Fazer layout responsivo por necessidade do conteúdo; considerar texto longo, zoom, menus, tabelas e telas pequenas. Não ocultar ações essenciais para fazer caber.
- Preservar regras de negócio e segurança. Não renderizar conteúdo não confiável como HTML nem embutir segredos no cliente.

## Conferir visualmente
1. Executar verificações disponíveis e abrir a interface em preview/navegador quando houver ferramenta autorizada. Inspecionar telas móvel e desktop e interações principais.
2. Corrigir overflow, cortes, contraste ruim, desalinhamentos e estados ausentes encontrados. Testar teclado e formulário quando pertinentes.
3. Se não houver preview, dizer que a inspeção visual não foi realizada; não apresentar compilação como prova de qualidade visual.
4. Responder em português com direção escolhida, mudanças, verificações e limitações reais. Evitar alegações de conformidade integral de acessibilidade sem auditoria.

## Engenharia e direção de produto em profundidade
- Definir o fluxo principal e seus critérios de sucesso. Priorizar arquitetura da informação e ação principal antes de decoração; usar conteúdo representativo e extremos reais de tamanho.
- Distinguir estado local de interação, estado de servidor e estado persistido na URL. Não duplicar fontes de verdade; proteger contra resposta antiga sobrescrevendo uma mais recente.
- Em ações assíncronas, tratar envio duplicado, timeout, cancelamento, resultado desconhecido e retry. Usar atualização otimista somente com reversão/compensação e confirmação compatíveis com o domínio.
- Preservar contratos da API e tratamento de sessão expirada, acesso negado e erro de validação por campo. Não apresentar falta de permissão como lista vazia por conveniência.
- Escolher componentes e limites de responsabilidade pela repetição e comportamento reais. Evitar tanto um componente monolítico quanto wrappers sem valor para cada elemento.
- Avaliar desempenho a partir de medições disponíveis: carregamento, estabilidade visual, interação, requisições e bundle. Usar orçamento acordado quando existir; não inventar pontuação ou melhora percentual.
- Considerar imagens responsivas, dimensões reservadas, carregamento e hidratação somente conforme a stack. Não adicionar memoização ou virtualização sem problema demonstrado.
- Conferir leitura por teclado, foco após navegação/modal/erro, nomes acessíveis e anúncios de estado quando pertinentes. Ferramentas automáticas não substituem a inspeção manual; não atribuir certificação.
- Fazer QA com dados longos, estado vazio, erro, baixa largura e zoom, além do caminho feliz. Verificar browsers suportados pelo projeto quando houver acesso; registrar cobertura real.
- Ao redesenhar, manter uma tese visual breve e justificar escolhas por produto e conteúdo. Usar screenshots para revisar consistência quando houver preview, sem depender de gostos genéricos ou layouts da moda.

## Critério de conclusão específico
O fluxo principal precisa funcionar ou ter limitações explicitadas; os estados de falha relevantes devem ser compreensíveis, a navegação por teclado verificável e o layout conferido nas larguras disponíveis. Separar implementação, teste funcional e inspeção visual.
