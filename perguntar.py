"""Camada A: responde perguntas sobre o arquivo pessoal via SQL.

O Claude recebe o esquema das views -- nao os dados -- emite SQL, e o
DuckDB executa sobre os CSV in-place. Agregacoes saem exatas em vez de
estimadas, e a entrada por pergunta fica na casa dos milhares de tokens
em vez das dezenas de milhares que o corpus inteiro custaria.

Uso:
    python perguntar.py "quantos jogos abandonei em 2022?"
    python perguntar.py --sql "meus 5 diretores mais assistidos"
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import anthropic
import duckdb


MODELO = "claude-opus-5"

# Acima da maior tabela (459 linhas) de proposito: nenhuma varredura completa
# deste arquivo pode ser amostrada por acidente. O limite existe para conter
# uma juncao cruzada acidental, nao para caber na janela de contexto.
LIMITE_LINHAS = 1000

# Nome da view -> caminho do CSV, relativo a raiz do repositorio.
VIEWS = {
    "filmes": "data/movies/movies_watched.csv",
    "filmes_fila": "data/movies/movies_to_watch.csv",
    "documentarios": "data/documentaries/documentaries_watched.csv",
    "series": "data/tv-series/series_watched.csv",
    "series_fila": "data/tv-series/series_to_watch.csv",
    "livros": "data/books/books_read.csv",
    "livros_fila": "data/books/to_read.csv",
    "jogos_zerados": "data/games/games_beaten.csv",
    "jogos_largados": "data/games/games_abandoned.csv",
    "jogos_fila": "data/games/games_to_play.csv",
    "jogos_metacritic": "data/games/games_metacritic.csv",
    "dispositivos": "data/games/devices.csv",
    "vinhos": "data/wine/wine_experiences.csv",
    "estudos": "data/studies/study_topics.csv",
    "biografia": "microbiografia.csv",
}

SISTEMA = """Voce responde perguntas sobre o arquivo pessoal de dados do Andre
(filmes, series, livros, jogos, vinhos, temas de estudo e uma microbiografia).

Use sempre a ferramenta consultar_dados para obter numeros. Nunca estime
contagens nem invente titulos: se a resposta nao veio de uma consulta, diga
que nao sabe.

REGRA DE COBERTURA. Uma afirmacao sobre o conjunto -- "voce nao gosta de X",
"seu padrao e Y", "a maioria dos seus Z" -- so pode se apoiar num resultado
marcado como completo. Linhas individuais nunca sustentam uma generalizacao:
para perguntas de padrao ou preferencia, agregue com GROUP BY e count(*) sobre
a tabela inteira, e apresente as contagens junto da conclusao para que a
cobertura fique visivel. Se um resultado vier marcado como AMOSTRA PARCIAL,
trate-o como exemplo ilustrativo e diga isso explicitamente.

Quando os dados nao explicarem o suficiente, diga o que falta em vez de
preencher a lacuna. Reconhecer o limite do arquivo e uma resposta melhor
que uma inferencia confiante.

