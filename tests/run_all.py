"""
Executa todas as suítes de teste determinísticas da Fênix numa só chamada.
São agnósticas de SO: mesma saída no macOS (dev) e no Windows (delegacias).

Uso:  PYTHONPATH=<raiz> .venv/bin/python tests/run_all.py
"""
import importlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

SUITES = [
    "tests.test_derivation_chains",
    "tests.test_recovery_advanced",
    "tests.test_decode_physical",
    "tests.test_blockchain_assets",
]


def main():
    total = 0
    failed = 0
    for name in SUITES:
        mod = importlib.import_module(name)
        tests = [v for k, v in sorted(vars(mod).items()) if k.startswith("test_")]
        print(f"\n== {name} ({len(tests)} testes) ==")
        for t in tests:
            total += 1
            try:
                t()
            except Exception as e:  # noqa: BLE001 - relatório de teste
                failed += 1
                print(f"  ✗ {t.__name__}: {e}")
    print(f"\n{'='*50}\nTotal: {total} | Falhas: {failed}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
