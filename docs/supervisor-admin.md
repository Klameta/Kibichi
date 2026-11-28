# Supervisor and admin views

The supervisor overview is restricted to supervisor and admin access tokens. It
reports hourly low-trust counts and rates for the selected window (24 hours by
default), groups same-category signals within 2 km and 30 minutes when locations
are available, and lists possible repeated scripts using normalized token and
three-word phrase overlap. A repeated-script result is a review candidate only;
text similarity is not evidence of coordination or deception. Correlation is
computed from the latest 500 signals, while the hourly rate uses all signals in
the requested time window. The supervisor view indicates when the correlation
sample has been capped.

The admin view is restricted to admin tokens. Changes to weights, scoring
thresholds, or retention periods are stored as a new immutable scoring
configuration version with `pending_approval` status. A different admin must
approve it; approval supersedes the prior active version and makes the new
version available to scoring. Submission and activation are both added to the
append-only audit chain. The page shows the proposed weight diff, the latest
recorded evaluation metrics, and each historical configuration snapshot.

Evaluation metrics are read from `config_versions.evaluation_metrics`. If no
evaluation run has recorded metrics yet, the page explicitly reports that none
are available instead of presenting estimated values as model performance.
Retention periods are versioned with the scoring configuration as policy
settings.
