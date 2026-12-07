from datetime import date, datetime, timedelta
from app.services.lista import SignupIn, compute_list

DAY = date(2026, 12, 9)
BEFORE, AFTER = datetime(2026, 12, 9, 16, 0), datetime(2026, 12, 9, 18, 0)


def su(i, member, minute, out=None):
    return SignupIn(i, f"P{i}", member, datetime(2026, 12, 9, 10, 0) + timedelta(minutes=minute), out)


def labels(entries):
    return [e.label for e in entries]


def test_before_close_labels_by_position():
    st = compute_list([su(i, True, i) for i in range(18)] + [su(100+i, False, 100+i) for i in range(14)], DAY, BEFORE)
    assert labels(st.members) == ["garantido"]*16 + ["espera"]*2
    assert labels(st.others) == ["garantido"]*8 + ["aguarda sobra"]*4 + ["espera"]*2
    assert not st.closed and st.confirmed_ids == set()


def test_close_few_members_fills_with_nonmembers_up_to_12():
    st = compute_list([su(i, True, i) for i in range(10)] + [su(100+i, False, 100+i) for i in range(15)], DAY, AFTER)
    assert sum(e.label == "confirmado" for e in st.others) == 12
    assert len(st.confirmed_ids) == 22


def test_close_few_nonmembers_fills_with_member_waitlist():
    st = compute_list([su(i, True, i) for i in range(20)] + [su(100+i, False, 100+i) for i in range(5)], DAY, AFTER)
    assert sum(e.label == "confirmado" for e in st.members) == 19
    assert [e.wait_position for e in st.members if e.label == "espera"] == [1]


def test_withdrawal_after_close_promotes_same_list_first():
    s = [su(i, True, i) for i in range(17)] + [su(100+i, False, 100+i) for i in range(9)]
    s[0] = su(0, True, 0, out=datetime(2026, 12, 9, 17, 10))
    st = compute_list(s, DAY, AFTER)
    assert 16 in st.confirmed_ids and 0 not in st.confirmed_ids and 108 not in st.confirmed_ids


def test_withdrawal_with_empty_own_waitlist_promotes_other_list_within_cap():
    # 16 sócios, 10 não sócios: fecha com 16 + 8; sai um sócio -> entra o 9º não sócio
    s = [su(i, True, i) for i in range(16)] + [su(100+i, False, 100+i) for i in range(10)]
    s[0] = su(0, True, 0, out=datetime(2026, 12, 9, 17, 10))
    assert 108 in compute_list(s, DAY, AFTER).confirmed_ids
    # já com 12 não sócios confirmados, sai um sócio e não há sócio na espera -> ninguém da outra lista entra
    s2 = [su(i, True, i) for i in range(12)] + [su(100+i, False, 100+i) for i in range(14)]
    s2[0] = su(0, True, 0, out=datetime(2026, 12, 9, 17, 10))
    st2 = compute_list(s2, DAY, AFTER)
    assert sum(e.label == "confirmado" for e in st2.others) == 12


def test_late_signup_confirmed_only_if_room():
    s = [su(i, True, i) for i in range(10)] + [su(100+i, False, 100+i) for i in range(8)]
    s.append(SignupIn(50, "Tarde", True, datetime(2026, 12, 9, 17, 15)))
    assert 50 in compute_list(s, DAY, AFTER).confirmed_ids
    full = [su(i, True, i) for i in range(16)] + [su(100+i, False, 100+i) for i in range(8)]
    full.append(SignupIn(50, "Tarde", True, datetime(2026, 12, 9, 17, 15)))
    st = compute_list(full, DAY, AFTER)
    assert 50 not in st.confirmed_ids and st.members[-1].label == "espera"


def test_same_instant_tie_broken_by_seq():
    t = datetime(2026, 12, 9, 10, 0, 0, 1)
    s = [SignupIn(7, "B", False, t, None, seq=2), SignupIn(8, "A", False, t, None, seq=1),
         SignupIn(9, "C", False, datetime(2026, 12, 9, 10, 0, 0, 0), None, seq=3)]
    assert [e.player_id for e in compute_list(s, DAY, BEFORE).others] == [9, 8, 7]


def test_resignup_goes_to_the_end():
    s = [su(1, True, 0, out=datetime(2026, 12, 9, 11, 0)), su(2, True, 5), SignupIn(1, "P1", True, datetime(2026, 12, 9, 12, 0))]
    assert [e.player_id for e in compute_list(s, DAY, BEFORE).members] == [2, 1]
