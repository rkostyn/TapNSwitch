# CLAUDE.md

Requirements notes for AI coding assistants working on this repo. One section per area.

## Global

This app should be written with IPad's in mind.
  - We also want to support desktop and phones just in case.

## Admin

In development (ENV=development), the API recreates mock events for the initial admin on every start: round robin groups of 3 and 10, and Swiss tournaments of 5 (2 rounds, 2-round matches) and 25 (5 rounds, 3-round matches), both with the top 8 to the bracket. Names are random.

A user is a venue account (e.g. Baltimore, Durham), not a thrower (users != players).
  - Users are identified by UUID, so they can be renamed. Events, floors and lane links belong to the user id.
  - Each user owns a floor (its events, lanes, and lane TV links) and its own Checkfront credentials, which may be absent.
  - Events are locked to their user: no other user can see or change them, their matches, rounds or throws. Only lane TVs and tournament boards are public.
  - Each user creates and removes its own arenas and lanes under Settings in the app, and sets its lane TV timeout there.
  - Each user sets its own Checkfront credentials under Settings in the app (an admin can also set them in the admin panel).
  - The admin panel can set a user's password, venue name, admin access, disabled state, Checkfront credentials, sign them out everywhere, and list/copy/regenerate their lane TV links.

When a user puts in the wrong password and the API returns a 401, notify them of the password being wrong.
When a user is successfully logged in, remove the login and register buttons and replace it with the users name.
When a user logs in their token is valid for a week.  
If a users token is older than 12 hours, refresh the token without prompting the user.
When a user is logged in, show the events button, allowing them to create events.
  - On the left of the username, and you show the client ID?
Any event, throw, match, game is only stored in mongodb for a year.  

## Events

As a user I want a TV scoreboard that shows only the match (names on the correct sides, throws, and rounds) with no Lanes / Events / bookings chrome.
  - Staff can still AirPlay the iPad, so Lanes, Events, and bookings stay behind Menu.
  - The booking search and Sync only show in Menu for a venue with Checkfront set up.
  - A lane TV is a deep link locked to one lane by the lane's UUID (`/#/tv/{lane uuid}`); it waits for the API to push the lane's state.
  - TV mode has its own style, legible from 10-15 ft: the score only, no scoring buttons.
  - Both the TV and the scoring screen show the next match on that lane.
  - When a group is put on one or more colors, its matches are dealt onto those lanes, so each lane has a fixed queue.
  - With nothing being thrown, the TV shows "Waiting for match"; it goes back to that after the user's TV timeout (default an hour) without a score.
  - The scoring iPad publishes to the lane its match was dealt onto; there is no lane picker on the scoreboard.
As a user I want the ability to add player to an event. 
As a user I want to put a new event on one or more lanes (colors) while creating it; colors already in use show who has them.
The new event form has Advanced options:
  - Out of reach (off by default): a round ends early when the trailing thrower can no longer catch up.
  - Tie breaker (on by default): a match level on rounds goes to big axe. Off: the higher total score wins; level totals are a tie (a bracket match still goes to big axe).
  - Play all rounds (on by default): off, a match ends once someone has won most rounds.
  - Quarterfinal & final rounds: rounds per match for the quarterfinals, semifinals and final, if different.
  - Rounds per match, and (tournaments) Swiss rounds.
As a user I want to mark throwers as “late”, delaying the games until later.
As a user I want to edit a thrower from an “Edit” button, even mid-event:
  - Change their name, mark them late, have them leave early, or remove them completely
  - Every thrower has a UUID; matches, throws and standings use it, never the name
  - Leaving early keeps their scores in the standings; removing takes them out of the standings
  - Either way opponents keep their scores, unthrown group matches become solo matches, and bracket opponents advance
