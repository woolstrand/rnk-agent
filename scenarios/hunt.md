# Hunt

The robot chases the kids around the room. `tools/hunt.py` does all the
movement on its own (see the README, "Hunt game"); the supervisor names
new players, talks, and steers through `state/hunt/control.json`.

Start: `tools/scenario.py start hunt --minutes 5`. To forget all players
first, move `state/hunt/` to `state/archive/` before starting.

Rules agreed with the parents:

- The platform is soft and weak: full speed, sharp turns and lunges right
  into the players are fine and make the game fun. No stop-short rule.
- A point for the robot: a bump that the player walks away from
  (`touch`), or a lunge after which the player is still right in front
  (`tag`). Later there may be a foam-ball cannon or a laser-tag emitter.
- Camera blocked: the script backs off 25 cm first.

Supervisor loop, every 15-30 s (`wait_heard.py --timeout 20` doubles as
the pause, so spoken questions get answered quickly):

1. `new_player` event: look at `state/hunt/latest.jpg`, give the player a
   codename and rename (`{"rename": {"P1": "Тартан"}}` in control.json),
   and announce: "Новая цель!", approximate age, hair, clothes, codename.
2. Later sightings of a known player: "Противник обнаружен! <codename>".
3. `tag`/`touch`: announce the point and the score. `miss` right in front:
   a jab at the player's speed.
4. React to what the kids say (they talk to the robot a lot).
5. Sci-fi threats and commentary now and then, not every cycle; vary them.
6. Steer: `prefer`, `ignore` (codenames), `speed`, `max_lunge_cm`,
   `paused`, `stop`.
7. At the end: announce the result.

Known weak spots: players are told apart by clothing colour only (two
kids in dark clothes get mixed up); the detector sometimes takes a
backpack or chair for a person; decisions come every 2-3 s because the
video lags.
