from django.dispatch import Signal

# Sent after the transaction that changed a dial commits.
# Arguments: key, old_value, new_value (Python values), environment, user, source, reason. Sender: the DialGroup.
dial_changed = Signal()
