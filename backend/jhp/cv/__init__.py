"""CV pipeline (WP5): fact base, slots on the user's own .tex, fact gate, deterministic renderer, render spool client.

The model never writes LaTeX: it returns a TailoredCV payload (slot ids, fact ids, plain wording); the renderer
escapes that wording and substitutes it into the user's own file. See jhp.cv.builder for the whole flow.
"""
