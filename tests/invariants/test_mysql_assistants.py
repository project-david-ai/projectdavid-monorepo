"""What Core asks MySQL for when it lists assistants, on MySQL (marker ``mysql``): INV-AGT-01.
``test_assistants.py`` has the other proofs of this context.
"""

from __future__ import annotations

import pytest

from test_assistants import (  # noqa: F401  (a fixture)
    service,
    test_a_summary_says_who_has_the_coding_tool_and_reads_no_tool as summaries_say_who_codes,
)
from test_mysql_run_claim import engine  # noqa: F401  (a fixture)

pytestmark = pytest.mark.mysql


@pytest.mark.invariant("INV-AGT-01")
def test_the_server_finds_the_coding_tool_among_an_assistants_tools(
    db, make, service  # noqa: F811
):
    summaries_say_who_codes(db, make, service)
