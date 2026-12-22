"""First-run wizard and onboarding backend (WP8).

Owns: the wizard state machine (resumable, stored in settings.wizard), the privacy acknowledgement,
the profile row, job-type templates and the schedule gate. Everything that talks to the outside world
(AI key test, Apollo test, propose_template) is queued as a task for the worker: the api has no egress.
Other packages' tables are reached only through the ports in jhp.onboarding.ports.
"""
