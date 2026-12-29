# Requirements

Product requirements, one section per area. Terms follow `GLOSSARY.md`.

## Global

This app should be written with IPad's in mind.
  - We also want to support desktop and phones just in case.
  - The admin panel is the exception: it is for a web browser on a PC or laptop only, and shows its information densely.
  - Every popup closes from a ✕ in its top-right corner (or its own Cancel / Done / Back). Tapping outside a popup doesn't close it, so a stray tap can't lose what's been entered.

## Admin

In development (`ENV` is `development` or unset; the stock deploy sets `production`), the API recreates mock events for the initial admin on every start. On IATF: Round Robin events of 3 and 10 Players, and Swiss tournaments of 5 (2 Swiss Rounds, 2-round matches) and 25 (5 Swiss Rounds, 3-round matches), both with the top 8 to the Bracket. On Urban: a Round Robin event of 4 Players ("Mock Urban Party") and a Swiss tournament of 7 (3 Swiss Rounds, 2-round matches, a Ghost Match each Swiss Round, top 4 to the Bracket: "Mock Urban Cup"). Names are random.

In production, the API refuses to start while the initial Admin password, the Mongo or Redis password or the secrets key is empty or an example value, or while no web origin is allowed to call it. Only the configured origins (the app's own by default) can call it from a browser. `/metrics` is off unless a metrics token is set, and then requires it.

A User is an account that signs in, not a Player (users != players).
  - A Venue is a User on a paid plan (e.g. Baltimore, Durham). Only Venues and Admins get a Floor (Arenas, Lanes and Lane TV links) and a booking system. (Paid plans are not built yet; today every User gets a Floor.)
  - Users are identified by UUID, so they can be renamed. Events, Floors and Lane TV links belong to the user id.
  - Booking system credentials may be absent. Checkfront, TripWorks, or another system the Venue names.
  - Events are locked to their User: no other User can see or change them, their matches, rounds or throws, except an Admin in the admin panel. Only Lane TVs and Boards are public.
  - Each Venue creates and removes its own Arenas and Lanes under Settings in the app, and sets its Lane TV timeout there.
  - Each Venue sets its own booking system credentials under Settings in the app (an admin can also set them in the admin panel).
    - The API key and secret are encrypted at rest and write-only: Settings and the admin panel only show whether each is set. Leaving one blank keeps it; changing the system or the API URL removes both, so they are never sent to a URL they weren't entered for.
    - A save through the API changes only the fields it sends: a missing API URL, key, secret or Player field keys keeps its stored value. Changing the system keeps none of them.
    - When a stored credential can't be decrypted any more, Settings and the admin panel say which one to put right: enter the API key or secret again, or create a new Checkfront webhook key.
    - Every booking system's API URL must be https on a public address, on any domain. It is checked on save, on Test Connection and on every Sync request.
  - Each User sets a default Ruleset (IATF or Urban) in the Scoring section of Settings. It is stored on the server, so every Client signed in to that User shares it; IATF when unset. The new event form, a new Casual Match's Match Settings and Events created from Bookings start on it. Changing it never changes an existing Event or Match.
  - The admin panel can set a User's password, venue name, admin access, disabled state, booking system credentials, sign them out everywhere, and list/copy/regenerate their Lane TV links.
  - Revoking a User's admin access, disabling or deleting them, or signing them out everywhere ends their app and admin panel sessions on their next request.
  - Changes in the admin panel, signing in included, are refused unless they come from the admin panel's own address, so another website can't act as a signed-in Admin.
  - Deleting a User removes everything they own: their Events with those Events' Matches, Rounds, Throws and Tie Breaker attempts, their Casual Matches, their Floor and their Lane TV links. An Admin can't delete their own User.
  - People join through an Invite: an Admin creates one in the admin panel and sends its link, which opens a screen in the app to create a User. An Invite works once, expires after 7 days, and stops working if the Admin who created it loses admin access, is disabled, or no longer exists. The link is shown only when it is created. An Invite that no longer works, or is unknown, is refused, with a message to ask for a new one; a failed try, such as a taken username, doesn't use it up.
  - One User can be signed in on many Clients (iPads, phones, computers) at once; each Client has its own client_id.

New admin panel (agreed December 2026, not built yet). It is server-rendered by the API, and is for managing Users first and rescuing Events second.
  - An Admin can search and list Users, and make a User a Venue or stop them being one. Venue and Admin are independent; either one gives a Floor, Lane TVs and a booking system.
  - A User who is no longer a Venue or an Admin has their Floor, Lane TV links and booking system credentials hidden and kept, so switching back restores them. Meanwhile their Lane TVs and Sync stop, and an Event in play carries on without Lanes. If they have an Event on the Floor, the panel warns first.
  - An Admin can search every User's Events and open one down to its Matches, Rounds and Throws, read-only. Scores are only corrected in the app. The panel has no raw field editing and creates no Events, Matches, Rounds or Throws.
  - To rescue an Event, an Admin can:
    - Reopen, close or delete an Event. A reopened Event goes back on the Arenas it was on, and its unfinished Matches back into their Lane Queues. If one of those Arenas is in use, the Admin picks a free Arena or leaves the Event off the Floor; the Event using it is never moved.
    - Reopen or delete a Match, or release its Lock. A reopened Match keeps its scores and is left without a Lock, so Staff can open it on any Client.
    - Undo a Player's Left Early or Removed. Their Ghost Matches not yet thrown become ordinary Matches again.
  - An Admin can Reopen a Bracket Match even after its winner has gone through. The winner is taken out of the next Bracket Match and that Match's scores are deleted, and so on for each later Match that depended on it. The panel lists what will be lost and asks first.
  - Each rescue action is logged with who did it, when and to what, shown on the Event and its User, and kept for a year.

When a user puts in the wrong password and the API returns a 401, notify them of the password being wrong.
Signing in is limited to 10 attempts a minute per IP address, in the app and in the admin panel each, and to 10 a minute per username across both. An unknown username is limited the same way, so the limit doesn't show which usernames exist. Behind a proxy, the address is the client's own only when the deploy lists that proxy as trusted; otherwise forwarding headers are ignored.
When a user is successfully logged in, remove the login and register buttons and replace it with the users name.
When a user logs in their token is valid for a week.  
If a users token is older than 12 hours, refresh the token without prompting the user.
A refresh replaces that Client's token: the old one stops working 60 seconds later, so a lost reply doesn't sign the Client out. Other Clients keep their own tokens.
When a user is logged in, show the events button, allowing them to create events.
  - On the left of the username, and you show the client ID?
Any event, throw, match is only stored in mongodb for a year.  

## Events

As a user I want a Lane TV that shows only the match (names on the correct sides, throws, and rounds) with no Lanes / Events / bookings chrome.
  - Staff can still AirPlay the iPad, so Lanes, Events, and bookings stay behind Menu.
  - The booking search and Sync only show in Menu for a Venue with a booking system set up.
  - A Lane TV is a deep link locked to one Lane by the Lane's UUID (`/#/tv/{lane uuid}`); it waits for the API to push the Lane's state.
  - Editing the Floor leaves the links and TVs of the Lanes it keeps untouched; a Lane TV only shows "link was replaced" when its link is regenerated or its Lane removed, not after a momentary failed lookup.
  - A User with no Venue name set gets no name on their Lane TVs; the name they sign in with is never shown on a public screen.
  - The Lane TV has its own style, legible from 10-15 ft: the score only, no scoring buttons.
  - Both the Lane TV and the scoring screen show what is On Deck on that Lane.
  - When an Event is put on one or more Arenas, its matches are dealt onto those Arenas' Lanes, so each Lane has a fixed Lane Queue.
    - Matches already dealt keep their Lane. New ones (the next Swiss Round, late entrants, the Bracket) each go to the shortest Lane Queue, counting a Match being thrown. Only changing the Event's Arenas deals them all again.
  - With nothing being thrown, the Lane TV shows "Waiting for match"; it goes back to that after the Venue's Lane TV timeout (default an hour) without a score.
  - The scoring Client publishes to the Lane its match was dealt onto; there is no lane picker on the scoreboard.
As a user I want the ability to add Players to an event. 
As a user I want to put a new event on one or more Arenas while creating it; Arenas already in use show who has them.
The new event form has Advanced options:
  - Ruleset (IATF or Urban; starts on the User's default Ruleset from Settings): how every Match in the Event is scored. It is locked once the Event is created; no route changes it, and a wrong Ruleset is fixed by recreating the Event. Changing the Event Type keeps it.
    - Every Match in an Event, Pool Play (Round Robin and Swiss), Ghost Matches and Bracket Matches included, is scored on the Event's Ruleset; the server sets it, whatever the Client sends.
    - The Event detail shows an "Urban" tag when the Event isn't IATF.
    - With an Event active, Match Settings shows the Event's Ruleset, greyed out.
  - Out of reach (off by default): a round ends early when the trailing Player can no longer catch up.
  - Tie breaker (on by default): a match level on rounds goes to a Tie Breaker. Off: the higher total score wins; level totals are a tie (a Bracket match still goes to a Tie Breaker).
  - Play all rounds (on by default): off, a match ends once someone has won most rounds.
  - Quarterfinal & final rounds: rounds per match for the quarterfinals, semifinals and final, if different.
  - Rounds per match, and (tournaments) Swiss Rounds.
As a user I want to mark Players as "Late", delaying their matches until later.
As a user I want to edit a Player from an "Edit" button, even mid-event:
  - Change their name, mark them Late, have them leave early (Left Early), or remove them completely (Removed)
  - Every Player has a UUID; matches, throws and standings use it, never the name
  - Left Early keeps their scores in the standings; Removed takes them out of the standings
  - Either way opponents keep their scores, unthrown Pool Play matches become Ghost Matches, and Bracket opponents advance
  - A Pool Play Match already partly thrown stays as it is: Staff enter scores for the Player who left so it can be finished
  - Adding the name of a Removed Player asks whether to bring them back with their scores or add a new Player. If several Removed Players share the name, each is listed with their scores to pick from.
  - In a Tournament with Swiss Pool Play, the Players are locked from the first Throw of Swiss Round 1 until Staff press Generate Scores.
    - While locked, nobody can be added (by hand or from a Booking), leave early, be removed or be brought back. Renaming and Late still work.
    - A Player who goes home stays in the pairings, and Staff enter their scores.
    - After Generate Scores, Left Early and Removed work again, so a Player who has gone can be taken out before the Bracket is seeded, or brought back. Adding someone new stays closed.
    - Editing a score after Generate Scores doesn't lock the Players again. Pairing another Swiss Round does, until Generate Scores is pressed again.
    - A first Throw entered by mistake doesn't lock them for good: deleting it, while it is the only one, unlocks them.
    - Standard Events and Round Robin Tournaments are never locked.
As a user I want Pool Play built automatically for the Event's Players:
  - Default Format is Round Robin (everyone plays everyone once)
  - Staff can switch an Event to Swiss if they want fewer matches per Player
  - Swiss is paired one Swiss Round at a time; every Player throws once per Swiss Round:
    - Swiss Round 1 is random.
    - Each later Swiss Round pairs Players with the same match record (winners against winners, 2-0 against 2-0); an odd one out meets the closest record. Avoid rematches unless nothing else works.
    - With an odd number of Players, one throws a Ghost Match (scored like any other match; the Ghost scores 0): the lowest record that hasn't had one.
      - Any Ghost Match counts as having had one, including one that replaced a Match against a Player who left.
    - Someone added to a Standard Event mid-Swiss plays from the current Swiss Round on, with no catch-up Matches.
    - The next Swiss Round is only paired when Staff press "Pair Swiss Round N". It takes the place of Generate Scores until the last Swiss Round; if the current Swiss Round still has unfinished matches, ask first.
  - Ability to control how many Swiss Rounds and how many matches for the Event
  - Default should be 2 matches of 3 rounds per Player (for Swiss: 2 Swiss Rounds), for every new Event, including one made from a Booking. An Event stored without a number of Rounds keeps 2.
  - When a match is completed, move it to the bottom of the list, making it easier to know who is On Deck.
  - If a Player is Late, shuffle their matches to the bottom but before the completed matches.
    - Their matches go to the back of their own Lane Queue; they don't move to another Lane.
  - Ability to go back to previously played matches and rounds within those matches to adjust scoring
  - Users have a manual button to generate final Pool Play scores to allow Staff to go back and edit, if needed
    - Standings are always worked out live from the Matches and Throws. Generate Scores marks Pool Play as done; the standings on Event Detail and on the Board, and the Bracket's seeds, follow any score edited after it.
    - Generating the scores or the Bracket while Pool Play Matches are unfinished, in either Format, asks first and says how many are left.
  - Following the end of Pool Play, a screen should show all Players with their scores, ranked in the Event's Ruleset order (Round Robin and Swiss alike). Tie Breaker attempts count toward none of these. The standings screen and the Board show the columns of that order.
    - IATF:
      - First, match wins (2-0 above 1-1; a level match counts half; a Ghost Match counts like any other match)
      - Then the number of rounds won
      - Then the highest single round
      - Then total axe points
      - Lastly, Strength of Schedule (the opponents' match wins added up)
    - Urban (Urban Axes' published order):
      - First, match wins (as for IATF)
      - Then the number of rounds won
      - Then Opponents' Rounds Won (the rounds won by the Player's Pool Play opponents, added up), more is better
      - Lastly, rounds lost, fewer is better (a level round is neither won nor lost)
    - For Strength of Schedule and Opponents' Rounds Won, an opponent counts once for each finished Match against them, so a rematch counts twice and a Match not finished doesn't count. A Removed opponent still counts with what they had earned.
    - Then by name, so the order is always stable
  - The Bracket is seeded in the same order.
  - A manual button to generate the single elimination Bracket
  - When creating a tournament, choose how many of the top of the Pool Play standings advance to the Bracket (blank: everyone); it can be changed when the Bracket starts.
  - Bracket seeding is opposite: 1st v last, 2nd v second-to-last, middle v middle. Byes go to the top seeds when the field isn't a power of two.
  - The Bracket is seeded from the standings as they stand when it is generated.
  - Once generated, the Bracket is set in stone: once a Bracket Match's winner is placed in the next Bracket Round (whether or not that Match has started), a score edit or delete that would change the winner is refused with a message saying why, and the Match can't be reopened. Edits that keep the same winner are still allowed. Only an Admin can Reopen it, in the admin panel (see Admin).
  - Ability to edit the number of rounds in the Bracket matches at the start…I'd recommend immediately after clicking to start the Bracket. The default should be 3 rounds per match.
  - Ability to modify the number of rounds from 3 to 1…this will help if Staff are running low on time during the tournament. 
When Pool Play is generated, collapse the player section.
Show a visual Bracket after Pool Play in a tournament…Staff will select matches from that visual Bracket
  - This introduce a new tab, defaulting to the Bracket. This gives users the ability to go back if needed.
  - If the Bracket doesn't fill completely, because there isn't a perfect amount of Players, the ones with the best standings get Byes into the next Bracket Round.
If a match selected is already Locked by a different Client, a notice should be provided with the option to override and take that match over
  - A match is locked by client_id not user in this case.
    - Any match in progress is assumed to be locked.  There is no need to tell what client_id has the lock. 
    - It is helpful to know if the Client you are on has the lock.  ( I just don't need to know the UUID ).
  - While a Client holds a match's Lock, no other Client can change the match, its Rounds or its Throws (submit, edit or delete a Throw, add or delete a Round, finish, reopen, change its rounds or delete it) until it takes the match over. Reopening a finished match takes its Lock, as opening one does.
  - A score change still being saved when another Client takes the match over is not kept.
If a user is playing an event match, when the match is complete show the events page instead of a new match.
The event name in the header links back to the event. A refresh returns to the event or match that was on screen.
While scoring an event match, the header shows the event name and the Lane. The status line under the scores shows who is On Deck on the Lane in place of "Match in Progress" / "Waiting for …"; those stay for Casual Matches or when nothing is queued.
Each user can change their own password under Settings (current password required); other Clients are signed out.
Finished matches show in green; opening one asks before editing it. A Swiss event lists only the Swiss Round in play (earlier Swiss Rounds are folded away).
The Bracket shows each match's Lane, "Completed" for finished matches, the last 5 characters of a locking Client's id, and "Final Match" for the last Bracket Round.
When a Client picks its next match, favor the matches on its Lane (the Lane it last scored on).
  - Matches on other Lanes of the event stay one tap away under "More matches".
As a user, I have a button to close an event. 
As a user, by default I don't see closed events.
As a user, I can delete an Event of mine, open or closed, from Event Detail.
  - It asks twice. The first prompt says how many Matches with scores will be lost for good, and warns if a Match is open on another Client; the second is a final confirm.
  - Deleting an Event made from a Booking is remembered: Sync and webhooks don't create it again, and the prompt says so. Every Booking merged into the Event is remembered, for a year; another Booking for the same session still comes in. The admin panel's delete does the same.
  - A Client with one of its Matches open says the Match was deleted, and stops trying to save its scores.

Baltimore Floor (keep this simple):
  - 6 Arenas, named by color: red, green, blue, yellow, white, black
  - Each Arena has 2 Lanes, so 12 Lanes and two people can throw at the same time
  - Bookings become Events. Staff put an Event on one or more Arenas
  - An Event created from a Booking starts on its User's default Ruleset (IATF when unset), locked once it is created
  - Booking size hints how many Arenas they need: 1–6 → 1, 7–10 → 2, 11–20 → 3
  - If a Booking's item name mentions an Arena, that Arena is suggested
  - Closing an event frees its Arenas so the next Event can use them
  - A Booking cancelled in Checkfront (by webhook or Sync) after it became an Event flags that Event as Booking cancelled. The flag shows on the Event, in the Events list and on the Lanes. The Event stays open until Staff close it; nothing closes it automatically.
    - If no Throw has been recorded in the Event yet, it is also taken off its Arenas, freeing them. Once Players have thrown, it stays on its Arenas so no Match in play disappears from a Lane.
    - When several Bookings were merged into one Event (one session), the Event is flagged only once every one of them is cancelled; until then it carries on with the Bookings still booked.
    - A cancellation for a Booking that never became an Event is ignored.
  - The Events list shows about 5 events, then scrolls.
  - The Lanes waiting list is searchable and scrolls after 5 Bookings; the selected Booking stays in it until another is picked. Arena cards keep one size.
  - An Event on an Arena shows as a card inside that Arena, with a link to open the event.
  - Tapping an Arena shows its Lane TV links; with an Event on it, also Open Event and Remove from the Arena; with none (and no Booking selected), "No events scheduled".

For tournament events the default Format is Swiss (see Tournament below).

## Match scoring

As a user, if I select a round, I can update the scores even if the match is finished.
  - If the server refuses an edit (for example, it would change the winner of a Bracket Match whose winner has moved on), the scoring screen shows the server's message and goes back to the score the server has.
  - Tapping a selected score again deselects it. Only its ✕ deletes the score, without asking.
  - A double tap on the pad while a score is selected replaces that score and enters nothing else, and holding a number key enters one score.
  - Once a Round is over (with *Out of reach* on, maybe before every axe is thrown) it takes no new score. Its scores can still be edited, and if an edit means it is no longer over, the pads work again.
  - A finished Match opened on the scoring screen has a Reopen button. It is refused once a Bracket Match's winner has gone through, or its Event is closed.
  - An edit that leaves a finished Match needing a Tie Breaker Reopens it, and the screen offers to start the Tie Breaker.
As a user on a portrait iPad or a phone, the pad switches to whoever throws next and shows that Player's name. In a Ghost Match it stays on the Player. Selecting a score shows its Player's pad, and Staff can still switch by hand.
A Drop shows as a red "D" on the scoring screen, as on the Lane TV.

A Match can only be finished once it is decided; the server refuses Finish until then:
  - Every Round it needs is over: every axe thrown, or with *Out of reach* on, one Player can no longer catch up. With *Play all rounds* off, the Match needs Rounds only until one Player has won most of them.
  - A Match that goes to a Tie Breaker has been settled by it, in Pool Play and Ghost Matches too.
  - There is no force-finish. A Player who has to go is marked Left Early or Removed, which turns their unthrown Matches into Ghost Matches.

Scores are saved so venue Wi-Fi can't duplicate, lose or misplace them:
  - The Client names each Throw and Round it creates. Sending the same one again (a retry after a lost answer) stores it once, and a Match never has two Rounds with the same number.
  - Editing a score replaces that Throw's points in one step; it keeps its place, and is checked like a new Throw.
  - A Throw is refused unless its Round is one of its Match's Rounds and its Player one of its Match's Players (the Ghost counts in its Ghost Match).
  - A score that could not be saved is kept on the Client, survives a reload, and is retried in order until the server has it. It shows an "unsaved" mark until then, and the Match can't be finished while any score is unsaved.
  - The Lane TV shows scores as they are entered, saved or not.
  - A Match that fails to load shows an error and a Try again button, not an empty board that can be scored.


A match is considered a draw if there are equal rounds taken between Players.  Ties do no count for either Player.
If a match is tied, then there is a Tie Breaker. 
A Tie Breaker is a single throw for each side. If both sides get a bull, they can go for clutch.
In a Tie Breaker, if three clutches in a row are missed Players must go back down to hit bulls.  If they both hit their bulls they can go up for clutch again.
  - A Player may throw without calling Clutch. Level Throws that aren't both called Clutch hits or both 0 leave the count of missed clutches as it is; only both Players hitting a called Clutch resets it.
In a Tie Breaker, the latest attempt can be corrected, even when it decided the Match, until the next attempt has a Throw or the Match is finished. Earlier attempts can't.
If a Round is edited during a Tie Breaker so the Match is no longer level, the Tie Breaker is set aside: the Match is decided on its Rounds and can be finished. If it becomes level again, the Tie Breaker resumes where it was.
In a Tie Breaker, this can use the same buttons.  It should also prevent the match from being finished.

Every Match is scored on a Ruleset: **IATF** (the default) or **Urban**. A Match stored without one scores as IATF.
  - The scoring pad shows the buttons for the Match's Ruleset.
  - IATF pad: 0, 1, 3, 5, Drop and Clutch. Tapping Clutch offers only 0 and 7.
  - Urban pad: 0, 1, 2, 3, 4, 5 in two columns, three rows, with a wide Clutch button across both columns below. There is no Drop button; a dropped axe is scored as 0. Tapping Clutch lights up only 0, 6 and 7, greys out the other cells, and the wide button becomes Cancel.
  - Under both Rulesets, Clutch is only available on a Player's last axe of a Round, or in the Tie Breaker's clutch phase.
  - A score keeps its colour under both Rulesets; 2, 4 and 6 have colours of their own.
  - The scoring screen shows a small "Urban" tag when the Match isn't IATF.
  - Tie Breaker under Urban: both Players hitting 5 (the bull) go up to clutch; the higher throw wins, so 7 beats 6; three clutch attempts in a row where both miss go back to bulls.
  - Out of reach gives the same results under both Rulesets.
  - A Casual Match picks its Ruleset in Match Settings. The dropdown starts on the current Casual Match's Ruleset, or on the User's default Ruleset for a new Casual Match; a change goes through Apply & Reset, so a Match never mixes scores from two Rulesets.
  - The API rejects a Throw whose points aren't valid for its Match's Ruleset: a normal score unless a Clutch was called, a Clutch score if one was. A Drop scores 0 and only exists under IATF. Edits to a finished Match's Throws are checked the same way.

## Tournament

A tournament is an Event Type, chosen when the event is created (and changeable until matches are generated). It runs in the same app as everyday play.

Keep standard events as-is for everyday Booking play.
Tournament events are for tournament days.

As Staff I want to load a tournament bracket from AxeScores.
As Staff I want to load a tournament bracket from an Urban bracket.
As Staff I want Pool Play generation to deal matches onto that Event's Lanes.
  - Default Format is Swiss (optional Round Robin)
  - Occupied Arenas expand to 2 Lanes each (Red · Lane 1 / Red · Lane 2)
  - Each generated match goes to the shortest Lane Queue of those Lanes
As Staff I want to assign Players from that Bracket onto Baltimore Lanes.
  - 6 Arenas, named by color: red, green, blue, yellow, white, black
  - Each Arena has 2 Lanes, so two people can throw at the same time
As Staff I want to score those tournament matches on the assigned Lanes.
As Staff I want the Floor view to show which Bracket match is on which Arena.
As Staff I want a Board per tournament showing who is On Deck on each Lane, plus standings (`/#/board/{event id}`).
  - Anyone can open the Board link (e.g. on their phone); it is the event id and needs no sign in.
  - Once the Bracket is generated, it replaces the standings on the Board.
  - A match shows as "Now" only on the Lane it was dealt to, and no longer once it has gone the Venue's Lane TV timeout without a score.
  - Bracket matches are dealt onto the event's Lanes like Pool Play.

## Splash Page

The Splash Page at tapnswitch.com introduces TapNSwitch to prospective Venues. It lives in `site/`, apart from the app, which stays at app.tapnswitch.com.
  - It speaks to Venues only. Backyard and casual play are left out until TapNSwitch works for those Players; they can then get a section of their own.
  - Sections, in order:
    - A headline and a one-line pitch
    - An **Open TapNSwitch** button to `https://app.tapnswitch.com`. It is a button only: the Splash Page never redirects by itself.
    - What it does: Pool Play (Round Robin and Swiss) into a Bracket, Lane TVs and Boards, Events from Checkfront Bookings, built for the iPad at the Lane
    - Contact: a mail link to hello@tapnswitch.com, inviting Venues to ask for an Invite. There is no form.
    - Host it yourself: links to the GitHub repo, the deploy guide and the licensing page, naming AGPLv3
    - A footer saying "© ButHow.Dev", as plain text
  - It only claims what the app does today.
  - It is plain HTML and CSS: no JavaScript and no build step. Visitor numbers come from Cloudflare's cookie-free Web Analytics, so there is no cookie banner.
  - It looks like the app: the same dark palette, purple accent and favicon.
  - It is iPad first, in portrait and landscape, and reads well on phones and desktop without scrolling sideways.
  - It works with a keyboard and a screen reader: real headings, link text that says where it goes, and visible focus.
  - www.tapnswitch.com goes to tapnswitch.com, and both use HTTPS.
