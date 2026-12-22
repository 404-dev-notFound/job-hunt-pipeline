"""AI provider layer (WP4): router, budget guard, adapters, prompt library.

Keep this module import-free: jhp.api reaches jhp.llm.usage through the usage router,
and the egress check forbids HTTP/SDK imports anywhere in that import closure.
"""
