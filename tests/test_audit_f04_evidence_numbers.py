"""Audit F04, e2e 2026-11-28: the evidence reader joined the numbers of a compact JSON list ("[32000000000,
27000000000]" became one number, because every comma was deleted to read "1,234,567"), so a dollar figure taken from
a compact array was removed as unsupported. JSON is read as JSON; prose keeps its thousands rule."""
import json

from app import ai_policy as P

E = P._evidence_numbers


def test_a_compact_list_of_integers_gives_each_number():
    assert E("[32000000000,27000000000]") == [27000000000.0, 32000000000.0]


def test_a_list_of_floats_and_a_nested_structure_give_every_number():
    assert E("[1.5,2.25,-3.5]") == [-3.5, 1.5, 2.25]
    assert E('{"a":{"b":[1,{"c":300}],"d":4.5},"e":[[7,8],[9]]}') == [1.0, 4.5, 7.0, 8.0, 9.0, 300.0]


def test_json_inside_a_string_inside_json_is_read():
    ctx = json.dumps([{"role": "user", "content": 'CONTEXT\n```json\n{"q":{"cash":[32000000000,27000000000]}}\n```'}])
    assert E(ctx) == [27000000000.0, 32000000000.0]


def test_prose_thousands_are_still_one_number_and_two_figures_stay_two():
    assert E("revenue was 1,234,567 last year") == [1234567.0]
    assert E("Revenue 1,234,567.89 grew") == [1234567.89]
    assert E("$32 billion and 27 billion") == [27.0, 32.0]
    assert E("the values [1,234] here") == [1.0, 234.0]       # no space inside brackets: two values, never one


def test_a_dollar_answer_from_a_compact_array_grounds_with_nothing_removed():
    ctx = json.dumps([{"role": "user", "content": '{"quarterly_cash":{"operating_cash_flow":[32000000000,27000000000,'
                                                  '24000000000],"free_cash_flow":[29000000000,24000000000,21000000000]}}'}])
    g = P.ground("Q4 operating cash flow was $32.00B. Free cash flow was $24 billion in Q3 and $21.0 billion in Q2.", ctx, [])
    assert g["removed"] == 0, g["removed_items"]


def test_a_figure_that_is_not_in_the_array_is_still_removed():
    ctx = json.dumps([{"role": "user", "content": '{"operating_cash_flow":[32000000000,27000000000]}'}])
    g = P.ground("Operating cash flow was $59 billion, the two quarters together. Q4 was $32 billion.", ctx, [])
    assert g["removed"] == 1 and "$59" in g["removed_items"][0]["text"]


def test_a_year_or_an_id_in_the_json_counts_as_it_always_did_but_is_not_a_dollar_match():
    # numbers in a key or string were evidence before this change too (the old reader took every digit run); a
    # bare year does not support a money figure at a different value, and the tolerance is the same 0.5 percent
    ctx = json.dumps([{"content": '{"id":123456,"year":2026,"revenue":[391000000000]}'}])
    g = P.ground("Revenue was $391 billion. It was $2026 billion.", ctx, [])
    assert g["removed"] == 1
