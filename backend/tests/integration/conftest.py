import contextlib
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from gastoba.domain.excecoes import ErroDeDominio
from gastoba.infrastructure.persistencia.banco import criar_engine, criar_fabrica_de_sessoes
from gastoba.infrastructure.persistencia.modelos import Base


@pytest.fixture
def em_paralelo(monkeypatch):
    """Roda ``acao`` em várias threads, cada uma com conexão própria, que se esperam logo depois
    da primeira chamada a ``classe.metodo`` (a leitura de que a escrita depende).

    Sem nada que as serialize, todas leem antes de qualquer uma gravar. Com a trava, as outras
    ainda nem leram: a espera expira, a primeira grava e as demais seguem sobre o resultado dela.
    Devolve o retorno de cada thread, ou o erro de domínio que ela recebeu.
    """

    def executar(classe, metodo, acao, vezes=4):
        original = getattr(classe, metodo)
        encontro = threading.Barrier(vezes)
        thread = threading.local()

        def ler_e_esperar(*argumentos, **nomeados):
            lido = original(*argumentos, **nomeados)
            if not getattr(thread, "ja_esperou", False):
                thread.ja_esperou = True
                with contextlib.suppress(threading.BrokenBarrierError):
                    encontro.wait(timeout=0.5)
            return lido

        def tentar(indice):
            try:
                return acao(indice)
            except ErroDeDominio as erro:
                return erro

        monkeypatch.setattr(classe, metodo, ler_e_esperar)
        with ThreadPoolExecutor(vezes) as executor:
            resultados = list(executor.map(tentar, range(vezes)))
        monkeypatch.setattr(classe, metodo, original)
        return resultados

    return executar


@pytest.fixture
def fabrica_de_sessoes(tmp_path):
    # criar_engine liga o PRAGMA foreign_keys; o esquema vem dos modelos, sem migrations.
    engine = criar_engine(f"sqlite:///{tmp_path}/repositorios.db")
    Base.metadata.create_all(engine)
    yield criar_fabrica_de_sessoes(engine)
    engine.dispose()
