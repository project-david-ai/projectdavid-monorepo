"""Run the Core entitlement proof against the isolated MySQL harness."""
import sys

import run_proof

if __name__ == "__main__":
    run_proof.TEST = "pd_storage_entitlement_proof.py"
    sys.exit(run_proof.main())
