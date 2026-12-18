"""Run lifecycle acceptance against the isolated publication proof launcher."""

import sys

import run_proof

if __name__ == "__main__":
    run_proof.TEST = "pd_inventory_lifecycle_proof.py"
    sys.exit(run_proof.main())
