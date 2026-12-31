from django.dispatch import Signal

# Sent when a queryset has written several rows at once, which Django doesn't report. `sender` is the model, and
# `using` the database.
rows_written = Signal()
