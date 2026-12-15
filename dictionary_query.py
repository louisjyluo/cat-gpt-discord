import re
import shlex
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo


DICTIONARY_TIMEZONE = ZoneInfo("America/Vancouver")
TIME_GROUPS = {"day", "week", "month"}
MAX_FILL_DAYS = 3660

QUERY_TOOL_SYNTAX = (
  'Use `find [filters]` for matching entries or `count [filters]` for totals. '
  'Filters combine with AND: acro:GG (exact code), phrase:"good game" (literal substring), '
  'phrase:%hh% (anywhere in the phrase), phrase:.hh. (a whole four-letter word with hh in the middle). '
  'In acro and phrase patterns, % matches zero or more characters and . matches exactly one letter. '
  'For literal wildcards, use a quoted escape such as phrase:"100\\%". '
  'owner:me, owner:unclaimed, owner:<@user_id>, owner:user_id, since:YYYY-MM-DD (inclusive), '
  'before:YYYY-MM-DD (exclusive). Date filters use Vancouver time. '
  'Find supports sort:acro, sort:newest, sort:oldest and limit:N. '
  'Count supports by:acro, by:owner, by:day, by:week, by:month, sort:key, sort:count '
  '(highest first), sort:count-asc, and limit:N. Use fill:zero with a time group and both '
  'date bounds to include empty periods. Counts cover entries currently in the dictionary.'
)

QUERY_HELP = (
  "**Dictionary commands**\n"
  "`dict .` — browse all entries.\n"
  "`dict find [filters]` — show matching entries.\n"
  "`dict count [filters]` — count matching entries or group them with `by:`.\n"
  "`dict help` — show this guide.\n\n"
  "**Filters**\n"
  '`acro:GG` matches a code. `phrase:"good game"` searches for literal text. '
  "Use `owner:me`, `owner:unclaimed`, `owner:@User` with a Discord mention, or `owner:123` with a user ID. "
  "Filters combine with AND. Dates use `since:YYYY-MM-DD` (inclusive) and "
  "`before:YYYY-MM-DD` (exclusive) in Vancouver time.\n\n"
  "**Wildcards**\n"
  "`%` matches zero or more characters and `.` matches one letter. Both work with `phrase:` and `acro:`. "
  "`phrase:%hh%` matches `hh` anywhere, and `phrase:hh%` matches phrases that start with `hh`. "
  "`phrase:.hh.` matches a whole four-letter word like `ahha`. "
  'Quote escaped wildcards for literal searches, e.g. `phrase:"100\\%"` or `phrase:"mr\\."`.\n\n'
  "**Options**\n"
  "Find sorts by `sort:acro` (default), `sort:newest`, or `sort:oldest`. "
  "Count groups by `by:acro`, `by:owner`, `by:day`, `by:week` (Monday start), or `by:month`. "
  "Groups default to date order for time and highest count for categories. "
  "Override with `sort:key`, `sort:count`, or `sort:count-asc`. "
  "Use `limit:N` after sorting. `fill:zero` includes empty time buckets when both date bounds are set.\n\n"
  "`dict count since:2026-11-01 before:2026-12-01 by:day fill:zero`\n"
  "You can also ask `catgpt` to find acros, count them, or plot a chart. "
  "Counts reflect entries currently in the dictionary."
)

Entry = tuple[str, str, str | None, datetime | None]
GroupKey = str | date | None


@dataclass(frozen=True)
class DictionaryQuery:
  command: str
  acro: str | None = None
  phrase: str | None = None
  owner: str | None = None
  since: date | None = None
  before: date | None = None
  group_by: str | None = None
  sort: str = "acro"
  limit: int | None = None
  fill_zero: bool = False


@dataclass(frozen=True)
class DictionaryResult:
  query: DictionaryQuery
  total: int
  entries: list[Entry] = field(default_factory=list)
  groups: list[tuple[GroupKey, int]] = field(default_factory=list)


