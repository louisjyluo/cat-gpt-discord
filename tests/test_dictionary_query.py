import json
import unittest
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from dictionary_chart import render_dictionary_chart
from dictionary_query import execute_dictionary_query, parse_dictionary_query


ENTRIES = [
  ("GG", "good game", "7", datetime(2025, 11, 1, 6, 45, tzinfo=timezone.utc)),
  ("GG", "good grapes", "8", datetime(2025, 11, 1, 7, 45, tzinfo=timezone.utc)),
  ("GG", "good grief", "7", datetime(2025, 11, 2, 8, 15, tzinfo=timezone.utc)),
  ("HF", "have fun", None, datetime(2025, 11, 4, 7, 45, tzinfo=timezone.utc)),
  ("NT", "nice try", None, None),
]


def run_query(source, entries=ENTRIES):
  return execute_dictionary_query(parse_dictionary_query(source, 7), entries)


class DictionaryQueryTests(unittest.TestCase):
  def test_find_combines_filters_and_limits_after_sorting(self):
    result = run_query('dict find acro:gg phrase:"Good G" owner:me sort:newest limit:1')
    self.assertEqual(result.total, 2)
    self.assertEqual([entry[1] for entry in result.entries], ["good grief"])
    self.assertEqual(run_query('find owner:<@!8>').entries, [ENTRIES[1]])

  def test_count_groups_current_owners_and_acronym_collisions(self):
    self.assertEqual(run_query("count owner:unclaimed").total, 2)
    self.assertEqual(run_query("count by:acro limit:1").groups, [("GG", 3)])
    self.assertEqual(run_query("count by:owner sort:key").groups, [("7", 2), ("8", 1), (None, 2)])

  def test_find_and_accepts_quoted_terms_and_wildcards(self):
    result = run_query('dict find phrase:"Good G" and PHRASE:%game% owner:me')
    self.assertEqual(result.entries, [ENTRIES[0]])

  def test_or_counts_overlapping_matches_once_and_combines_with_other_fields(self):
    result = run_query("count acro:G% OR acro:GG OR acro:HF owner:me OR owner:unclaimed by:acro")
    self.assertEqual(result.total, 3)
    self.assertEqual(result.groups, [("GG", 2), ("HF", 1)])

  def test_xor_requires_exactly_one_match(self):
    result = run_query("find phrase:good XOR phrase:game XOR phrase:gri")
    self.assertEqual(result.entries, [ENTRIES[1]])
    self.assertEqual(run_query("count phrase:good XOR phrase:game XOR phrase:ame").total, 2)
    self.assertEqual(run_query("find owner:me XOR owner:<@!7> XOR owner:8").entries, [ENTRIES[1]])

  def test_mixed_boolean_operators_use_and_then_xor_then_or(self):
    self.assertEqual(run_query("count phrase:good XOR phrase:good AND phrase:grief").total, 2)
    self.assertEqual(run_query("count phrase:game OR phrase:good XOR phrase:game").total, 3)
    self.assertEqual(run_query('count phrase:"good OR game"').total, 0)

  def test_wildcards_match_substrings_and_whole_words(self):
    entries = [
      ("AHHA", "say Ahha now", "7", None),
      ("EHHÖ", "éhhö", "8", None),
      ("ZZHHA", "zzhha", "7", None),
      ("1HH2", "1hh2", "7", None),
      ("HH", "hh", "7", None),
    ]
    self.assertEqual(run_query("count phrase:%hh%", entries).total, 5)
    self.assertEqual(run_query("count phrase:%hh% owner:me", entries).total, 4)
    self.assertEqual(run_query("count phrase:.hh.", entries).total, 2)
    self.assertEqual(run_query("count acro:.hh.", entries).total, 2)
    self.assertEqual(run_query("count acro:%hh", entries).total, 1)
    self.assertEqual(run_query("count phrase:say%.HH.%now", entries).total, 1)

  def test_literal_text_and_escaped_wildcards(self):
    entries = [("M", "Mr. 100%", "7", None), ("MM", "mrs 100", "8", None)]
    self.assertEqual(run_query("count acro:m", entries).total, 1)
    self.assertEqual(run_query("count phrase:MR", entries).total, 2)
    self.assertEqual(run_query(r'count phrase:"mr\."', entries).total, 1)
    self.assertEqual(run_query(r'count phrase:"100\%"', entries).total, 1)

  def test_calendar_bounds_use_vancouver_dates_across_dst(self):
    result = run_query("count since:2025-11-01 before:2025-11-04 by:day fill:zero")
    self.assertEqual(result.total, 3)
    self.assertEqual(result.groups, [(date(2025, 11, 1), 1), (date(2025, 11, 2), 1), (date(2025, 11, 3), 1)])
    self.assertEqual(run_query("count by:month").groups, [(date(2025, 10, 1), 1), (date(2025, 11, 1), 3), (None, 1)])

  def test_empty_weeks_include_the_calendar_bucket_intersecting_the_range(self):
    result = run_query("count since:2026-11-01 before:2026-11-11 by:week fill:zero", [])
    self.assertEqual(result.groups, [(date(2026, 10, 26), 0), (date(2026, 11, 2), 0), (date(2026, 11, 9), 0)])

  def test_invalid_queries_fail_before_reading_dictionary_entries(self):
    for source in (
      'find phrase:"missing quote', "find owner:alice", "find by:owner", "count guild:42",
      "count by:day fill:zero", "count sort:count", "find acro:GG acro:HF", "find limit:0",
      "count since:2026-11-03 before:2026-11-03", "count since:20261103",
      "find OR acro:GG", "find acro:GG OR", "find acro:GG OR phrase:game", "find acro:GG OR OR acro:HF",
      'find phrase:good AND phrase:" "', "find owner:me XOR owner:alice", "find limit:1 OR limit:2",
    ):
      with self.subTest(source=source), self.assertRaises(ValueError):
        parse_dictionary_query(source, 7)


