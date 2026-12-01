---
name: davi-ux-ui-design
description: Projetar e revisar experiência do usuário e interfaces de produtos digitais. Usar para jornadas, arquitetura da informação, navegação, wireframes, protótipos, sistemas de design, acessibilidade e testes de usabilidade. Integrar necessidade do usuário e viabilidade técnica com identidade visual específica.
---

# UX/UI e design de produto

## 1. Entender a tarefa e as pessoas
- Identificar objetivo do produto, tarefa principal, público, contexto de uso, restrições e métricas existentes. Ler telas, conteúdo, stack e design system disponíveis.
- Distinguir pesquisa real de suposição. Não inventar entrevistas, personas validadas, testes com usuários, métricas ou taxa de conversão.
- Em falta de dados, declarar hipóteses e escolher uma direção reversível; perguntar somente sobre escolhas que mudem materialmente a solução.
- Em projeto existente, preservar contratos, linguagem, padrões e funcionalidades. Não migrar a stack por preferência de design.

## 2. Estruturar a experiência
- Mapear entrada, passos, decisão, resultado e recuperação do fluxo principal. Incluir papéis, permissões e pré-condições que alterem a jornada.
- Priorizar conteúdo e ação pela tarefa, não pela moda visual. Escolher arquitetura da informação, rótulos e navegação coerentes.
- Reduzir carga cognitiva com agrupamento, reconhecimento, padrões familiares e informação progressiva quando útil. Não esconder ações necessárias para reduzir cliques artificialmente.
- Tornar custos, consequências e estado atual claros. Tratar voltar, cancelar, desfazer e retomar quando aplicáveis.
- Evitar padrões manipulativos: urgência falsa, opção prejudicial pré-selecionada, recusa escondida e cancelamento dificultado. Não inventar prova social.

## 3. Desenhar antes de polir
- Propor um fluxo ou wireframe simples quando a estrutura ainda estiver indefinida. Para alteração pequena, ir diretamente ao componente.
- Comparar alternativas somente quando houver trade-off relevante. Explicar a escolha pelo contexto de uso e requisitos.
- Definir hierarquia, grid, densidade, tipografia, espaçamento, cores semânticas e iconografia. Reutilizar tokens e componentes; evitar estilos isolados sem necessidade.
- Construir identidade coerente com marca e conteúdo. Não repetir cartões, gradientes, slogans e grandes vazios automaticamente.
- Usar conteúdo representativo, inclusive nomes longos, listas extensas e dados faltantes. Identificar conteúdo de demonstração.
- Consultar referências atuais pertinentes quando necessário; não alegar que uma preferência estética é consenso científico.

## 4. Especificar comportamento completo
- Para componentes críticos, definir estado inicial, interação, sucesso, falha, vazio, carregamento, indisponibilidade e permissão insuficiente conforme o domínio.
- Em formulários, explicitar rótulos, exemplos, obrigatório/opcional e finalidade quando necessária; oferecer erro útil e preservar dados válidos.
- Tratar envio duplicado, confirmação tardia, perda de conexão e resultado desconhecido. Mostrar sucesso somente quando confirmado; usar otimista com recuperação coerente.
- Distinguir estado de servidor, interface e navegação. Não solucionar autorização apenas escondendo controles.
- Em privacidade, apresentar escolhas específicas e compreensíveis. Não exigir consentimento genérico para qualquer coleta; trabalhar com a análise jurídica pertinente.
- Projetar mobile e desktop pela prioridade do conteúdo. Conferir tabelas, menus, zoom e ações essenciais sem overflow acidental.

## 5. Acessibilidade como parte do fluxo
- Usar elementos semânticos e componentes nativos quando adequados.
- Conferir navegação por teclado, foco visível e retorno de foco em diálogos; evitar armadilhas de teclado.
- Associar labels, instruções e mensagens de erro aos campos. Dar nomes acessíveis a controles e alternativas apropriadas a imagens.
- Não depender só de cor; verificar contraste, ampliação, reflow e alvos de interação conforme critérios aplicáveis.
- Anunciar mudanças relevantes de estado e respeitar redução de movimento.
- Consultar a referência WCAG em references/fontes.md para critérios exatos, exceções e nível solicitado. Combinar inspeção manual e ferramentas; não garantir conformidade integral por um teste automático.

## 6. Prototipar, testar e iterar
- Se solicitado implementar, usar a stack existente e entregar a interação funcional; explicitar mocks e dependências ausentes.
- Verificar a jornada principal, falhas e recuperação em preview autorizado. Inspecionar larguras relevantes, teclado, foco, textos longos e estados vazios.
- Se não houver preview, separar avaliação por código de avaliação visual não realizada.
- Para pesquisa de usabilidade, formular tarefas sem ensinar o caminho. Planejar critérios de sucesso, erros e observações antes da sessão.
- Em sessões reais, observar sem induzir, registrar limites da amostra e coletar apenas dados autorizados. Nunca apresentar avaliação da própria IA como teste com usuários.
- Priorizar problemas por impacto, frequência observada e alcance; distinguir problemas comprovados de hipóteses de melhoria.
- Não inventar ganhos de conversão. Propor medição com proteção de privacidade quando houver hipótese de resultado.

## 7. Entregar para implementação
Para trabalho extenso, entregar fluxo, telas/estados, tokens e componentes, comportamento responsivo, requisitos de acessibilidade e critérios de aceitação. Para trabalho pequeno, entregar diretamente a alteração e sua justificativa.

Referenciar arquivos/componentes quando existirem, dependências e decisões pendentes. Usar a skill de front-end para implementação e a de antipadrões para refinamento quando disponíveis. Não tratar protótipo como produto publicado.

## Critério de conclusão
A tarefa principal tem caminho compreensível, feedback e recuperação; decisões se conectam ao contexto do produto; evidências e limitações estão explícitas. Distinguir projeto proposto, interface implementada e fluxo efetivamente testado. Responder em português claro.
