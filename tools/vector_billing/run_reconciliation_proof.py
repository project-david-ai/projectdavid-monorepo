"""Run reconciliation acceptance in an isolated disposable MySQL container."""

import sys

import run_proof

if __name__ == "__main__":
    run_proof.TEST = "pd_inventory_reconciliation_proof.py"
    sys.exit(run_proof.main())
