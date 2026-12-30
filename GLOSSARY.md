# TapNSwitch

Scoring axe-throwing matches at a venue, from casual play to tournament days, with lane TVs and public boards.

## Language

### People

**User**:
An account that signs in. It owns its Events, and every Event it runs is visible only to it and to Admins.
_Avoid_: Account

**Admin**:
A User with admin access, who manages other Users and rescues their Events in the admin panel. An Admin has everything a Venue has, paid plan or not.
_Avoid_: Superuser, operator

**Invite**:
A single-use link an Admin sends so someone can create a User. It expires if unused.
_Avoid_: Registration token

**Venue**:
A User on a paid plan. A Venue has a Floor, Lane TVs, and optionally a booking system such as Checkfront or TripWorks.
_Avoid_: Location, site

**Staff**:
Anyone running an Event or scoring Matches on a User's Clients.
_Avoid_: Coach

**Player**:
A person throwing in an Event. A Player belongs to exactly one Event and is never a User.
_Avoid_: Thrower

**Client**:
One copy of the app on one iPad, phone or computer, signed in or not. A User can be signed in on many Clients at once.
_Avoid_: Device, iPad (as terms)

### Floor

**Floor**:
The Arenas and Lanes of a Venue or an Admin. No other User has one.

**Arena**:
One or more Lanes side by side, usually a pair. Each Arena is named by its color, e.g. the Red Arena.
_Avoid_: Color (as a term; colors are fine as Arena names)

**Lane**:
One throwing spot in an Arena, where one Match is thrown at a time. Each Lane has its own TV.
_Avoid_: Target

### Running play

**Booking**:
A record from a booking system such as Checkfront or TripWorks. It is the external record that an Event is created from.
_Avoid_: Reservation

**Event**:
One session of organised play, such as a Booking's party or a tournament day. It has one pool of Players and one match format.
_Avoid_: Group

**Booking cancelled**:
The flag on an Event whose Booking was cancelled in Checkfront after the Event was created. The Event stays open until Staff close it. While no Throw has been recorded in it, it is also taken off its Arenas.
_Avoid_: Voided

**Reopen**:
To put a finished Match or a closed Event back into play with its scores kept. Staff can Reopen a Match until its winner has gone through to the next Bracket Round; after that, only an Admin can. Only an Admin can Reopen an Event.
_Avoid_: Unlock (a Lock is a Client's claim on a Match)

### Scoring

**Match**:
Two Players throwing a set number of Rounds against each other.
_Avoid_: Game

**Casual Match**:
A Match that belongs to no Event. It lives only on the Client that scores it and is not saved to the server.
_Avoid_: Casual game, quick game

**Ghost Match**:
A Match where one Player throws against the Ghost. It is scored like any other Match.
_Avoid_: Solo match

**Ghost**:
A stand-in opponent that scores 0 on every throw.

**Bye**:
A Bracket seed going through to the next Bracket Round without a Match.

**Round**:
One set of throws within a Match. A Round has one winner or is level. On its own, "Round" always means this.

**Tie Breaker**:
The throw-off that settles a level Match: single throws at the bull, going up to clutch when both hit.
_Avoid_: Big Axe

**Tie Breaker attempt**:
One Throw each in the Tie Breaker, at the bull or, once both have hit, at clutch. It is not a Round.
_Avoid_: Tie Breaker Round

**Throw**:
A single axe throw and the points it scored.

**Clutch**:
A Throw called before it is thrown, on a Player's last axe of a Round or in the Tie Breaker once both Players hit the bull. It scores more than a bull or nothing.

**Ruleset**:
The scores a Throw can earn, and the order the Standings are ranked in. **IATF** (the default): 0, 1, 3 or 5, and a Clutch scores 7 or 0. **Urban**: 0 to 5, and a Clutch scores 6, 7 or 0. Every Match in an Event uses the Event's Ruleset. It does not cover Tie breaker, Out of reach or Play all rounds.
_Avoid_: Face, scoring mode

### Tournaments

**Event Type**:
Whether an Event is **Standard** (everyday or Booking play) or a **Tournament** (Pool Play followed by a Bracket).

**Format**:
How Pool Play pairs Players: **Round Robin** (everyone plays everyone once) or **Swiss** (paired one Swiss Round at a time by record).

**Pool Play**:
The Matches an Event's Players throw before any Bracket, in either Format.
_Avoid_: Swiss stage, group stage, group matches

**Swiss Round**:
One pairing cycle in Swiss Pool Play, where every Player throws once.
_Avoid_: Round (alone)

**Standings**:
Pool Play Players ranked in their Ruleset's order. **IATF**: match wins, Rounds won, highest Round, total points, then Strength of Schedule. **Urban**: match wins, Rounds won, Opponents' Rounds Won, then fewest Rounds lost. Always computed live from Matches and Throws, and the Bracket is seeded from them as they stand when it is generated.

**Strength of Schedule**:
The Pool Play match wins of a Player's opponents added up. An opponent counts once for each finished Match against them, even if they were Removed later. It is the last IATF standings tiebreak.
_Avoid_: Strength of bracket

**Opponents' Rounds Won**:
The Rounds won by a Player's Pool Play opponents, added up. Opponents count as they do for Strength of Schedule. It is the third Urban standings tiebreak.
_Avoid_: TB

**Bracket**:
The single-elimination stage of a Tournament, seeded from the Pool Play standings.

**Bracket Round**:
One column of the Bracket, e.g. quarterfinals or the final.
_Avoid_: Round (alone)

### Player status

**Late**:
A Player who isn't ready yet. Their Matches wait at the back of the Lane Queue.

**Left Early**:
A Player who stopped mid-Event. Their results stay in the standings.
_Avoid_: Withdrawn

**Removed**:
A Player taken out of the Event. Their results leave the standings.
_Avoid_: Withdrawn, deleted (of a Player)

### Lanes in play

**Lane Queue**:
The Matches dealt to one Lane, in the order they will be thrown.
_Avoid_: Queue, lane list

**On Deck**:
The next Match in a Lane Queue after the one being thrown.
_Avoid_: Next match, up next (as terms)

**Lock**:
A Client's claim on the Match it is scoring. Another Client can take it over.

### Public screens

**Lane TV**:
One Lane's public scoreboard, showing the Match being thrown and what is On Deck.
_Avoid_: TV mode, scoreboard

**Board**:
An Event's public page showing On Deck for each Lane, plus the standings or the Bracket.
_Avoid_: Tournament board

**Splash Page**:
The public page at tapnswitch.com that says what TapNSwitch is and links to the app.