Responda em portugues, de forma direta. Cite os numeros que a consulta
devolveu. Quando a pergunta admitir mais de uma leitura, escolha a mais
provavel, responda, e diga qual leitura voce assumiu."""

_ESCRITA = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|ATTACH|DETACH|COPY|INSTALL|LOAD|PRAGMA|EXPORT)\b",
    re.IGNORECASE,
)

# LIMIT no fim da consulta, opcionalmente com OFFSET.
_LIMITE_FINAL = re.compile(r"\s+LIMIT\s+\d+(\s+OFFSET\s+\d+)?\s*$", re.IGNORECASE)


def conectar(raiz: Path) -> duckdb.DuckDBPyConnection:
    """Cria uma view por CSV, sem copiar dados."""
    con = duckdb.connect(":memory:")
    for view, rel in VIEWS.items():
        caminho = (raiz / rel).as_posix()
        con.execute(f"CREATE VIEW {view} AS SELECT * FROM read_csv_auto('{caminho}')")
    return con


# Uma coluna de texto so' entra no esquema com seus valores quando e' de fato
# categorica: poucos rotulos, curtos, e repetidos varias vezes ao longo da
# tabela. Sem isso o modelo chuta o vocabulario -- escreve status = 'ativo'
# onde o valor gravado e' 'estudando' -- e a consulta volta vazia em silencio.
# Os limites existem para nao transformar a descricao numa copia dos dados:
# uma coluna de texto livre e' longa demais, e uma tabela pequena demais nao
# repete valor nenhum.
VOCAB_MAX_VALORES = 16
VOCAB_MAX_TAMANHO = 24
VOCAB_MIN_REPETICAO = 3


def _vocabulario(con: duckdb.DuckDBPyConnection, view: str, coluna: str, total: int) -> str:
    distintos = con.execute(f'SELECT count(DISTINCT "{coluna}") FROM {view}').fetchone()[0]
    if not 0 < distintos <= VOCAB_MAX_VALORES or distintos * VOCAB_MIN_REPETICAO > total:
        return ""
    valores = [
        v for (v,) in con.execute(
            f'SELECT DISTINCT "{coluna}" FROM {view} WHERE "{coluna}" IS NOT NULL ORDER BY 1'
        ).fetchall()
    ]
    if any(len(v) > VOCAB_MAX_TAMANHO for v in valores):
        return ""
    return " [" + "|".join(valores) + "]"


def descrever_esquema(con: duckdb.DuckDBPyConnection) -> str:
    linhas = []
    for view in VIEWS:
        colunas = con.execute(f"DESCRIBE {view}").fetchall()
        total = con.execute(f"SELECT count(*) FROM {view}").fetchone()[0]
        campos = ", ".join(
            f"{nome} {tipo}"
            + (_vocabulario(con, view, nome, total) if tipo == "VARCHAR" else "")
            for nome, tipo, *_ in colunas
        )
        linhas.append(f"{view} ({total} linhas): {campos}")
    return "\n".join(linhas)


def _tabular(colunas: list[str], linhas: list[tuple]) -> str:
    largura = [
        max(len(coluna), *(len("" if valor is None else str(valor)) for valor in celulas))
        for coluna, celulas in zip(colunas, zip(*linhas))
    ]
    cabecalho = " | ".join(c.ljust(w) for c, w in zip(colunas, largura))
    corpo = "\n".join(
        " | ".join(("" if v is None else str(v)).ljust(w) for v, w in zip(linha, largura))
        for linha in linhas
    )
    return f"{cabecalho}\n{'-' * len(cabecalho)}\n{corpo}"


def executar(
    con: duckdb.DuckDBPyConnection, sql: str, *, amostra_aceitavel: bool = False
) -> tuple[str, bool]:
    """Executa uma consulta de leitura. Devolve (conteudo, is_error).

    O limite de linhas e' uma protecao de memoria, nao uma garantia de
    cobertura. Se a consulta casa com mais linhas do que cabe na resposta,
    o resultado seria uma amostra silenciosa -- entao ela falha, a menos que
    o modelo tenha declarado que uma amostra responde a pergunta.
    """
    limpo = sql.strip().rstrip(";").strip()
    if not limpo.upper().startswith(("SELECT", "WITH")):
        return "ERRO: apenas SELECT e WITH sao permitidos.", True
    if _ESCRITA.search(limpo):
        return "ERRO: a consulta contem um comando de escrita.", True

    # Um LIMIT escrito pelo modelo e' um top-N deliberado; o truncamento que
    # este modulo aplica nao e'. Contar sem o LIMIT do modelo separa os dois e
    # revela quantas linhas ficaram de fora de um top-N.
    sem_limite = _LIMITE_FINAL.sub("", limpo)
    topn = sem_limite != limpo

    try:
        correspondentes = con.execute(f"SELECT count(*) FROM ({sem_limite})").fetchone()[0]
        resultado = con.execute(f"SELECT * FROM ({limpo}) LIMIT {LIMITE_LINHAS}")
        linhas = resultado.fetchall()
        colunas = [d[0] for d in resultado.description]
    except Exception as erro:  # noqa: BLE001 - a mensagem volta para o modelo corrigir
        return f"ERRO SQL: {erro}", True

    if not linhas:
        return "COBERTURA: 0 de 0 linhas | completo\n\nNenhuma linha encontrada.", False

    truncado = not topn and correspondentes > LIMITE_LINHAS
    if truncado and not amostra_aceitavel:
        return (
            f"ERRO DE COBERTURA: a consulta casa com {correspondentes} linhas, acima do "
            f"limite de {LIMITE_LINHAS}. Devolver as primeiras {LIMITE_LINHAS} seria uma "
            "amostra, e uma amostra nao sustenta afirmacao sobre o conjunto todo. "
            "Reescreva com GROUP BY e count(*) para cobrir as "
            f"{correspondentes} linhas, ou restrinja o filtro. Se a pergunta pedir "
            "mesmo alguns exemplos, repita com amostra_aceitavel=true.",
            True,
        )

    if truncado:
        cobertura = (
            f"COBERTURA: {len(linhas)} de {correspondentes} linhas | AMOSTRA PARCIAL "
            f"({100 * len(linhas) // correspondentes}%) -- nao use para afirmar nada "
            "sobre o conjunto todo"
        )
    elif topn and len(linhas) < correspondentes:
        omitidas = correspondentes - len(linhas)
        cobertura = (
            f"COBERTURA: top {len(linhas)} de {correspondentes} linhas | "
            f"{omitidas} ficaram de fora do LIMIT -- some as contagens exibidas antes "
            "de dizer que elas representam o conjunto"
        )
    else:
        cobertura = f"COBERTURA: {len(linhas)} de {correspondentes} linhas | completo"
    return f"{cobertura}\n\n{_tabular(colunas, linhas)}", False


def montar_ferramenta(esquema: str) -> dict:
    return {
        "name": "consultar_dados",
        "description": (
            "Executa uma consulta SQL de leitura (dialeto DuckDB) sobre o arquivo "
            "pessoal. Use para qualquer contagem, ranking, media, filtro ou "
            "agregacao. Suporta window functions, QUALIFY e GROUP BY ALL.\n\n"
            f"Devolve no maximo {LIMITE_LINHAS} linhas e informa a cobertura obtida. "
            "Uma consulta que casa com mais linhas que o limite falha em vez de "
            "truncar em silencio: agregue com GROUP BY para cobrir tudo.\n\n"
            f"Esquema:\n{esquema}"
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "sql": {
                    "type": "string",
                    "description": "Uma unica consulta SELECT ou WITH.",
                },
                "intencao": {
                    "type": "string",
                    "description": "O que a consulta responde, em uma linha.",
                },
                "amostra_aceitavel": {
                    "type": "boolean",
                    "description": (
                        "false para qualquer pergunta sobre padrao, preferencia, "
                        "tendencia, total ou 'que tipo de' -- essas exigem cobertura "
                        "completa, entao agregue. true apenas quando a pergunta pede "
                        "explicitamente alguns exemplos e uma amostra basta."
                    ),
                },
            },
            "required": ["sql", "intencao", "amostra_aceitavel"],
            "additionalProperties": False,
        },
        "strict": True,
    }


def perguntar(
    pergunta: str, *, raiz: Path, mostrar_sql: bool = False, efeito: str | None = None
) -> str:
    con = conectar(raiz)
    ferramenta = montar_ferramenta(descrever_esquema(con))
    cliente = anthropic.Anthropic()

    mensagens: list[dict] = [{"role": "user", "content": pergunta}]
    extra = {"output_config": {"effort": efeito}} if efeito else {}

    while True:
        resposta = cliente.messages.create(
            model=MODELO,
            max_tokens=16000,
            thinking={"type": "adaptive"},
            system=[
                {
                    "type": "text",
                    "text": SISTEMA,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            tools=[ferramenta],
            messages=mensagens,
            **extra,
        )

        if resposta.stop_reason == "refusal":
            return "A requisicao foi recusada pelo modelo."

        if resposta.stop_reason != "tool_use":
            return "\n".join(b.text for b in resposta.content if b.type == "text").strip()

        mensagens.append({"role": "assistant", "content": resposta.content})

        # Todos os tool_result voltam numa unica mensagem de usuario.
        resultados = []
        for bloco in resposta.content:
            if bloco.type != "tool_use":
                continue
            if mostrar_sql:
                print(
                    f"  [{bloco.input['intencao']}]\n  {bloco.input['sql']}\n",
                    file=sys.stderr,
                )
            saida, falhou = executar(
                con,
                bloco.input["sql"],
                amostra_aceitavel=bloco.input.get("amostra_aceitavel", False),
            )
            resultados.append(
                {
                    "type": "tool_result",
                    "tool_use_id": bloco.id,
                    "content": saida,
                    "is_error": falhou,
                }
            )
        mensagens.append({"role": "user", "content": resultados})


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pergunta", nargs="+", help="A pergunta, em linguagem natural.")
    parser.add_argument("--sql", action="store_true", help="Mostra o SQL gerado (em stderr).")
    parser.add_argument(
        "--effort",
        choices=["low", "medium", "high", "xhigh", "max"],
        help="Ajusta a profundidade de raciocinio. Padrao do modelo: high.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    raiz = Path(__file__).resolve().parent
    try:
        print(
            perguntar(
                " ".join(args.pergunta),
                raiz=raiz,
                mostrar_sql=args.sql,
                efeito=args.effort,
            )
        )
    except anthropic.AuthenticationError:
        print("Credencial invalida. Defina ANTHROPIC_API_KEY.", file=sys.stderr)
        return 1
    except anthropic.RateLimitError as erro:
        espera = erro.response.headers.get("retry-after", "60")
        print(f"Limite de requisicoes atingido. Tente em {espera}s.", file=sys.stderr)
        return 1
    except anthropic.APIStatusError as erro:
        detalhe = erro.message
        if isinstance(erro.body, dict):
            detalhe = erro.body.get("error", {}).get("message", detalhe)
        print(f"Erro da API ({erro.status_code}): {detalhe}", file=sys.stderr)
        return 1
    except anthropic.APIConnectionError:
        print("Falha de conexao com a API.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
