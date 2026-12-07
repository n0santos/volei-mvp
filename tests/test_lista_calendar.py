from datetime import date, datetime
from app.services.lista import current_game_day, next_game_day, suspension_day, is_game_day

MON, WED, FRI = date(2026, 12, 7), date(2026, 12, 9), date(2026, 12, 11)

def test_next_game_day_skips_non_game_and_cancelled_days():
    assert next_game_day(MON, set()) == WED
    assert next_game_day(MON, {WED}) == FRI
    assert next_game_day(FRI, set()) == date(2026, 12, 14)

def test_current_game_day_is_today_until_21h_then_next():
    assert current_game_day(datetime(2026, 12, 7, 8, 0), set()) == MON
    assert current_game_day(datetime(2026, 12, 7, 20, 59), set()) == MON
    assert current_game_day(datetime(2026, 12, 7, 21, 0), set()) == WED
    assert current_game_day(datetime(2026, 12, 8, 12, 0), set()) == WED   # terça
    assert current_game_day(datetime(2026, 12, 7, 12, 0), {MON}) == WED

def test_suspension_is_next_game_still_open_when_confirmed():
    assert suspension_day(MON, datetime(2026, 12, 7, 22, 0), set()) == WED
    assert suspension_day(MON, datetime(2026, 12, 9, 17, 1), set()) == FRI   # quarta já fechou
    assert suspension_day(MON, datetime(2026, 12, 7, 22, 0), {WED}) == FRI

def test_is_game_day():
    assert is_game_day(WED, set()) and not is_game_day(WED, {WED})
    assert not is_game_day(date(2026, 12, 8), set())
