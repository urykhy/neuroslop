from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from sqlc_client.postgres_stats import ROLE_SETTING, Counters, Entry, single_execution

SAMPLED = datetime(2026, 1, 2, tzinfo=UTC)
OLD = SAMPLED - timedelta(seconds=3)
NEW = SAMPLED + timedelta(seconds=1)


def counters(calls):
    return Counters(calls, 3 * calls, 4 * calls, 5 * calls, 6 * calls, 7 * calls, Decimal(128 * calls))


def test_postgres_delta_for_existing_and_new_entries():
    assert single_execution(Entry(OLD, counters(2)), Entry(OLD, counters(3)), SAMPLED) == counters(1)
    assert single_execution(None, Entry(NEW, counters(1)), SAMPLED) == counters(1)


@pytest.mark.parametrize(("before", "after"), [
    (Entry(OLD, counters(2)), Entry(OLD, counters(4))),  # Overlapping executions
    (Entry(OLD, counters(2)), Entry(NEW, counters(3))),  # Counter reset or entry replaced
    (Entry(OLD, counters(2)), Entry(OLD, counters(2))),  # No new execution
    (None, Entry(OLD, counters(1))),  # Missing from baseline but wasn't new
])
def test_postgres_rejects_ambiguous_deltas(before, after):
    assert single_execution(before, after, SAMPLED) is None


def test_role_setting_detection_does_not_confuse_search_path_with_role_changes():
    assert ROLE_SETTING.match("SET LOCAL /* comment */ ROLE my_role")
    assert ROLE_SETTING.match("SET SESSION AUTHORIZATION 'alice'")
    assert ROLE_SETTING.match('SET "role" = alice')
    assert ROLE_SETTING.match("RESET ALL")
    assert not ROLE_SETTING.match("SET search_path TO role, public")
