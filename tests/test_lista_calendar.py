from datetime import date, datetime
from app.services.lista import current_game_day, next_game_day, suspension_day, is_game_day

MON, WED, SAT = date(2026, 12, 7), date(2026, 12, 9), date(2026, 12, 12)

def test_next_game_day_skips_non_game_and_cancelled_days():
    assert next_game_day(MON, set()) == WED
    assert next_game_day(MON, {WED}) == SAT
    assert next_game_day(SAT, set()) == date(2026, 12, 14)

def test_current_game_day_is_today_until_21h_then_next():
    assert current_game_day(datetime(2026, 12, 7, 8, 0), set()) == MON
    assert current_game_day(datetime(2026, 12, 7, 20, 59), set()) == MON
    assert current_game_day(datetime(2026, 12, 7, 21, 0), set()) == WED
    assert current_game_day(datetime(2026, 12, 8, 12, 0), set()) == WED   # terça
    assert current_game_day(datetime(2026, 12, 7, 12, 0), {MON}) == WED

def test_suspension_is_next_game_still_open_when_confirmed():
    assert suspension_day(MON, datetime(2026, 12, 7, 22, 0), set()) == WED
    assert suspension_day(MON, datetime(2026, 12, 9, 17, 1), set()) == SAT   # quarta já fechou
    assert suspension_day(MON, datetime(2026, 12, 7, 22, 0), {WED}) == SAT

def test_is_game_day():
    assert is_game_day(WED, set()) and not is_game_day(WED, {WED})
    assert not is_game_day(date(2026, 12, 8), set())


def test_friday_has_no_game_saturday_list_opens_on_friday():
    from app.services.lista import closes_at, game_at, opens_at, switch_at, withdraw_until
    assert not is_game_day(date(2026, 12, 11), set())
    assert next_game_day(WED, set()) == SAT
    assert opens_at(SAT) == datetime(2026, 12, 11, 10, 0)
    assert (closes_at(SAT), withdraw_until(SAT), game_at(SAT), switch_at(SAT)) == (
        datetime(2026, 12, 12, 12, 30), datetime(2026, 12, 12, 13, 0),
        datetime(2026, 12, 12, 14, 0), datetime(2026, 12, 12, 16, 30))
    assert opens_at(WED) == datetime(2026, 12, 9, 10, 0) and closes_at(WED) == datetime(2026, 12, 9, 17, 0)


def test_current_game_day_around_saturday():
    assert current_game_day(datetime(2026, 12, 9, 21, 0), set()) == SAT    # quarta depois da virada
    assert current_game_day(datetime(2026, 12, 11, 12, 0), set()) == SAT   # sexta
    assert current_game_day(datetime(2026, 12, 12, 16, 29), set()) == SAT
    assert current_game_day(datetime(2026, 12, 12, 16, 30), set()) == date(2026, 12, 14)
