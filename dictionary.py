import re
from bson import ObjectId
from db import acronym_collection, upsert_contributor


def find_acronyms_in_message(guild_id, message_content):
  """Scan message_content for any known acronyms stored for this guild.
  Returns a dict of {acronym: [phrase, ...]} for each match found.
  A 0-based index suffix like `GF[1]` narrows the result to that single phrase;
  negative indices count from the end like Python lists; an out-of-range index maps the acronym to None."""
  guild_id = str(guild_id)
  results = list(acronym_collection.find(
    {'guild_id': guild_id},
    {'_id': 0, 'acronym': 1, 'phrase': 1}
  ))

  acronym_map = {}
  for doc in results:
    acro = doc['acronym']
    phrase = doc['phrase']
    if acro not in acronym_map:
      acronym_map[acro] = []
    acronym_map[acro].append(phrase)

  found = {}
  upper_content = message_content.upper()
  for acro, phrases in acronym_map.items():
    if not acro:
      continue
    pattern = r'\b' + re.escape(acro) + r'\b(?:\[(-?\d+)\])?'
    matches = list(re.finditer(pattern, upper_content))
    if not matches:
      continue
    found[acro] = phrases
    indexed = next((m for m in matches if m.group(1) is not None), None)
    if indexed is not None:
      index = int(indexed.group(1))
      found[acro] = [phrases[index]] if -len(phrases) <= index < len(phrases) else None

  return found


def lookup_acronym(guild_id, acronym_str):
  """Find all phrases stored under the given acronym for this guild."""
  guild_id = str(guild_id)
  normalized = acronym_str.strip().upper()
  if not normalized:
    raise ValueError("Acronym cannot be empty.")

  results = list(acronym_collection.find(
    {'guild_id': guild_id, 'acronym': normalized},
    {'_id': 0, 'phrase': 1}
  ))

  return [doc['phrase'] for doc in results]


def blame_acronym(guild_id, acronym_str):
  """Find the owner of each phrase stored under the given acronym."""
  guild_id = str(guild_id)
  normalized = acronym_str.strip().upper()
  if not normalized:
    raise ValueError("Acronym cannot be empty.")

  results = list(acronym_collection.find(
    {'guild_id': guild_id, 'acronym': normalized},
    {'_id': 0, 'phrase': 1, 'author_id': 1}
  ))

  return [(doc['phrase'], doc.get('author_id')) for doc in results]


def resolve_blame_target(guild_id, query, allow_phrase_fallback=True):
  """Resolve a user-given acronym code or phrase to its acronym code and (phrase, author_id) entries.
  Tries an exact acronym code match first, then falls back to a phrase substring search
  unless allow_phrase_fallback is False."""
  guild_id = str(guild_id)
  normalized = query.strip()
  if not normalized:
    return None, []

  upper_query = normalized.upper()
  entries = blame_acronym(guild_id, upper_query)
  if entries:
    return upper_query, entries

  if not allow_phrase_fallback:
    return None, []

  lower_query = normalized.lower()
  phrase_match = next(
    (acro for acro, phrase, _ in list_all_acronyms(guild_id) if lower_query in phrase.lower()),
    None
  )
  if phrase_match is None:
    return None, []

  return phrase_match, blame_acronym(guild_id, phrase_match)


def claim_acronym(guild_id, acronym_str, user_id, phrase=None, display_name=None):
  """Claim authorship of an acronym if it is currently unclaimed."""
  guild_id = str(guild_id)
  normalized = acronym_str.strip().upper()
  if not normalized:
    raise ValueError("Acronym cannot be empty.")

  query = {'guild_id': guild_id, 'acronym': normalized}
  if phrase is not None:
    query['phrase'] = phrase.lower().strip()

  doc = acronym_collection.find_one(query)
  if doc is None:
    raise ValueError(f"No acronym **{normalized}** found for this server.")

  existing_author = doc.get('author_id')
  if existing_author is not None:
    if existing_author == user_id:
      raise ValueError(f"You already own **{normalized}**.")
    raise ValueError(f"**{normalized}** is already claimed by <@{existing_author}>.")

  acronym_collection.update_one(
    {'_id': doc['_id']},
    {'$set': {'author_id': user_id}}
  )
  upsert_contributor(guild_id, user_id, display_name)


def unclaim_acronym(guild_id, acronym_str, user_id, phrase=None):
  """Remove authorship from an acronym if the requester is the current owner."""
  guild_id = str(guild_id)
  normalized = acronym_str.strip().upper()
  if not normalized:
    raise ValueError("Acronym cannot be empty.")

  query = {'guild_id': guild_id, 'acronym': normalized}
  if phrase is not None:
    query['phrase'] = phrase.lower().strip()

  doc = acronym_collection.find_one(query)
  if doc is None:
    raise ValueError(f"No acronym **{normalized}** found for this server.")

  existing_author = doc.get('author_id')
  if existing_author is None:
    raise ValueError(f"**{normalized}** is not claimed by anyone.")
  if existing_author != user_id:
    raise ValueError(f"You don't own **{normalized}**. Only <@{existing_author}> can unclaim it.")

  acronym_collection.update_one(
    {'_id': doc['_id']},
    {'$unset': {'author_id': ''}}
  )


def _list_acronym_docs(guild_id, *, include_id=False):
  guild_id = str(guild_id)
  results = list(acronym_collection.find(
    {'guild_id': guild_id},
    {'_id': int(include_id), 'acronym': 1, 'phrase': 1, 'author_id': 1}
  ))
  results.sort(key=lambda doc: doc.get('acronym', ''))
  return results


def list_all_acronyms(guild_id):
  """Return all (acronym, phrase, author_id) tuples stored for this guild, sorted by acronym."""
  return [(doc['acronym'], doc['phrase'], doc.get('author_id')) for doc in _list_acronym_docs(guild_id)]


def list_dictionary_entries(guild_id):
  """Return dictionary entries with the UTC creation time recorded in their ObjectId."""
  entries = []
  for doc in _list_acronym_docs(guild_id, include_id=True):
    object_id = doc['_id']
    created_at = object_id.generation_time if isinstance(object_id, ObjectId) else None
    entries.append((doc['acronym'], doc['phrase'], doc.get('author_id'), created_at))
  return entries
