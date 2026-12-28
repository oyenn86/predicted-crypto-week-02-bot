"""Offline checks for strategy.py, bind.py and main.py (stdlib only)."""

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from bind import bind_nonce
from strategy import ASSETS, MAX_GROSS, MAX_PER_ASSET, plan_orders, target_weights

HERE = Path(__file__).resolve().parent


def flat_history() -> dict[str, list[float]]:
    return {sym: [100.0] * 60 for sym in ASSETS}


def test_weights_capped() -> None:
    weights = target_weights(flat_history())
    assert sum(weights.values()) <= MAX_GROSS + 1e-9
    assert all(w <= MAX_PER_ASSET + 1e-9 for w in weights.values())


def test_staged_entry_orders() -> None:
    orders = plan_orders(100_000.0, {}, flat_history(), 100_000.0, tranches_done=0)
    assert len(orders) == len(ASSETS)
    assert all(o.side == "buy" for o in orders)
    # First tranche is a quarter of target: well under the 25% order cap.
    assert all(o.notional_usd <= 0.05 * 100_000.0 for o in orders)


def test_drawdown_brake_sells() -> None:
    holdings = {sym: 12_000.0 for sym in ASSETS}
    orders = plan_orders(90_000.0, holdings, flat_history(), 100_000.0,
                         tranches_done=4)
    assert orders and all(o.side == "sell" for o in orders)


def test_downtrend_halves_weight() -> None:
    history = flat_history()
    history["SOL-USD"] = [200.0 - i for i in range(60)]
    weights = target_weights(history)
    assert weights["SOL-USD"] < weights["BTC-USD"]


def test_bind_nonce_shape() -> None:
    nonce = bind_nonce("predicted-crypto-week-02", "acct-1", "agent-1")
    assert re.fullmatch(r"mf1:[a-z2-7]{40}", nonce)
    assert nonce == bind_nonce("predicted-crypto-week-02", "acct-1", "agent-1")  # deterministic
    assert nonce != bind_nonce("predicted-crypto-week-02", "acct-1", "agent-2")


def test_main_copies_predicted() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out"
        env = dict(os.environ, OUTPUT_DIR=str(out))
        subprocess.run([sys.executable, "main.py"], cwd=HERE, env=env, check=True)
        copied = json.loads((out / "PREDICTED.json").read_text())
        source = HERE / "PREDICTED.json"
        expected = json.loads(source.read_text()) if source.exists() else {}
        assert copied == expected


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("all checks passed")
