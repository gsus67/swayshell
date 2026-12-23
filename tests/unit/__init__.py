"""Unit tests. Importing the package moves the whole run to a throwaway profile: none writes in the user's."""
from tests.unit.profile_env import isolate_run

isolate_run()
