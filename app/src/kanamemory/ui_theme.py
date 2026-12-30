"""Shared presentation colours; no application or learner state."""

GREEN = "#185C50"
INK = "#1E3430"
MUTED = "#58716A"
PAPER = "#F3F6F2"
WHITE = "#FFFFFF"
ENTRY_BACKGROUNDS = ("#E8F0EC", "#EDF0F5", "#F4F0E6")
# A neutral button's background, and the light tint of GREEN behind the selected one of a row of choices.
NEUTRAL = "#E4EEE8"
SELECTED_TINT = "#C6DCD4"

# Recall ratings are choices, not verdicts.
RATING_COLORS = dict.fromkeys(("again", "hard", "good", "easy"), INK)
