# Admins can Reopen a settled Bracket Match

Once a Bracket Match's winner has gone through to the next Bracket Round, the app refuses to Reopen it, so a stray edit can't unpick a Bracket in play. But Staff working fast sometimes finish a Match with the wrong winner and only notice once the next Match has started. We decided that an Admin, and only an Admin, can Reopen it from the admin panel. That takes the winner out of the next Match and deletes that Match's scores, and does the same for each later Match that depended on it, after listing what will be lost.

## Considered Options

- **Let Staff do it in the app**: faster on the day, but it puts deleting other Matches' scores one tap away on every Client.
- **Swap the winner and keep the later scores**: nothing is deleted, but the later Match would credit one Player with Throws another Player made.
- **Keep editing raw fields in the admin panel**: the old workaround. It reopened the Match but left the wrong winner in the next one.
