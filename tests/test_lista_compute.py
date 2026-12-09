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


CLOSE = datetime(2026, 12, 9, 17, 0)


def test_signup_exactly_at_close_is_in_base():
    # 17 sócios + 7 não sócios antes; não sócio às 17:00 entra na conta do fechamento (n = 8),
    # não como chegada tardia (que encontraria 24 confirmados e iria para a espera)
    s = [su(i, True, i) for i in range(17)] + [su(100+i, False, 100+i) for i in range(7)]
    s.append(SignupIn(50, "Hora H", False, CLOSE, seq=50))
    st = compute_list(s, DAY, AFTER)
    assert 50 in st.confirmed_ids and 16 not in st.confirmed_ids


def test_withdrawal_exactly_at_close_removed_before_allocation():
    s = [su(i, True, i) for i in range(17)] + [su(100+i, False, 100+i) for i in range(8)]
    s[0] = su(0, True, 0, out=CLOSE)
    st = compute_list(s, DAY, AFTER)
    assert 0 not in st.confirmed_ids
    assert [e.player_id for e in st.members] == list(range(1, 17))


def test_now_equal_close_is_closed():
    st = compute_list([su(i, True, i) for i in range(3)], DAY, CLOSE)
    assert st.closed and st.confirmed_ids == {0, 1, 2}


def test_before_close_signup_and_withdrawal_at_now():
    s = [su(1, True, 0, out=BEFORE), SignupIn(2, "P2", True, BEFORE)]
    assert [e.player_id for e in compute_list(s, DAY, BEFORE).members] == [2]


def test_after_close_positions_and_wait_positions():
    s = [su(i, True, i) for i in range(18)] + [su(100+i, False, 100+i) for i in range(8)]
    s[3] = su(3, True, 3, out=datetime(2026, 12, 9, 17, 10))
    st = compute_list(s, DAY, AFTER)
    assert [e.player_id for e in st.members] == [0, 1, 2] + list(range(4, 18))
    assert [e.position for e in st.members] == list(range(1, 18))
    assert labels(st.members) == ["confirmado"]*16 + ["espera"]
    assert [e.wait_position for e in st.members] == [None]*16 + [1]
    others = [su(i, True, i) for i in range(10)] + [su(100+i, False, 100+i) for i in range(15)]
    st2 = compute_list(others, DAY, AFTER)
    assert [e.position for e in st2.others] == list(range(1, 16))
    assert [e.wait_position for e in st2.others] == [None]*12 + [1, 2, 3]


def test_late_nonmember_turned_away_by_cap_while_room_left():
    s = [su(i, True, i) for i in range(10)] + [su(100+i, False, 100+i) for i in range(12)]
    s.append(SignupIn(60, "Tarde N", False, datetime(2026, 12, 9, 17, 15), seq=60))
    s.append(SignupIn(61, "Tarde S", True, datetime(2026, 12, 9, 17, 20), seq=61))
    st = compute_list(s, DAY, AFTER)
    assert 60 not in st.confirmed_ids and st.others[-1].label == "espera" and st.others[-1].wait_position == 1
    assert 61 in st.confirmed_ids and len(st.confirmed_ids) == 23


def test_waitlisted_withdrawal_after_close_only_removes():
    s = [su(i, True, i) for i in range(18)] + [su(100+i, False, 100+i) for i in range(8)]
    s[16] = su(16, True, 16, out=datetime(2026, 12, 9, 17, 10))
    st = compute_list(s, DAY, AFTER)
    assert st.confirmed_ids == set(range(16)) | set(range(100, 108))
    assert [(e.player_id, e.position, e.wait_position) for e in st.members if e.label == "espera"] == [(17, 17, 1)]


# Funcionário (staff): aparece com os não sócios, mas a vaga segue a fila dos sócios.
def staff(i, minute, out=None):
    return SignupIn(i, f"F{i}", False, datetime(2026, 12, 9, 10, 0) + timedelta(minutes=minute), out, staff=True)


def test_staff_shown_with_nonmembers_but_outside_their_cap():
    # 12 não sócios já garantidos/aguardando; o funcionário vem depois e mesmo assim é garantido
    s = [su(i, True, i) for i in range(10)] + [su(100+i, False, 100+i) for i in range(12)] + [staff(200, 200)]
    st = compute_list(s, DAY, BEFORE)
    mauro = [e for e in st.others if e.player_id == 200]
    assert mauro and mauro[0].label == "garantido" and mauro[0].staff and not mauro[0].member
    assert [e.player_id for e in st.members] == list(range(10))
    st2 = compute_list(s, DAY, AFTER)
    assert 200 in st2.confirmed_ids
    assert sum(e.label == "confirmado" for e in st2.others if not e.staff) == 12
    assert len(st2.confirmed_ids) == 23


def test_staff_takes_a_member_slot_in_signup_order():
    # 16 sócios antes dele: o funcionário é o 17º da fila dos sócios -> espera 1
    s = [su(i, True, i) for i in range(16)] + [staff(200, 50)] + [su(100+i, False, 100+i) for i in range(8)]
    before = compute_list(s, DAY, BEFORE)
    assert [e.label for e in before.others if e.player_id == 200] == ["espera"]
    st = compute_list(s, DAY, AFTER)
    assert 200 not in st.confirmed_ids
    assert [(e.label, e.wait_position) for e in st.others if e.player_id == 200] == [("espera", 1)]
    # um sócio desiste depois das 17h: o funcionário é o próximo da fila dos sócios
    s[0] = su(0, True, 0, out=datetime(2026, 12, 9, 17, 10))
    assert 200 in compute_list(s, DAY, AFTER).confirmed_ids


def test_staff_listed_among_nonmembers_in_signup_order():
    s = [su(100, False, 0), staff(200, 1), su(101, False, 2)]
    assert [e.player_id for e in compute_list(s, DAY, BEFORE).others] == [100, 200, 101]
    assert [e.player_id for e in compute_list(s, DAY, AFTER).others] == [100, 200, 101]
    assert [e.position for e in compute_list(s, DAY, AFTER).others] == [1, 2, 3]
