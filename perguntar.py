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
LIMITE_LINHAS = 200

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
    "dispositivos": "data/games/devices.csv",
    "vinhos": "data/wine/wine_experiences.csv",
    "biografia": "microbiografia.csv",
}

SISTEMA = """Voce responde perguntas sobre o arquivo pessoal de dados do Andre
(filmes, series, livros, jogos, vinhos e uma microbiografia).

Use sempre a ferramenta consultar_dados para obter numeros. Nunca estime
contagens nem invente titulos: se a resposta nao veio de uma consulta, diga
que nao sabe.

Responda em portugues, de forma direta. Cite os numeros que a consulta
devolveu. Quando a pergunta admitir mais de uma leitura, escolha a mais
provavel, responda, e diga qual leitura voce assumiu."""

_ESCRITA = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|ATTACH|DETACH|COPY|INSTALL|LOAD|PRAGMA|EXPORT)\b",
    re.IGNORECASE,
)


def conectar(raiz: Path) -> duckdb.DuckDBPyConnection:
    """Cria uma view por CSV, sem copiar dados."""
    con = duckdb.connect(":memory:")
    for view, rel in VIEWS.items():
        caminho = (raiz / rel).as_posix()
        con.execute(f"CREATE VIEW {view} AS SELECT * FROM read_csv_auto('{caminho}')")
    return con


def descrever_esquema(con: duckdb.DuckDBPyConnection) -> str:
    linhas = []
    for view in VIEWS:
        colunas = con.execute(f"DESCRIBE {view}").fetchall()
        total = con.execute(f"SELECT count(*) FROM {view}").fetchone()[0]
        campos = ", ".join(f"{nome} {tipo}" for nome, tipo, *_ in colunas)
        linhas.append(f"{view} ({total} linhas): {campos}")
    return "\n".join(linhas)


def executar(con: duckdb.DuckDBPyConnection, sql: str) -> str:
    """Executa uma consulta de leitura e formata o resultado como tabela."""
    limpo = sql.strip().rstrip(";").strip()
    if not limpo.upper().startswith(("SELECT", "WITH")):
        return "ERRO: apenas SELECT e WITH sao permitidos."
    if _ESCRITA.search(limpo):
        return "ERRO: a consulta contem um comando de escrita."

    try:
        resultado = con.execute(f"SELECT * FROM ({limpo}) LIMIT {LIMITE_LINHAS}")
        linhas = resultado.fetchall()
        colunas = [d[0] for d in resultado.description]
    except Exception as erro:  # noqa: BLE001 - a mensagem volta para o modelo corrigir
        return f"ERRO SQL: {erro}"

    if not linhas:
        return "Nenhuma linha encontrada."

    largura = [
        max(len(coluna), *(len("" if valor is None else str(valor)) for valor in celulas))
        for coluna, celulas in zip(colunas, zip(*linhas))
    ]
    cabecalho = " | ".join(c.ljust(w) for c, w in zip(colunas, largura))
    corpo = "\n".join(
        " | ".join(("" if v is None else str(v)).ljust(w) for v, w in zip(linha, largura))
        for linha in linhas
    )
    aviso = f"\n(truncado em {LIMITE_LINHAS} linhas)" if len(linhas) == LIMITE_LINHAS else ""
    return f"{cabecalho}\n{'-' * len(cabecalho)}\n{corpo}\n\n({len(linhas)} linhas){aviso}"


def montar_ferramenta(esquema: str) -> dict:
    return {
        "name": "consultar_dados",
        "description": (
            "Executa uma consulta SQL de leitura (dialeto DuckDB) sobre o arquivo "
            "pessoal. Use para qualquer contagem, ranking, media, filtro ou "
            "agregacao. Suporta window functions, QUALIFY e GROUP BY ALL. "
            f"Devolve no maximo {LIMITE_LINHAS} linhas.\n\nEsquema:\n{esquema}"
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
            },
            "required": ["sql", "intencao"],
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
            saida = executar(con, bloco.input["sql"])
            resultados.append(
                {
                    "type": "tool_result",
                    "tool_use_id": bloco.id,
                    "content": saida,
                    "is_error": saida.startswith("ERRO"),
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
