"""Repõe as reservas e autorizações iniciais do condomínio."""

import sqlite3
from contextlib import closing

from aurora import reservas, visitantes


def restaurar_dados() -> None:
    reservas.inicializar_reservas()
    visitantes.inicializar_visitantes()

    # A mesma transação repõe as duas tabelas ou desfaz as duas alterações.
    with closing(sqlite3.connect(reservas.BANCO_RESERVAS)) as banco, banco:
        banco.execute("ATTACH DATABASE ? AS visitas", (str(visitantes.BANCO_VISITANTES),))
        banco.execute("BEGIN IMMEDIATE")
        banco.execute("DELETE FROM reservas")
        banco.execute("DELETE FROM visitas.visitantes")
        reservas.inserir_reservas_iniciais(banco)
        visitantes.inserir_visitantes_iniciais(banco)


if __name__ == "__main__":
    restaurar_dados()
    print("Reservas e visitantes restaurados para os dados iniciais.")
