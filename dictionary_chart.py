from io import BytesIO
from threading import Lock

from dictionary_query import TIME_GROUPS, format_group_key


_PLOT_LOCK = Lock()
CHART_STYLES = {"auto", "line", "bar", "pie"}
GROUP_TITLES = {
  "acro": "Acronym", "owner": "Owner", "day": "Day", "week": "Week", "month": "Month",
}


def render_dictionary_chart(result, style="auto", owner_names=None):
  """Render the backend's count results as a PNG using the headless Agg canvas."""
  from matplotlib.backends.backend_agg import FigureCanvasAgg
  from matplotlib.dates import AutoDateLocator, ConciseDateFormatter
  from matplotlib.figure import Figure
  from matplotlib.ticker import MaxNLocator

  group_by = result.query.group_by
  if result.query.command != "count":
    raise ValueError("Charts take a `count` query, optionally with `by:`. See `dict help`.")
  if not isinstance(style, str) or style not in CHART_STYLES:
    raise ValueError("Choose an available chart style — auto, line, bar, or pie.")

  is_temporal = group_by in TIME_GROUPS
  groups = result.groups if group_by else [("Matching entries", result.total)]
  if style == "auto":
    style = "line" if is_temporal else "bar"
  # An unknown date can be a category in a pie chart, but cannot be placed on a time axis.
  time_axis = is_temporal and style != "pie"
  omitted = 0
  if time_axis:
    omitted = sum(count for key, count in groups if key is None)
    groups = sorted((key, count) for key, count in groups if key is not None)
  if not groups or (style == "pie" and not any(count for _, count in groups)):
    raise ValueError("This query has no data to plot. Try a wider date range or fewer filters.")
  max_categories = 12 if style == "pie" else 40
  if not time_axis and len(groups) > max_categories:
    raise ValueError(f"This chart has {len(groups)} groups. Use `limit:{max_categories}` or a narrower filter.")

  keys, counts = zip(*groups)
  labels = [
    (owner_names or {}).get(key, f"User {key}") if group_by == "owner" and key is not None
    else format_group_key(key, group_by)
    for key in keys
  ]
  labels = [label if len(label) <= 40 else label[:39] + "…" for label in labels]
  color = "#087e8b"

  # Matplotlib shares caches across figures. Serialize drawing while keeping it off Discord's event loop.
  with _PLOT_LOCK:
    height = max(4, 1.6 + 0.31 * len(groups)) if style == "bar" and not time_axis else 4.8
    figure = Figure(figsize=(9, height), layout="constrained")
    FigureCanvasAgg(figure)
    axes = figure.subplots()
    positions = range(len(keys))

    if style == "pie":
      axes.pie(counts, labels=labels, autopct="%1.0f%%", textprops={"parse_math": False})
    elif time_axis:
      if style == "bar":
        axes.bar(keys, counts, width={"day": 0.8, "week": 5, "month": 22}[group_by], color=color)
      else:
        axes.plot(keys, counts, color=color, marker="o" if len(keys) < 90 else None)
      if len(keys) <= 8:
        axes.set_xticks(keys, labels)
      else:
        locator = AutoDateLocator(minticks=3, maxticks=9)
        axes.xaxis.set_major_locator(locator)
        axes.xaxis.set_major_formatter(ConciseDateFormatter(locator))
      axes.set(xlabel=f"{GROUP_TITLES[group_by]} (Vancouver time)", ylabel="Entries", ylim=(0, None))
      axes.yaxis.set_major_locator(MaxNLocator(integer=True))
    elif style == "bar":
      axes.barh(positions, counts, color=color)
      axes.set_yticks(positions, labels, parse_math=False)
      axes.invert_yaxis()
      axes.set(xlabel="Entries", xlim=(0, None))
      axes.xaxis.set_major_locator(MaxNLocator(integer=True))
    else:
      axes.plot(positions, counts, color=color, marker="o")
      axes.set_xticks(positions, labels, rotation=45, ha="right", parse_math=False)
      axes.set(ylabel="Entries", ylim=(0, None))
      axes.yaxis.set_major_locator(MaxNLocator(integer=True))

    title = "Matching dictionary entries"
    if group_by:
      title += f" by {GROUP_TITLES[group_by].lower()}"
    axes.set_title(title, loc="left", weight="bold", pad=14)
    if style != "pie":
      axes.spines[["top", "right"]].set_visible(False)
      axes.set_axisbelow(True)
      axes.grid(axis="x" if style == "bar" and not time_axis else "y", color="#e4eaec")
    if omitted:
      figure.supxlabel(f"{omitted} matching entries with unknown dates could not be plotted", fontsize=9)
    output = BytesIO()
    figure.savefig(output, format="png", dpi=140, facecolor="white")
    output.seek(0)
    return output