As a user I want to Automatically building a swiss/round robin bracket for the throwers in that group:
  - Default style is round robin (everyone plays everyone once)
  - Staff can switch a group to Swiss if they want fewer matches per thrower
  - Swiss is paired one round at a time; every thrower plays once per round:
    - Round 1 is random.
    - Each later round pairs throwers with the same match record (winners against winners, 2-0 against 2-0); an odd one out meets the closest record. Avoid rematches unless nothing else works.
    - With an odd number of throwers, one gets a bye (a solo match against the ghost, which counts as a win): the lowest record that hasn't had one.
    - The next round is only paired when a coach presses "Pair Round N". It takes the place of Generate Scores until the last round; if the current round still has unfinished matches, ask first.
  - Ability to control how many rounds and how many matches for the group
  - Default should be 2 matches of 2 rounds per thrower (for Swiss: 2 Swiss rounds)
  - When a match is completed, move it to the bottom of the list, making it easier to know who is up next.
  - If player is late, shuffle their matches to the bottom but before the completed matches.
  - Ability to go back to previously played matches and rounds within those matches to adjust scoring
  - Users have a manual button to generate final swiss scores to allow the coach to go back and edit, if needed
  - Following the end of the swiss round, a screen should show all throwers with their scores, ranked by:
    - First, match wins (2-0 above 1-1; a bye is a win, a level match half)
    - Then the number of rounds won
    - Then the highest single round
    - Then total axe points
    - Lastly, strength of bracket (the opponents' match wins added up)
  - A manual button to generate the single elimination tournament bracket
  - When creating a tournament, choose how many of the top of the Swiss standings advance to the bracket (blank: everyone); it can be changed when the bracket starts.
  - Bracket seeding is opposite: 1st v last, 2nd v second-to-last, middle v middle. Byes go to the top seeds when the field isn't a power of two.
  - Ability to edit the number of rounds in the tournament matches at the start…I’d recommend immediately after clicking to start the bracket. The default should be 3 rounds per match.
  - Ability to modify the number of rounds from 3 to 1…this will help if the coach is running low on time during the tournament. 
When the swiss stage is generated, collapse the player section.
Show a visual bracket after a swiss style tournament of the tournament…coaches will select matches from that visual bracket
  - This introduce a new tab, defaulting to the bracket. This gives users the ability to go back if needed.
  - If the bracket doesn't fill completely, because there isn't a perfect amount of players, the ones with the best standings get "by" matches, winning their first round.
If a match selected is already selected by a different coach/ipad, a notice should be provided with the option to override and take that match over
  - A match is locked by client_id not user in this case.
    - Any match in progress is assumed to be locked.  There is no need to tell what client_id has the lock. 
    - It is helpful to know if the device you are on has the lock.  ( I just don't need to know the UUID ).
If a user is playing an event match, when the match is complete show the events page instead of a new match.
The event name in the header links back to the event. A refresh returns to the event or match that was on screen.
While scoring an event match, the header shows the event name and the lane. The status line under the scores shows who is up next on the lane in place of "Match in Progress" / "Waiting for …"; those stay for casual games or when nothing is queued.
Each user can change their own password under Settings (current password required); other devices are signed out.
Finished matches show in green; opening one asks before editing it. A Swiss event lists only the round in play (earlier rounds are folded away).
The bracket shows each match's lane, "Completed" for finished matches, the last 5 characters of a locking device's id, and "Final Match" for the last column.
When an iPad picks its next match, favor the matches on its lane (the lane it last scored on).
  - Matches on other lanes of the event stay one tap away under "More matches".
As a user, I have a button to close an event. 
As a user, by default I don't see closed events.

Baltimore floor (keep this simple):
  - 6 colored arenas: red, green, blue, yellow, white, black
  - Each arena has 2 lanes, so 12 lanes and two people can throw at the same time
  - Checkfront bookings become groups. Staff put a group on one or more colors
  - Group size hints how many arenas they need: 1–6 → 1, 7–10 → 2, 11–20 → 3
  - If Checkfront's item name mentions a color, that color is suggested
  - Closing an event frees its colors so the next group can use them
  - The Events list shows about 5 events, then scrolls.
  - The Lanes waiting list is searchable and scrolls after 5 groups; the selected group stays in it until another is picked. Arena cards keep one size.
  - A group on a color shows as a card inside that color, with a link to open the event.
  - Tapping a color shows its lane TV links; with a group on it, also Open Event and Remove from the color; with none (and no group selected), "No events scheduled".

For tournament events the default match style is Swiss (see Tournament below).

## Game

As a user, if I select a round, I can update the scores even if the match is finished.


A game of axes is considered a draw if there are equal rounds taken between players.  Ties do no count for either player.
If a game is tied, then there is a tie breaker. 
A tie breaker is a single throw for each side. If both sides get a bull, they can go for clutch.
In a tie breaker, if three clutches in a row are missed players must go back down to hit bulls.  If they both hit their bulls they can go up for clutch again.
In a tie breaker, this can use the same buttons.  It should also prevent the match from being finished.

## Tournament

A tournament is a type of event, chosen when the event is created (and changeable until matches are generated). It runs in the same app as everyday play.

Keep standard events as-is for everyday / Checkfront group play.
Tournament events are for tournament days.

As a coach I want to load a tournament bracket from AxeScores.
As a coach I want to load a tournament bracket from an Urban bracket.
As a coach I want Swiss generation to deal matches onto that group's lanes.
  - Default match style is Swiss (optional round robin)
  - Occupied colors expand to 2 lanes each (Red · Lane 1 / Red · Lane 2)
  - Generated matches rotate across those lanes
As a coach I want to assign players from that bracket onto Baltimore lanes.
  - 6 colored arenas: red, green, blue, yellow, white, black
  - Each arena has 2 lanes, so two people can throw at the same time
As a coach I want to score those tournament matches on the assigned lanes.
As a coach I want the floor view to show which bracket match is on which color.

## Agent skills

### Issue tracker

Issues are tracked in GitHub Issues on rkostyn/TapNSwitch via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default five-role vocabulary (needs-triage, needs-info, ready-for-agent, ready-for-human, wontfix). See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.
As a coach I want a deep link per tournament showing who is on deck on each lane, plus standings (`/#/board/{event id}`).
  - Anyone can open the board link (e.g. on their phone); it is the event id and needs no sign in.
  - Once the bracket is generated, it replaces the standings on the board.
  - Bracket matches are dealt onto the event's lanes like the swiss stage.