def _parse_date(key, value):
  if value is None:
    return None
  try:
    parsed = date.fromisoformat(value)
    if parsed.isoformat() == value:
      return parsed
  except ValueError:
    pass
  raise ValueError(f"`{key}` needs a date in YYYY-MM-DD format.")


def _parse_owner(value, requester_id):
  if value.casefold() == "me":
    return str(requester_id)
  if value.casefold() == "unclaimed":
    return "unclaimed"
  mention = re.fullmatch(r"<@!?([0-9]+)>", value)
  if mention:
    return mention[1]
  if value.isascii() and value.isdecimal():
    return value
  raise ValueError("Use `owner:me`, `owner:unclaimed`, a Discord user mention, or a user ID.")


def parse_dictionary_query(source, requester_id):
  """Parse the same query text for Discord commands and CatGPT's tools."""
  if not isinstance(source, str):
    raise ValueError("Send a `find` or `count` query. See `dict help`.")
  try:
    tokens = shlex.split(source)
  except ValueError as exc:
    raise ValueError("Check the quotes in your query. See `dict help`.") from exc

  if tokens and tokens[0].casefold() == "dict":
    tokens = tokens[1:]
  if not tokens or tokens[0].casefold() not in {"find", "count"}:
    raise ValueError("Start the query with `find` or `count`. See `dict help`.")
  command = tokens[0].casefold()

  allowed = {"acro", "phrase", "owner", "since", "before", "sort", "limit"}
  if command == "count":
    allowed.update({"by", "fill"})
  options = {}
  for token in tokens[1:]:
    key, _, value = token.partition(":")
    key = key.casefold()
    value = value.strip()
    if key not in allowed or not value:
      raise ValueError(f"Use a supported `field:value` filter with `dict {command}`. See `dict help`.")
    if key in options:
      raise ValueError(f"Use `{key}` once per query.")
    options[key] = value

  since = _parse_date("since", options.get("since"))
  before = _parse_date("before", options.get("before"))
  if since is not None and before is not None and since >= before:
    raise ValueError("`before` must be later than `since`.")

  group_by = options["by"].casefold() if "by" in options else None
  if group_by is not None and group_by not in TIME_GROUPS | {"acro", "owner"}:
    raise ValueError("Group by `acro`, `owner`, `day`, `week`, or `month`.")

  fill_zero = "fill" in options
  if fill_zero:
    if options["fill"].casefold() != "zero" or group_by not in TIME_GROUPS or since is None or before is None:
      raise ValueError("Use `fill:zero` with `by:day`, `by:week`, or `by:month` and both date bounds.")
    if (before - since).days > MAX_FILL_DAYS:
      raise ValueError(f"`fill:zero` supports date ranges up to {MAX_FILL_DAYS} days.")

  default_sort = "acro" if command == "find" else "key" if group_by in TIME_GROUPS else "count"
  sort = options.get("sort", default_sort).casefold()
  if command == "find" and sort not in {"acro", "oldest", "newest"}:
    raise ValueError("Find supports `sort:acro`, `sort:oldest`, or `sort:newest`.")
  if "sort" in options and command == "count":
    if group_by is None:
      raise ValueError("`sort` requires a `by:` group for counts. For daily counts use `count by:day`.")
    if sort not in {"key", "count", "count-asc"}:
      raise ValueError("Grouped counts support `sort:key`, `sort:count`, or `sort:count-asc`.")

  limit = None
  if "limit" in options:
    if command == "count" and group_by is None:
      raise ValueError("`limit` applies to entries or grouped counts.")
    try:
      limit = int(options["limit"])
    except ValueError as exc:
      raise ValueError("`limit` needs a positive whole number.") from exc
    if limit < 1:
      raise ValueError("`limit` needs a positive whole number.")

  return DictionaryQuery(
    command=command,
    acro=options.get("acro"),
    phrase=options.get("phrase"),
    owner=_parse_owner(options["owner"], requester_id) if "owner" in options else None,
    since=since, before=before, group_by=group_by, sort=sort, limit=limit, fill_zero=fill_zero,
  )


