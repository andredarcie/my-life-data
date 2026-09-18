# Temas de estudo

Um arquivo só: [`study_topics.csv`](study_topics.csv). Um tema por linha, com o
estado atual na coluna `status`.

## Por que um arquivo e não três

O resto do repositório separa por arquivo o que já foi consumido do que está na
fila (`books_read` / `to_read`, `games_beaten` / `games_to_play`). Isso funciona
lá porque assistir a um filme é terminal: uma vez assistido, sempre assistido.

Estudo não é terminal. Um tema entra na fila, vira estudo ativo, é pausado,
retomado anos depois e aprofundado. Se cada estado fosse um arquivo, cada
transição seria mover uma linha entre arquivos — e o histórico do tema morreria
no `git log` de dois arquivos diferentes. Com `status` numa coluna, a transição
é editar uma célula e o histórico fica inteiro num só lugar.

Corolário prático: **não crie `study_to_learn.csv`**. Um tema que você quer
estudar e ainda não começou entra aqui com `status = fila`.

## Colunas

| coluna | obrigatória | descrição |
|---|---|---|
| `topic` | sim | O tema, o mais concreto possível: `Apache Kafka`, não `mensageria`. |
| `area` | sim | Agrupador. Vocabulário aberto, mas reaproveite os existentes. |
| `status` | sim | Ver abaixo. |
| `level` | sim | Ver abaixo. Profundidade alcançada, não esforço gasto. |
| `started_year` | sim | Ano em que comecei a estudar. |
| `last_year` | sim | Ano da última atividade. Igual a `started_year` se foi pontual. |
| `main_resource` | não | Livro, curso ou doc principal. Vazio é normal. |
| `notes` | não | Contexto livre, normalmente a evidência que ancora os anos. Vazio é normal. |

### Sobre a origem das linhas

Nem toda linha veio de um registro. Parte foi deduzida do que o resto do
arquivo torna quase impossível não ter acontecido — ninguém faz onze anos de
ASP.NET sem Entity Framework, nem estuda complexidade de algoritmos sem
estruturas de dados. Essas linhas carregam em `notes` o raciocínio que as
justifica, e nelas `level` e os anos são estimativa, não registro.

Não há marca formal separando os dois conjuntos: o texto de `notes` é o que
distingue uma evidência ("Projeto AI Platformer Trainer") de uma dedução
("pré-requisito duplo: Arquitetura Transformer e gráficos 3D").

### `status`

| valor | significado |
|---|---|
| `estudando` | Houve atividade nos últimos 12 meses. |
| `estudado` | Cheguei ao nível registrado em `level` e parei por decisão. |
| `pausado` | Parei antes de chegar onde queria. Posso retomar. |
| `fila` | Quero estudar, ainda não comecei. `level` fica vazio. |

A diferença entre `estudado` e `pausado` é intenção, não profundidade: `estudado`
é ponto final escolhido, `pausado` é interrupção.

### `level`

`basico` · `intermediario` · `avancado`

Três valores nomeados em vez de uma nota de 1 a 5, de propósito. Uma escala
numérica vira preenchimento automático — em `games_abandoned.csv`, 93% das
linhas têm `score = 3`. Escolher entre três palavras obriga a decidir.

## Duas colunas de ano, não uma

`started_year` e `last_year` significam coisas diferentes e nunca devem ser
fundidas. É o mesmo erro que `year_played` comete em `games_abandoned.csv`,
onde o campo significa "ano em que joguei" em algumas linhas e "ano em que
decidi que não vou jogar" em outras — e por isso a taxa de conclusão exibida
no dashboard cai de 60% para 31%.

Um tema com `started_year = 2015` e `last_year = 2026` é uma trilha de onze
anos. Um com `2016` e `2016` foi um contato pontual. Com uma coluna só, os
dois ficariam indistinguíveis.

## Consultando

O arquivo está registrado como a view `estudos` em `perguntar.py`:

```
python perguntar.py "quais temas eu estou estudando agora?"
python perguntar.py "em que ano eu estudei mais coisas novas?"
python perguntar.py "quais temas eu pausei e nunca retomei?"
```
