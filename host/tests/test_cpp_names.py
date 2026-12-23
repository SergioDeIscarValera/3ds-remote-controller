"""The names that a C++ compiler gives, as c++filt tells them but without their arguments."""

import pytest

from rc3ds.cpp_names import readable


@pytest.mark.parametrize(
    ("symbol", "name"),
    [
        ("_ZN4game4Ball4stepEv", "game::Ball::step"),
        ("_Z4playv", "play"),
        ("_ZL6hiddenv", "hidden"),
        ("_ZNK4game4Ball5speedEv.constprop.0", "game::Ball::speed"),
        ("_ZN12_GLOBAL__N_14poolD1Ev", "(anonymous namespace)::pool::~pool"),
        ("_ZNSt6vectorIiSaIiEE9push_backEOi", "std::vector::push_back"),
        ("_ZNSs6appendEPKc", "std::string::append"),
        ("_ZSt20__throw_length_errorPKc", "std::__throw_length_error"),
        (
            "_ZNSt12__shared_ptrIiLN9__gnu_cxx12_Lock_policyE2EEC1Ev",
            "std::__shared_ptr::__shared_ptr",
        ),
        ("_ZN4game5fixedILj15EEEvRAT__Kc", "game::fixed"),
        ("_ZN4gamelsERKNS_4BallE", "game::operator<<"),
        ("_ZnwjSt11align_val_t", "operator new"),
        ("_ZZN4game4playEP4BalliE5moves", "game::play::moves"),
        ("_ZZ4mainENKUliE_clEi", "main::a lambda::operator()"),
        (
            "_ZNSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEE9_M_appendEPKcj",
            "std::__cxx11::basic_string::_M_append",
        ),
    ],
)
def test_a_name_reads_as_in_the_source(symbol: str, name: str) -> None:
    assert readable(symbol) == name


@pytest.mark.parametrize("name", ["main", "_start", "_Z", "_ZN", "_ZN9short", "_ZNKSi6sentrycvbEv"])
def test_what_is_no_such_name_stays_as_it_is(name: str) -> None:
    assert readable(name) == name