class DictionaryChartTests(unittest.TestCase):
  def test_renders_time_series_and_categorical_counts_as_png(self):
    charts = [
      ("count since:2025-11-01 before:2025-11-05 by:day fill:zero", "auto"),
      ("count by:week", "bar"),
      ("count by:owner", "bar"),
      ("count acro:GG OR acro:HF by:acro", "pie"),
      ("count", "auto"),
    ]
    for source, style in charts:
      with self.subTest(source=source, style=style):
        with render_dictionary_chart(run_query(source), style, owner_names={"7": "$Alice$"}) as png:
          self.assertEqual(png.read(8), b"\x89PNG\r\n\x1a\n")

  def test_chart_without_dated_groups_reports_no_plot_data(self):
    with self.assertRaisesRegex(ValueError, "no data to plot"):
      render_dictionary_chart(run_query("count by:day", [ENTRIES[-1]]))


class DictionaryPlotToolTests(unittest.IsolatedAsyncioTestCase):
  async def test_agent_repairs_invalid_sort_for_daily_chart(self):
    import llm

    def plot_call(query):
      function = SimpleNamespace(name="plot_dictionary", arguments=json.dumps({"query": query}))
      message = SimpleNamespace(tool_calls=[SimpleNamespace(function=function)])
      return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    create = AsyncMock(side_effect=[plot_call("count by:day sort:date"), plot_call("count by:day")])
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    msg = SimpleNamespace(
      author=SimpleNamespace(id=7),
      content="catgpt make a graph of amount of acros made per day for all days with acros made",
    )
    with patch.object(llm, "catClient", client):
      action = await llm.chat(msg)

    self.assertEqual(action, {"action": "dict_plot", "query": "count by:day", "style": "auto"})
    self.assertEqual(create.await_count, 2)
    repair = create.await_args.kwargs
    self.assertIn("Grouped counts support", repair["messages"][0]["content"])
    self.assertEqual(repair["messages"][-1]["content"], msg.content)
    self.assertEqual([tool["function"]["name"] for tool in repair["tools"]], ["plot_dictionary"])
    result = run_query(action["query"])
    self.assertTrue(all(count > 0 for _, count in result.groups))
    with render_dictionary_chart(result, action["style"]) as png:
      self.assertEqual(png.read(8), b"\x89PNG\r\n\x1a\n")
