# Tie Breaker attempts are not Rounds

Each Tie Breaker attempt used to be stored as an extra one-Throw Round after the Match's regular Rounds. As a result, standings counted it as a Round won, reloading a Match dropped it, and the API couldn't tell bull phase from clutch phase (#67, #78). We now store the Tie Breaker on the Match as an ordered list of Tie Breaker attempts, each with its phase and the two Players' Throws, so "Round" only ever means a regular Round.

## Considered Options

- **Keep attempts as Rounds with a `kind` flag**: a smaller migration, but every consumer of Rounds (standings, winner, restore, validation, Lane TV) has to remember to check the flag. Forgetting to check is how the original bugs happened.
