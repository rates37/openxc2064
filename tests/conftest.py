from hypothesis import settings

# "ci" (the default): a small, fixed set of random designs, the same on every
# run. "explore": a long random search, for running by hand:
#     uv run pytest tests/test_random_designs.py --hypothesis-profile=explore
settings.register_profile("ci", max_examples=50, derandomize=True, deadline=None)
settings.register_profile("explore", max_examples=2000, deadline=None)
settings.load_profile("ci")