def _time_bucket(day, group_by):
  if day is None or group_by == "day":
    return day
  if group_by == "week":
    return day - timedelta(days=day.weekday())
  return day.replace(day=1)


def _group_key(entry, local_day, group_by):
  if group_by == "acro":
    return entry[0]
  if group_by == "owner":
    return str(entry[2]) if entry[2] else None
  return _time_bucket(local_day, group_by)


def _match_wildcards(tokens, text):
  """Match the entire text, remembering where the last % can consume more characters."""
  token_index = text_index = 0
  after_percent = None
  percent_end = 0
  while text_index < len(text):
    token = tokens[token_index] if token_index < len(tokens) else None
    character = text[text_index]
    if token == "%":
      token_index += 1
      after_percent = token_index
      percent_end = text_index
    elif token is not None and (
      character.isalpha() if token == "." else character.casefold() == token[-1].casefold()
    ):
      token_index += 1
      text_index += 1
    elif after_percent is not None:
      percent_end += 1
      text_index = percent_end
      token_index = after_percent
    else:
      return False
  return all(token == "%" for token in tokens[token_index:])


def _text_matcher(pattern, *, phrase=False):
  tokens = re.findall(r"\\[.%\\]|.", pattern, flags=re.DOTALL)
  if "%" not in tokens and "." not in tokens:
    literal = "".join(token[-1] for token in tokens).casefold()
    if phrase:
      return lambda text: literal in text.casefold()
    return lambda text: literal == text.casefold()

  # A dot-only phrase pattern can match a whole word inside a longer phrase.
  match_words = phrase and "%" not in tokens

  def matches(text):
    return _match_wildcards(tokens, text) or (
      match_words and any(_match_wildcards(tokens, word) for word in re.findall(r"\w+", text))
    )

  return matches


def execute_dictionary_query(query, entries):
  """Filter and aggregate the dictionary rows supplied for the current guild."""
  match_acro = _text_matcher(query.acro) if query.acro is not None else None
  match_phrase = _text_matcher(query.phrase, phrase=True) if query.phrase is not None else None
  matches = []
  counts = Counter()
  for entry in entries:
    acro, phrase, author_id, created_at = entry
    if match_acro is not None and not match_acro(acro):
      continue
    if match_phrase is not None and not match_phrase(phrase):
      continue
    owner = str(author_id) if author_id else "unclaimed"
    if query.owner is not None and query.owner != owner:
      continue
    local_day = created_at.astimezone(DICTIONARY_TIMEZONE).date() if created_at is not None else None
    if query.since is not None and (local_day is None or local_day < query.since):
      continue
    if query.before is not None and (local_day is None or local_day >= query.before):
      continue
    matches.append(entry)
    if query.group_by is not None:
      counts[_group_key(entry, local_day, query.group_by)] += 1

  if query.command == "find":
    matches.sort(key=lambda entry: (entry[0].casefold(), entry[1].casefold()))
    if query.sort in {"newest", "oldest"}:
      direction = -1 if query.sort == "newest" else 1
      matches.sort(key=lambda entry: (entry[3] is None, direction * entry[3].timestamp() if entry[3] else 0))
    return DictionaryResult(query, len(matches), entries=matches[:query.limit])

  if query.fill_zero:
    for offset in range((query.before - query.since).days):
      day = query.since + timedelta(days=offset)
      counts.setdefault(_time_bucket(day, query.group_by), 0)

  groups = sorted(counts.items(), key=lambda item: (item[0] is None, str(item[0]).casefold()))
  if query.sort in {"count", "count-asc"}:
    groups.sort(key=lambda item: item[1], reverse=query.sort == "count")
  return DictionaryResult(query, len(matches), groups=groups[:query.limit])


def format_group_key(key, group_by):
  if key is None:
    return "Unclaimed" if group_by == "owner" else "Unknown date"
  if group_by == "month":
    return key.strftime("%Y-%m")
  if isinstance(key, date):
    return key.isoformat()
  return key
