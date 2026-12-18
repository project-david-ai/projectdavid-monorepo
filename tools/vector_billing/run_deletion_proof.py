"""Use the publication proof's isolated launcher for the deletion suite."""

import sys

import run_proof

if __name__ == "__main__":
    run_proof.TEST = "pd_raw_deletion_proof.py"
    sys.exit(run_proof.main())
