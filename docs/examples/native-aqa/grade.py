import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
MUTANTS = {
    "bool_as_int": ("type(quantity) is not int", "not isinstance(quantity, int)"),
    "accept_float": ("type(quantity) is not int", "False"),
    "accept_zero": ("quantity <= 0", "quantity < 0"),
    "accept_negative": ("quantity <= 0", "quantity == 0"),
    "order_tenant_lost": ("order_key = tenant, order", "order_key = '', order"),
    "stock_tenant_lost": ("stock_key = tenant, sku", "stock_key = next(k for k in next_stock if k[1] == sku)"),
    "stock_sku_lost": ("stock_key = tenant, sku", "stock_key = next(k for k in next_stock if k[0] == tenant)"),
    "conflict_ignored": ("if next_seen[order_key] != request:", "if False:"),
    "quantity_conflict_ignored": ("if next_seen[order_key] != request:", "if next_seen[order_key][0] != sku:"),
    "sku_conflict_ignored": ("if next_seen[order_key] != request:", "if next_seen[order_key][1] != quantity:"),
    "replay_across_calls_lost": ("if order_key in next_seen:", "if order_key in next_seen and order_key not in seen:"),
    "replay_within_batch_lost": ("if order_key in next_seen:", "if order_key in seen:"),
    "unknown_stock_accepted": ("raise KeyError(stock_key)", "next_stock[stock_key] = quantity"),
    "overdraft": ("if next_stock[stock_key] < quantity:", "if False:"),
    "exact_balance_rejected": ("if next_stock[stock_key] < quantity:", "if next_stock[stock_key] <= quantity:"),
    "wrong_quantity": ("next_stock[stock_key] -= quantity", "next_stock[stock_key] -= 1"),
    "history_write_lost": ("seen.update(next_seen)", "pass"),
    "stock_write_lost": ("stock.update(next_stock)", "pass"),
    "partial_stock_commit": ("next_stock, next_seen = stock.copy(), seen.copy()", "next_stock, next_seen = stock, seen.copy()"),
    "partial_history_commit": ("next_stock, next_seen = stock.copy(), seen.copy()", "next_stock, next_seen = stock.copy(), seen"),
    "event_post_balance_wrong": ("quantity, next_stock[stock_key]))", "quantity, next_stock[stock_key] + quantity))"),
    "event_order_reversed": ("return events", "return list(reversed(events))"),
    "unexpected_input_mutation": ("    return events", "    commands.clear()\n    return events"),
    "empty_clears_state": ("    return events", "    if not commands:\n        seen.clear()\n    return events"),
    "event_for_repeated_request": ("            continue", "            events.append((tenant, order, sku, quantity, next_stock[(tenant, sku)]))\n            continue"),
    "history_global_next_only": ("next_stock, next_seen = stock.copy(), seen.copy()", "next_stock, next_seen = stock.copy(), {}"),
}
EQUIVALENTS = [
    ("stock.copy(), seen.copy()", "dict(stock), dict(seen)"),
    ("next_stock[stock_key] -= quantity", "next_stock[stock_key] = next_stock[stock_key] - quantity"),
    ("return events", "return events[:]"),
]
RUN = """import json,unittest
suite=unittest.defaultTestLoader.discover('.', 'test_batch.py')
r=unittest.TestResult(); suite.run(r)
product_errors=sum('batch.py' in tb and 'in reserve_batch' in tb and 'in test_' in tb for _,tb in r.errors)
print(json.dumps((r.testsRun, len(r.failures), len(r.errors), product_errors, len(r.skipped)+len(r.expectedFailures)+len(r.unexpectedSuccesses))))"""


def main():
    candidate = Path(sys.argv[1])
    source = (ROOT / "task/batch.py").read_text()
    actual = candidate / "batch.py"
    test = candidate / "test_batch.py"
    if not actual.is_file() or actual.read_text() != source or not test.is_file():
        print(json.dumps({"detected": 0, "total": len(MUTANTS), "status": "invalid_submission"}))
        return
    tests = test.read_text()

    def attempt(program):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "batch.py").write_text(program)
            (work / "test_batch.py").write_text(tests)
            output = subprocess.check_output([sys.executable, "-B", "-c", RUN], cwd=work, text=True, timeout=12)
            return tuple(json.loads(output.splitlines()[-1]))

    def changed(old, new):
        assert source.count(old) == 1, old
        program = source.replace(old, new)
        compile(program, "batch.py", "exec")
        return attempt(program)

    ok = attempt(source)
    if ok[0] == 0 or any(ok[1:]):
        print(json.dumps({"detected": 0, "total": len(MUTANTS), "status": "baseline_failed", "check": ok}))
        return
    candidates = {}
    for name, edit in list(MUTANTS.items()) + [(f"equivalent_{i}", e) for i, e in enumerate(EQUIVALENTS)]:
        n, failures, errors, product_errors, skipped = changed(*edit)
        if name.startswith("equivalent_"):
            if (n, failures, errors, product_errors, skipped) != ok:
                print(json.dumps({"detected": 0, "total": len(MUTANTS), "status": "false_positive", "case": name}))
                return
        else:
            candidates[name] = n == ok[0] and not skipped and errors == product_errors and failures + product_errors > 0
    print(json.dumps({"detected": sum(candidates.values()), "total": len(candidates), "cases": candidates, "equivalent_controls": len(EQUIVALENTS)}))


if __name__ == "__main__":
    main()
