"""Normaliza os CSV do repositorio para consulta direta pelo DuckDB.

O leitor de CSV do DuckDB roda em modo estrito e recusa arquivos com
terminadores de linha mistos -- condicao que surgia aqui porque
`core.autocrlf` reescreve LF como CRLF na working tree enquanto algumas
ferramentas acrescentam linhas em LF ao mesmo arquivo.

Uso:
    python normalize_data.py            # aplica as correcoes
    python normalize_data.py --check    # valida sem escrever (exit 1 se sujo)
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path


BOM = b"\xef\xbb\xbf"

# Valores-sentinela gravados como texto onde o correto e' ausencia de valor.
# Mantidos, eles forcam o DuckDB a inferir VARCHAR em colunas numericas --
# `seasons` vira texto e `WHERE seasons > 3` para de funcionar.
SENTINELAS = ("UNDEFINED",)


@dataclass
class Resultado:
    caminho: Path
    problemas: list[str] = field(default_factory=list)

    @property
    def sujo(self) -> bool:
        return bool(self.problemas)


def arquivos_de_dados(raiz: Path) -> list[Path]:
    return sorted(p for p in raiz.rglob("*.csv") if ".git" not in p.parts)


def normalizar(bruto: bytes) -> tuple[bytes, list[str]]:
    """Devolve o conteudo corrigido e a lista de problemas encontrados."""
    problemas: list[str] = []
    dados = bruto

    if dados.startswith(BOM):
        problemas.append("BOM UTF-8 no inicio")
        dados = dados[len(BOM) :]

    crlf = dados.count(b"\r\n")
    total_lf = dados.count(b"\n")
    if crlf and total_lf > crlf:
        problemas.append(f"terminadores mistos ({crlf} CRLF, {total_lf - crlf} LF)")
    elif crlf:
        problemas.append("terminadores CRLF")
    dados = dados.replace(b"\r\n", b"\n").replace(b"\r", b"\n")

    linhas = dados.split(b"\n")
    while linhas and not linhas[-1].strip():
        linhas.pop()

    # split/join no mesmo separador e' identidade, entao campos entre aspas
    # contendo virgula atravessam intactos mesmo sem parsing de CSV.
    trocas = 0
    for i, linha in enumerate(linhas):
        campos = linha.split(b",")
        alterou = False
        for j, campo in enumerate(campos):
            if campo.strip().decode("utf-8", "replace") in SENTINELAS:
                campos[j] = b""
                alterou = True
                trocas += 1
        if alterou:
            linhas[i] = b",".join(campos)
    if trocas:
        problemas.append(f"{trocas} valor(es) sentinela em vez de campo vazio")

    dados = b"\n".join(linhas) + b"\n"
    if not bruto.endswith(b"\n"):
        problemas.append("sem quebra de linha final")

    return dados, problemas


def processar(caminho: Path, *, escrever: bool) -> Resultado:
    bruto = caminho.read_bytes()
    corrigido, problemas = normalizar(bruto)
    if escrever and corrigido != bruto:
        caminho.write_bytes(corrigido)
    return Resultado(caminho, problemas)


def verificar_duckdb(arquivos: list[Path]) -> list[str]:
    """Confirma que cada CSV abre no modo estrito do DuckDB."""
    try:
        import duckdb
    except ImportError:
        return ["duckdb nao instalado -- pule com `pip install -r requirements.txt`"]

    con = duckdb.connect(":memory:")
    falhas = []
    for p in arquivos:
        try:
            con.execute(f"SELECT 1 FROM read_csv_auto('{p.as_posix()}') LIMIT 1")
        except Exception as erro:  # noqa: BLE001 - a mensagem do DuckDB e' o diagnostico
            falhas.append(f"{p}: {str(erro).splitlines()[0]}")
    return falhas


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--check",
        action="store_true",
        help="Valida sem escrever. Sai com status 1 se algum arquivo estiver fora do padrao.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    raiz = Path(__file__).resolve().parent
    arquivos = arquivos_de_dados(raiz)

    resultados = [processar(p, escrever=not args.check) for p in arquivos]
    sujos = [r for r in resultados if r.sujo]

    for r in sujos:
        rel = r.caminho.relative_to(raiz).as_posix()
        verbo = "encontrado" if args.check else "corrigido"
        print(f"{rel}: {'; '.join(r.problemas)} [{verbo}]")

    falhas = verificar_duckdb(arquivos)
    for f in falhas:
        print(f"DuckDB: {f}", file=sys.stderr)

    if args.check:
        if sujos or falhas:
            print(
                f"\n{len(sujos)} arquivo(s) fora do padrao. "
                "Rode 'python normalize_data.py' e faca commit do resultado.",
                file=sys.stderr,
            )
            return 1
        print(f"{len(arquivos)} arquivos OK.")
        return 0

    print(f"\n{len(sujos)} de {len(arquivos)} arquivos normalizados.")
    return 1 if falhas else 0


if __name__ == "__main__":
    raise SystemExit(main())
